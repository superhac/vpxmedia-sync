"""python -m vpxmedia_sync, and the PyInstaller entry point."""

import os
import sys


def attach_console():
    """The Windows build is a window app (no console of its own). Run
    from a Command Prompt with a command, it writes to that console."""
    if sys.platform != "win32" or sys.stdout is not None:
        return
    try:
        import ctypes
        if ctypes.windll.kernel32.AttachConsole(-1):
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
            sys.stderr = sys.stdout
            sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
    except (OSError, AttributeError):
        pass


def start():
    argv = sys.argv[1:]
    # macOS adds -psn_... when an app is opened from the Finder.
    argv = [a for a in argv if not a.startswith("-psn_")]
    if argv:
        attach_console()
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError, OSError):
                pass
    from vpxmedia_sync.cli import main
    sys.exit(main(argv))


if __name__ == "__main__":
    # Run as a script (PyInstaller): the package is importable from here.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    start()
