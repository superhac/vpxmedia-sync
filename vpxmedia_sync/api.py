"""The vpxmedia sync API (API.md on the server): JSON calls with the key,
login, and downloads from the media library."""

import gzip
import hashlib
import http.cookiejar
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__, common
from .common import AuthError, Error, say

# VPXMEDIA_URL is for the tests' fake server.
BASE = os.environ.get("VPXMEDIA_URL", "https://media.vpinplay.com").rstrip("/")
API = BASE + "/api/v1"
USER_AGENT = "%s/%s" % (common.CMD, __version__)
TIMEOUT = 60
GZIP_OVER = 64 * 1024


def ssl_context():
    """The system's certificates plus certifi's: a PyInstaller build on
    macOS doesn't reliably find the system ones."""
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except (ImportError, OSError, ssl.SSLError):
        pass
    return ctx


_CTX = None


def opener(*handlers):
    global _CTX
    if _CTX is None:
        _CTX = ssl_context()
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=_CTX), *handlers)


def _error_text(body):
    try:
        return json.loads(body.decode("utf-8", "replace")).get("error") or ""
    except (ValueError, AttributeError):
        return body.decode("utf-8", "replace")[:200].strip()


def request(method, url, body=None, key=None, via=None, tries=3):
    """JSON in and out. Network errors are retried with back-off; a 429
    is waited out when the wait is short. Returns (status, data) for
    2xx and 409; raises AuthError for 401 and Error for the rest."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
        if len(data) > GZIP_OVER:
            data = gzip.compress(data)
            headers["Content-Encoding"] = "gzip"
    if key:
        headers["Authorization"] = "Bearer " + key
    open_url = (via or opener()).open
    delay = 2
    for attempt in range(1, tries + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with open_url(req, timeout=TIMEOUT) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw.strip() else {})
        except urllib.error.HTTPError as e:
            raw = e.read()
            text = _error_text(raw)
            if e.code == 401:
                raise AuthError(text or "not logged in")
            if e.code == 409:
                try:
                    return 409, json.loads(raw)
                except ValueError:
                    return 409, {"error": text}
            if e.code == 429:
                wait = e.headers.get("Retry-After") or ""
                try:
                    wait = int(float(wait))
                except ValueError:
                    wait = 60
                if wait <= 60 and attempt < tries:
                    say("vpxmedia is busy, waiting %d s..." % wait)
                    time.sleep(wait)
                    continue
                raise Error("Too many requests to vpxmedia. Try again in %d minutes." % max(1, wait // 60))
            if e.code >= 500 and attempt < tries:
                time.sleep(delay)
                delay *= 2
                continue
            raise Error("vpxmedia said %d: %s" % (e.code, text or e.reason))
        except (urllib.error.URLError, OSError, ValueError) as e:
            if attempt < tries:
                time.sleep(delay)
                delay *= 2
                continue
            reason = getattr(e, "reason", e)
            raise Error("Couldn't reach vpxmedia (%s). Check the network." % reason)
    raise Error("Couldn't reach vpxmedia.")


class Client:
    """The API with the saved key. A 401 logs in again (when someone is
    there to type the password) and retries the call once."""

    def __init__(self):
        self.key = common.read_key()

    def call(self, method, path, body=None):
        if not self.key:
            self.login("No vpxmedia account is set up here yet.")
        try:
            return request(method, API + path, body, key=self.key)
        except AuthError:
            self.login("vpxmedia didn't accept the saved key (it was replaced, or the account changed).")
            return request(method, API + path, body, key=self.key)

    def login(self, why=""):
        if not common.interactive():
            raise AuthError((why + " " if why else "") + "Run: %s login" % common.CMD)
        self.key = login(why)


def login(why=""):
    """POST /api/login with a cookie jar, then GET /api/me/key with the
    session cookie. Only the key is kept; the cookie and the password
    are forgotten."""
    why = (why + "\n" if why else "") + "Log in with your account at %s." % BASE
    for _ in range(3):
        creds = common.UI.credentials(why)
        if creds is None:
            raise Error("Not logged in.")
        username, password = creds
        if not username:
            continue
        via = opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        try:
            request("POST", BASE + "/api/login", {"username": username, "password": password}, via=via)
            _, data = request("GET", BASE + "/api/me/key", via=via)
        except AuthError:
            why = "Wrong username or password."
            say(why)
            continue
        except Error as e:
            if "said 400" in str(e) or "said 403" in str(e):
                why = "Wrong username or password."
                say(why)
                continue
            raise
        finally:
            password = creds = None
        key = (data or {}).get("key") or ""
        if not key:
            raise Error("vpxmedia didn't return an API key.")
        _, me = request("GET", API + "/me", key=key)
        common.save_key(key)
        common.log("logged in as %s, key saved" % me.get("user", username))
        say("Logged in as %s. The key is saved; you won't need to log in again." % me.get("user", username))
        return key
    raise Error("Login failed.")


def check_url(url):
    """Downloads come only from this server's media library (spec 7.2)."""
    if not isinstance(url, str):
        return False
    u, b = urllib.parse.urlsplit(url), urllib.parse.urlsplit(BASE)
    return u.scheme == b.scheme and u.netloc == b.netloc and u.path.startswith("/media/")


def fetch(item, dest):
    """Downloads one file to dest, checking size and SHA-1 on the way.
    The key is never sent: library files are public."""
    h, got = hashlib.sha1(), 0
    delay = 2
    for attempt in range(1, 4):
        h, got = hashlib.sha1(), 0
        req = urllib.request.Request(item["url"], headers={"User-Agent": USER_AGENT})
        try:
            with opener().open(req, timeout=TIMEOUT) as resp, open(dest, "wb") as out:
                if not check_url(resp.geturl()):
                    raise Error("redirected away from %s" % BASE)
                for chunk in iter(lambda: resp.read(1 << 16), b""):
                    got += len(chunk)
                    if got > item["size"]:
                        raise Error("download check failed: bigger than %d bytes" % item["size"])
                    h.update(chunk)
                    out.write(chunk)
            break
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == 3:
                raise Error("download failed: HTTP %d" % e.code)
        except (urllib.error.URLError, OSError) as e:
            if attempt == 3:
                raise Error("download failed: %s" % getattr(e, "reason", e))
        time.sleep(delay)
        delay *= 2
    if got != item["size"]:
        raise Error("download check failed: %d bytes, expected %d" % (got, item["size"]))
    if h.hexdigest().lower() != item["sha1"].lower():
        raise Error("download check failed: SHA-1 doesn't match")
