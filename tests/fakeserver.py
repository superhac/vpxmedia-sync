"""A fake vpxmedia server on 127.0.0.1 for the tests: just enough of the
sync API (API.md) and the media library."""

import json
import re
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, quote, urlsplit

KEY = "vpxm_testkey"
TYPES = ["Wheel", "Logo", "GameInfo", "GameHelp", "Audio", "AudioLaunch", "Topper",
         "RealDMD", "RealColorDMD", "Loading", "Other"]


class Fake:
    """The server's state, shared by the handler threads."""

    def __init__(self):
        self.files = {}          # url path -> bytes
        self.scans = {}          # id -> {"status", "scan", "plan", "report"}
        self.plan_items = []     # what the next selected plan holds
        self.key = KEY
        self.requests = []
        self.login_ok = ("bob", "secret")
        self.profiles = {}       # lower-case name -> {"profile", "client_id"}
        self.max_profiles = 10

    def add_file(self, name, data):
        path = "/media/B/" + quote(name)
        self.files[path] = data
        return path


def handler_for(fake, base):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, code, data, headers=None):
            body = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def body(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.headers.get("Content-Encoding") == "gzip":
                import gzip
                raw = gzip.decompress(raw)
            return json.loads(raw) if raw else {}

        def authed(self):
            if self.headers.get("Authorization") != "Bearer " + fake.key:
                self.reply(401, {"error": "bad key"})
                return False
            return True

        def do_GET(self):
            url = urlsplit(self.path)
            path = url.path
            query = parse_qs(url.query)
            fake.requests.append(("GET", path, dict(self.headers)))
            if path.startswith("/media/"):
                data = fake.files.get(path)
                if data is None:
                    self.reply(404, {"error": "no file"})
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if path == "/api/me/key":
                if self.headers.get("Cookie") != "session=ok":
                    self.reply(401, {"error": "not logged in"})
                else:
                    self.reply(200, {"key": fake.key})
                return
            if not self.authed():
                return
            if path == "/api/v1/me":
                self.reply(200, {"user": "bob", "role": "user", "server_version": "t",
                                 "spec_version": "1.5", "formats": [1], "standard_types": TYPES})
            elif path == "/api/v1/profiles":
                self.reply(200, {"profiles": [{"profile": p["profile"]} for p in fake.profiles.values()]})
            elif path == "/api/v1/scans":
                want = (query.get("profile") or [""])[0].lower()
                self.reply(200, {"scans": [{"id": i, "profile": s["profile"], "client_id": "",
                                            "created": 1, "updated": 1, "status": s["status"],
                                            "tables_n": len(s["scan"]["tables"])}
                                           for i, s in reversed(list(fake.scans.items()))
                                           if not want or s["profile"].lower() == want]})
            elif path.endswith("/plan"):
                s = fake.scans.get(path.split("/")[4])
                if not s:
                    self.reply(404, {"error": "no scan"})
                elif s["status"] == "matched":
                    self.reply(409, {"error": "not sent yet"})
                else:
                    self.reply(200, s["plan"])
            elif path.startswith("/api/v1/scans/"):
                sid = path.split("/")[4]
                s = fake.scans[sid]
                tables = [{"folder": "%s/%s" % (t["root"], t["folder"]), "root": t["root"],
                           "name": t["folder"],
                           "match": {"vps_id": "VPS" + t["folder"][:3], "how": "name", "confidence": "high"}}
                          for t in s["scan"]["tables"]]
                self.reply(200, {"scan_id": sid, "status": s["status"], "tables": tables})
            else:
                self.reply(404, {"error": "?"})

        def do_POST(self):
            path = urlsplit(self.path).path
            body = self.body()
            fake.requests.append(("POST", path, dict(self.headers), body))
            if path == "/api/login":
                if (body.get("username"), body.get("password")) == fake.login_ok:
                    self.reply(200, {"ok": True}, {"Set-Cookie": "session=ok; Path=/"})
                else:
                    self.reply(401, {"error": "wrong"})
                return
            if not self.authed():
                return
            if path == "/api/v1/scans":
                name = body.get("profile")
                if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}", name):
                    self.reply(400, {"error": "profile: required"})
                    return
                known = fake.profiles.get(name.lower())
                if not known and len(fake.profiles) >= fake.max_profiles:
                    self.reply(409, {"error": "this account has 10 profiles"})
                    return
                cid = (body.get("client") or {}).get("id") or ""
                other = bool(known) and known["client_id"] != cid
                known = known or {"profile": name}
                known["client_id"] = cid
                fake.profiles[name.lower()] = known
                sid = "s%d" % (len(fake.scans) + 1)
                fake.scans[sid] = {"status": "matched", "scan": body, "plan": None, "profile": known["profile"]}
                self.reply(200, {"scan_id": sid, "status": "matched", "review_url": base + "/review/" + sid,
                                 "profile": known["profile"], "other_client": other,
                                 "summary": {"tables": len(body["tables"]), "matched": 1,
                                             "need_check": 0, "unmatched": 0}})
            elif path.endswith("/report"):
                sid = path.split("/")[4]
                fake.scans[sid]["status"] = "done"
                fake.scans[sid]["report"] = body
                items = body["items"]
                self.reply(200, {"scan_id": sid, "status": "done", "counts": {
                    "added": sum(1 for i in items if i["result"] == "ok"), "replaced": 0,
                    "skipped": sum(1 for i in items if i["result"] == "skipped"),
                    "failed": sum(1 for i in items if i["result"] == "failed")}})
            elif path.endswith("/select"):
                sid = path.split("/")[4]
                fake.scans[sid]["status"] = "selected"
                fake.scans[sid]["plan"] = {"scan_id": sid, "time": 1, "items": fake.plan_items, "skipped": []}
                self.reply(200, fake.scans[sid]["plan"])
            else:
                self.reply(404, {"error": "?"})

    return H

