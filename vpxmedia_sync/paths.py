"""Where this client keeps its files, and where Visual Pinball X keeps its
settings, on Linux, macOS and Windows.

Other modules read these as paths.NAME at call time (never "from paths
import"), so set_dirs() moves everything at once (the tests use it)."""

import os
import sys

APP = "vpxmedia-sync"
WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"


def default_dirs():
    """(config, cache, state) folders for this OS."""
    home = os.path.expanduser("~")
    if WINDOWS:
        roaming = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        local = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        return (os.path.join(roaming, APP), os.path.join(local, APP, "cache"),
                os.path.join(local, APP, "state"))
    if MACOS:
        support = os.path.join(home, "Library", "Application Support", APP)
        return support, os.path.join(home, "Library", "Caches", APP), os.path.join(support, "state")

    def xdg(var, default):
        value = os.environ.get(var) or ""
        return value if os.path.isabs(value) else os.path.join(home, default)

    return (os.path.join(xdg("XDG_CONFIG_HOME", ".config"), APP),
            os.path.join(xdg("XDG_CACHE_HOME", ".cache"), APP),
            os.path.join(xdg("XDG_STATE_HOME", os.path.join(".local", "state")), APP))


CONFIG = CACHE = STATE = KEY_FILE = STATE_FILE = CACHE_FILE = JOURNALS = LOG_FILE = ""


def set_dirs(config, cache, state):
    global CONFIG, CACHE, STATE, KEY_FILE, STATE_FILE, CACHE_FILE, JOURNALS, LOG_FILE
    CONFIG, CACHE, STATE = config, cache, state
    KEY_FILE = os.path.join(config, "key")                 # the API key, mode 600
    STATE_FILE = os.path.join(config, "state.json")        # profile, folders, labels, matches, scans
    CACHE_FILE = os.path.join(cache, "hashes.json")        # SHA-1 cache (path, size, mtime)
    JOURNALS = os.path.join(state, "downloads")            # one journal per download, for resume and undo
    LOG_FILE = os.path.join(state, APP + ".log")


set_dirs(*default_dirs())


def vpx_pref_base():
    """SDL_GetPrefPath(NULL, "VPinballX"): VPX keeps VPinballX.ini in a
    folder per minor version under it (10.9/, 10.8/...)."""
    home = os.path.expanduser("~")
    if WINDOWS:
        return os.path.join(os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming"),
                            "VPinballX")
    if MACOS:
        return os.path.join(home, "Library", "Application Support", "VPinballX")
    data = os.environ.get("XDG_DATA_HOME") or ""
    if not os.path.isabs(data):
        data = os.path.join(home, ".local", "share")
    return os.path.join(data, "VPinballX")


def vpx_ini_files():
    """VPinballX.ini files that exist, newest VPX version first: the
    version folders, then the base folder (VPX before the version
    folders), then ~/.vpinball (old standalone builds)."""
    base = vpx_pref_base()
    versions = []
    try:
        for name in os.listdir(base):
            parts = name.split(".")
            if len(parts) == 2 and all(p.isdigit() for p in parts):
                versions.append((int(parts[0]), int(parts[1]), name))
    except OSError:
        pass
    candidates = [os.path.join(base, v[2], "VPinballX.ini") for v in sorted(versions, reverse=True)]
    candidates.append(os.path.join(base, "VPinballX.ini"))
    candidates += vpx_legacy_inis()
    return [c for c in candidates if os.path.isfile(c)]


def vpx_legacy_inis():
    """Old standalone builds kept VPinballX.ini in ~/.vpinball."""
    return [] if WINDOWS else [os.path.join(os.path.expanduser("~"), ".vpinball", "VPinballX.ini")]


def common_table_folders():
    """Usual places for a tables folder, the ones that exist: offered when
    VPX's settings name none."""
    home = os.path.expanduser("~")
    if WINDOWS:
        options = [r"C:\vPinball\VisualPinball\Tables", r"C:\Visual Pinball\Tables",
                   r"C:\Games\Visual Pinball\Tables", os.path.join(home, "tables")]
    else:
        options = [os.path.join(home, "tables"), os.path.join(home, "Tables"),
                   os.path.join(home, "VPinballX", "tables")]
    return [o for o in options if os.path.isdir(o)]
