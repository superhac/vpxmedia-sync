"""Shared by everything: errors, the user interface hook, JSON files, the
saved state and key."""

import json
import os
import secrets
import sys
import time

from . import paths

CMD = "vpxmedia-sync"


class Error(Exception):
    """Something to tell the person; the command stops."""


class AuthError(Error):
    """401: no key, a wrong or replaced key, or a disabled account."""


class NotSentYet(Error):
    """The newest scan is waiting on the review page."""

    def __init__(self, text, review_url=""):
        Error.__init__(self, text)
        self.review_url = review_url


# --- The person -------------------------------------------------------------
#
# Everything that talks to the person goes through UI, so the same sync
# code runs under the command line (ConsoleUI) and the window (gui.py).

class ConsoleUI:
    def interactive(self):
        try:
            return bool(sys.stdin) and sys.stdin.isatty()
        except (AttributeError, ValueError):
            return False

    def say(self, text=""):
        out = sys.stdout
        if out is None:
            return
        try:
            print(text, flush=True)
        except UnicodeEncodeError:
            enc = getattr(out, "encoding", None) or "ascii"
            print(str(text).encode(enc, "replace").decode(enc), flush=True)

    def ask(self, question):
        """Yes or no; no when nobody is at the keyboard."""
        if not self.interactive():
            return False
        try:
            return input(question + " [y/N] ").strip().lower() in ("y", "yes")
        except EOFError:
            return False

    def prompt(self, text, default=""):
        """A line of text, or None (no keyboard, or end of input)."""
        if not self.interactive():
            return None
        try:
            answer = input("%s%s: " % (text, " [%s]" % default if default else "")).strip()
        except EOFError:
            return None
        return answer or default

    def credentials(self, why=""):
        """(username, password), or None to give up."""
        import getpass
        if why:
            self.say(why)
        try:
            username = input("Username: ").strip()
        except EOFError:
            return None
        if not username:
            return ("", "")
        return username, getpass.getpass("Password: ")

    def pick_profile(self, taken, suggestion, why=""):
        """Text the person typed: a number from the list, a name, or None."""
        if why:
            self.say(why)
        self.say("Each cabinet syncs under its own profile, a short name such as basement,")
        self.say("so one account can sync several cabinets. Two cabinets must not share one.")
        if taken:
            self.say()
            self.say("Profiles on this account:")
            for i, name in enumerate(taken, 1):
                self.say("  %d) %s" % (i, name))
            self.say("Pick one only if it's this same cabinet (for example, reinstalled).")
        self.say()
        return self.prompt("Profile name for this cabinet", suggestion)

    def pick_folders(self, current, suggestions, why=""):
        """The tables folders, or None to give up."""
        if why:
            self.say(why)
        self.say("Which folder holds your tables? Each table is a folder of its own")
        self.say("(with its .vpx and medias folder) somewhere inside it. Several")
        self.say("folders: separate them with ;")
        default = ";".join(current or suggestions[:1])
        answer = self.prompt("Tables folder", default)
        if answer is None:
            return None
        return [f for f in answer.split(";") if f.strip()]

    def progress(self, done, total, text=""):
        pass

    def open_url(self, url):
        open_browser(url)


UI = ConsoleUI()


def set_ui(ui):
    global UI
    UI = ui


def say(text=""):
    UI.say(text)


def ask(question):
    return UI.ask(question)


def interactive():
    return UI.interactive()


def log(text):
    """One line in the log file next to the download journals."""
    try:
        os.makedirs(os.path.dirname(paths.LOG_FILE), exist_ok=True)
        try:
            if os.path.getsize(paths.LOG_FILE) > 1 << 20:
                os.replace(paths.LOG_FILE, paths.LOG_FILE + ".old")
        except OSError:
            pass
        with open(paths.LOG_FILE, "a", encoding="utf-8") as f:
            f.write("%s: %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S%z"), text))
    except OSError:
        pass


def human(size):
    size = float(size or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return ("%d %s" % (size, unit)) if unit == "B" else ("%.1f %s" % (size, unit))
        size /= 1024


def open_browser(url):
    """Opens url in the default browser. A Linux build of PyInstaller sets
    LD_LIBRARY_PATH to its own libraries; the browser gets the
    environment it started with."""
    import webbrowser
    saved = None
    if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
        saved = os.environ.get("LD_LIBRARY_PATH")
        orig = os.environ.get("LD_LIBRARY_PATH_ORIG")
        if orig is None:
            os.environ.pop("LD_LIBRARY_PATH", None)
        else:
            os.environ["LD_LIBRARY_PATH"] = orig
    try:
        return webbrowser.open(url)
    except Exception:
        return False
    finally:
        if saved is not None:
            os.environ["LD_LIBRARY_PATH"] = saved


# --- Files ------------------------------------------------------------------

def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def write_json(path, data, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.tmp-%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def load_state():
    state = read_json(paths.STATE_FILE, {})
    if not isinstance(state.get("client_id"), str) or not state["client_id"]:
        state["client_id"] = secrets.token_hex(16)
    for key in ("labels", "matches", "scans"):
        if not isinstance(state.get(key), dict):
            state[key] = {}
    if not isinstance(state.get("table_folders"), list):
        state["table_folders"] = []
    return state


def save_state(state):
    os.makedirs(paths.CONFIG, mode=0o700, exist_ok=True)
    write_json(paths.STATE_FILE, state)


def read_key():
    try:
        with open(paths.KEY_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def save_key(key):
    """Mode 600 on Linux and macOS. On Windows the file is in the user's
    own %APPDATA%, which other users can't read."""
    os.makedirs(paths.CONFIG, mode=0o700, exist_ok=True)
    tmp = paths.KEY_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(key + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, paths.KEY_FILE)


def forget_key():
    try:
        os.remove(paths.KEY_FILE)
    except OSError:
        pass
