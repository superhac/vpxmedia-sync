"""Command line. With no command the window opens (gui.py)."""

import argparse
import os
import sys

from . import SPEC, __version__, api, common, profile, sync, tables
from .common import Error, say

DESCRIPTION = """Fills Visual Pinball X tables' media from the vpxmedia library
(%s). A sync is three steps:

  1. %s send          scan the tables and send the list
  2. on the review page: pick the media, click "Send to cabinet"
  3. %s download      download what was picked

With no command, the window opens.""" % (api.BASE, common.CMD, common.CMD)


def parser():
    p = argparse.ArgumentParser(prog=common.CMD, description=DESCRIPTION,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version",
                   version="%s %s (sync API spec %s)" % (common.CMD, __version__, SPEC))
    sub = p.add_subparsers(dest="cmd", metavar="command")

    s = sub.add_parser("send", help="scan the tables and send the list; prints the review link")
    s.add_argument("--dry-run", action="store_true", help="print the scan, send nothing")
    s.add_argument("--tables", action="append", metavar="FOLDER",
                   help="scan this tables folder (repeat for several) instead of the saved ones")
    s.add_argument("--no-browser", action="store_true", help="don't open the review page")

    d = sub.add_parser("download", help="download what was picked on the review page")
    d.add_argument("--dry-run", action="store_true", help="show the changes, make none")
    d.add_argument("--yes", action="store_true", help="don't ask before downloading")
    d.add_argument("scan", nargs="?", help="a scan id (default: the newest sent to this cabinet)")

    u = sub.add_parser("undo", help="take a download back")
    u.add_argument("scan", nargs="?", help="a scan id (default: the last download)")

    sub.add_parser("login", help="log in and save the account's API key")
    sub.add_parser("logout", help="forget the saved API key")

    pr = sub.add_parser("profile", help="show or change this cabinet's sync profile")
    pr.add_argument("name", nargs="?")

    t = sub.add_parser("tables", help="show or set the tables folders")
    t.add_argument("folders", nargs="*", metavar="FOLDER")
    t.add_argument("--vpx", action="store_true",
                   help="forget the saved folders and use VPX's TableFolders setting")

    sub.add_parser("list", help="the account's scans, and what was done with each here")
    sub.add_parser("gui", help="open the window")

    a = sub.add_parser("auto-missing", help=argparse.SUPPRESS)
    a.add_argument("scan")
    return p


def cmd_profile(name):
    state = common.load_state()
    if name is not None:
        if not profile.valid(name):
            raise Error(profile.RULE)
        profile.set_profile(state, name)
        return 0
    current = state.get("profile") or ""
    say("This cabinet syncs as %s." % current if current else "This cabinet has no profile yet.")
    if not common.interactive():
        return 0
    say()
    profile.choose(api.Client(), state)
    say("The next send goes under it.")
    return 0


def cmd_tables(folders, use_vpx):
    state = common.load_state()
    if use_vpx:
        tables.set_folders(state, [])
    elif folders:
        missing = [f for f in folders if not os.path.isdir(f)]
        if missing:
            raise Error("Not found: %s" % ", ".join(missing))
        tables.set_folders(state, [os.path.abspath(f) for f in folders])
        return 0
    current, source = tables.configured_folders(state)
    if current:
        say("Tables folders%s:" % ("" if source == "settings" else " (from %s)" % source))
        for f in current:
            say("  %s%s" % (f, "" if os.path.isdir(f) else "  (not found)"))
    else:
        say("No tables folders set, and VPX's settings name none.")
        if common.interactive():
            tables.choose_folders(state)
    return 0


def run(args):
    if args.cmd == "send":
        url = sync.send(args.dry_run, args.tables)
        if url and not args.no_browser and common.interactive():
            common.UI.open_url(url)
        return 0
    if args.cmd == "download":
        _, failed = sync.download(args.dry_run, args.yes, args.scan)
        return 1 if failed else 0
    if args.cmd == "undo":
        sync.undo(args.scan)
        return 0
    if args.cmd == "login":
        api.login()
        return 0
    if args.cmd == "logout":
        common.forget_key()
        say("The API key is forgotten here. The next call asks for the login again.")
        return 0
    if args.cmd == "profile":
        return cmd_profile(args.name)
    if args.cmd == "tables":
        return cmd_tables(args.folders, args.vpx)
    if args.cmd == "list":
        sync.list_scans()
        return 0
    if args.cmd == "auto-missing":
        sync.auto_missing(args.scan)
        return 0
    raise AssertionError(args.cmd)


def main(argv):
    if not argv or argv == ["gui"]:
        from . import gui
        return gui.main()
    try:
        args = parser().parse_args(argv)
    except SystemExit as e:          # --help, --version, or a bad argument
        return e.code if isinstance(e.code, int) else 2
    if not args.cmd:
        parser().print_help()
        return 2
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("%s: run it as the cabinet's user, not root" % common.CMD, file=sys.stderr)
        return 2
    try:
        return run(args)
    except KeyboardInterrupt:
        say()
        say("Stopped.")
        return 130
    except Error as e:
        common.log("%s: %s" % (args.cmd, e))
        say()
        say(str(e))
        return 1
