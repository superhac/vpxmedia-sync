"""The sync profile: the name this cabinet's scans go under, so one
account can sync several cabinets (spec section 3)."""

import re
import socket

from . import common
from .common import Error, say

# 1 to 40 letters, digits, spaces, dots, dashes or underscores, starting
# with a letter or digit. The server ignores case.
PROFILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}")
RULE = "Use 1 to 40 letters, digits, spaces, dots, dashes or underscores, starting with a letter or digit."
# Hostnames no use as a suggestion: they'd put many cabinets on one profile.
GENERIC_HOSTNAMES = {"", "localhost", "debian", "ubuntu", "raspberrypi", "desktop", "pc",
                     "macbook", "macbook-pro", "macbook-air", "imac", "mac-mini"}


def valid(name):
    return isinstance(name, str) and bool(PROFILE_RE.fullmatch(name))


def same(a, b):
    return (a or "").lower() == (b or "").lower()


def server_profiles(client):
    """The account's profile names, most recently synced first."""
    _, data = client.call("GET", "/profiles")
    return [p["profile"] for p in data.get("profiles") or []
            if isinstance(p, dict) and isinstance(p.get("profile"), str)]


def suggested(taken):
    name = socket.gethostname().split(".")[0]
    low = name.lower()
    if low in GENERIC_HOSTNAMES or low.startswith("desktop-") or low.startswith("laptop-") \
            or not valid(name) or any(same(name, t) for t in taken):
        return ""
    return name


def choose(client, state, why=""):
    """Asks for this cabinet's profile and saves it. A number picks one of
    the account's profiles (the same cabinet, reinstalled); a new name
    makes a new one at the next send."""
    if not common.interactive():
        raise Error((why + " " if why else "") + "Run: %s profile <name>" % common.CMD)
    taken = server_profiles(client)
    suggestion = suggested(taken)
    for _ in range(3):
        answer = common.UI.pick_profile(taken, suggestion, why)
        why = ""
        if answer is None:
            raise Error("No profile name given.")
        answer = answer.strip() or suggestion
        if answer.isdigit() and 1 <= int(answer) <= len(taken):
            answer = taken[int(answer) - 1]
        elif any(same(answer, t) for t in taken):
            answer = next(t for t in taken if same(answer, t))
        if not valid(answer):
            why = RULE
            continue
        if any(same(answer, t) for t in taken) and not common.ask(
                "Profile %s is in use. Is it this cabinet's? Another cabinet on it "
                "would replace this one's table list." % answer):
            continue
        set_profile(state, answer)
        return answer
    raise Error("No profile name given.")


def set_profile(state, name):
    old = state.get("profile") or ""
    state["profile"] = name
    common.save_state(state)
    if old != name:
        common.log("sync profile %s" % name)
        say("This cabinet syncs as %s." % name)
