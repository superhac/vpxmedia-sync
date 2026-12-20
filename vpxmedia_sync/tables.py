"""Finding the tables and building the scan (spec section 3).

Only one layout is supported: every table in a folder of its own, with
its media in <table>/medias/ as "(Type) name.ext" (how Visual Pinball X's
own frontend and VPinFE keep it). Tables folders are the folders those
table folders sit in, searched all the way down."""

import hashlib
import os

from . import __version__, common, paths
from .common import Error, say

MAX_ROOTS = 20
MAX_TABLES = 5000
MAX_MEDIA = 200
STANDARD_TYPES = ["Wheel", "Logo", "GameInfo", "GameHelp", "Audio", "AudioLaunch", "Topper",
                  "RealDMD", "RealColorDMD", "Loading", "Other"]

# Folders VPX's frontend never looks for tables in (TableCatalog.cpp); it
# also skips every folder starting with ".", which is why
# .vpxmedia-backup/ never shows up as tables.
ASSET_FOLDERS = {"medias", "cache", "user", "autosave", "music", "altsound", "altcolor",
                 "pinmame", "pupvideos", "serum", "vni", "scripts", "dmd"}


# --- Tables folders ---------------------------------------------------------

def read_ini_value(path, section, key):
    current = ""
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("[") and line.endswith("]"):
                    current = line[1:-1].strip().lower()
                elif current == section and "=" in line and line[0] not in ";#":
                    k, v = line.split("=", 1)
                    if k.strip().lower() == key:
                        return v.strip()
    except OSError:
        pass
    return ""


def vpx_table_folders():
    """([Frontend] TableFolders, the VPinballX.ini it's from), from the
    newest VPX version's settings; ([], "") when it isn't set."""
    for ini in paths.vpx_ini_files():
        # Only the newest: VPX itself reads no other.
        folders = split_folders(read_ini_value(ini, "frontend", "tablefolders"))
        return (folders, ini) if folders else ([], "")
    return [], ""


def split_folders(value):
    out = []
    for f in (value or "").split(";"):
        f = f.strip().strip('"').strip()
        if f:
            out.append(os.path.expanduser(f))
    return out


def configured_folders(state, override=None):
    """(folders, where they come from): --tables, then this client's
    setting, then VPX's TableFolders."""
    if override:
        return [os.path.expanduser(f) for f in override], "--tables"
    if state.get("table_folders"):
        return list(state["table_folders"]), "settings"
    folders, ini = vpx_table_folders()
    if folders:
        return folders, ini
    return [], ""


def choose_folders(state, why=""):
    """Asks for the tables folders and saves them."""
    if not common.interactive():
        raise Error((why + " " if why else "") + "Run: %s tables <folder>" % common.CMD)
    current = state.get("table_folders") or []
    suggestions = vpx_table_folders()[0] or paths.common_table_folders()
    for _ in range(3):
        answer = common.UI.pick_folders(current, suggestions, why)
        if answer is None:
            raise Error("No tables folder given.")
        folders = [os.path.abspath(os.path.expanduser(f.strip().strip('"').strip())) for f in answer]
        folders = [f for f in folders if f]
        missing = [f for f in folders if not os.path.isdir(f)]
        if not folders:
            why = "Give at least one folder."
        elif missing:
            why = "Not found: %s" % ", ".join(missing)
        else:
            set_folders(state, folders)
            return folders
        say(why)
    raise Error("No tables folder given.")


def set_folders(state, folders):
    state["table_folders"] = list(folders)
    common.save_state(state)
    common.log("tables folders: %s" % "; ".join(folders) if folders else "tables folders: VPX's")
    if folders:
        say("Tables folders: %s" % "; ".join(folders))


def table_roots(folders):
    """The folders that exist, each once, as real paths."""
    out, seen = [], set()
    for folder in folders:
        real = os.path.realpath(folder)
        key = os.path.normcase(real)
        if key in seen:
            continue
        seen.add(key)
        if os.path.isdir(folder):
            out.append(real)
        else:
            say("Tables folder %s not found, skipped." % folder)
    return out


def find_table_folders(roots):
    """Every folder that is a table: holds a .vpx at its top level, or is
    a folder pack (manifest.json). Searched all the way down like VPX's
    frontend, skipping hidden folders and asset folders.
    Returns (table folders, loose tables): a .vpx right in a tables
    folder has no folder of its own to put medias/ in, and is skipped."""
    tables, loose, visited = [], [], set()
    for root in roots:
        pending = [root]
        while pending:
            folder = pending.pop()
            real = os.path.realpath(folder)
            if os.path.normcase(real) in visited:
                continue
            visited.add(os.path.normcase(real))
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            has_vpx = False
            for entry in entries:
                try:
                    if entry.is_dir():
                        low = entry.name.lower()
                        if entry.name.startswith(".") or low in ASSET_FOLDERS:
                            continue
                        if os.path.isfile(os.path.join(entry.path, "manifest.json")):
                            tables.append(os.path.realpath(entry.path))
                        else:
                            pending.append(entry.path)
                    elif entry.is_file() and entry.name.lower().endswith(".vpx"):
                        has_vpx = True
                except OSError:
                    continue
            if has_vpx:
                if folder == root:
                    loose.append(folder)
                else:
                    tables.append(real)
    return sorted(set(tables), key=str.lower), loose


def assign_labels(parents, labels):
    """A label for every folder tables sit in: the one it had before, or
    its own name made unique (tables, tables-2). No slashes, never
    starting with a dot. labels ({label: path}) is updated in place.
    Returns {path: label}."""
    by_path = {os.path.normcase(path): label for label, path in labels.items()}
    out = {}
    for path in parents:
        if os.path.normcase(path) in by_path:
            out[path] = by_path[os.path.normcase(path)]
            continue
        base = os.path.basename(path.rstrip("/\\")) or "tables"
        base = base.replace("/", "-").replace("\\", "-").replace(":", "-").lstrip(".") or "tables"
        label, n = base, 2
        while label in labels:
            label = "%s-%d" % (base, n)
            n += 1
        labels[label] = path
        out[path] = label
    return out


# --- Media ------------------------------------------------------------------

def media_tag(name):
    """"(Wheel) Foo.png" -> "Wheel": the text between the first ( and ),
    as VPX reads it. None for an untagged file."""
    if not name.startswith("(") or ")" not in name:
        return None
    return name[1:name.index(")")].strip()


class HashCache:
    def __init__(self):
        self.data = common.read_json(paths.CACHE_FILE, {})
        self.used = {}

    def sha1(self, path):
        st = os.stat(path)
        entry = self.data.get(path)
        if isinstance(entry, list) and len(entry) == 3 and entry[0] == st.st_size and entry[1] == st.st_mtime_ns:
            self.used[path] = entry
            return entry[2]
        h = hashlib.sha1()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        entry = [st.st_size, st.st_mtime_ns, h.hexdigest()]
        self.used[path] = entry
        return entry[2]

    def save(self):
        # Only what this scan saw, so moved and deleted files drop out.
        try:
            common.write_json(paths.CACHE_FILE, self.used)
        except OSError:
            pass


def vpinfe_info(folder, vpx_names):
    """The scan's "info" from a VPinFE .info file: its alt_vpsid, and per
    table file the VPS file id, version, ROM and authors. Never the user
    block, the hashes or the media list."""
    name = os.path.basename(folder)
    candidates = [name + ".info"] + [os.path.splitext(v)[0] + ".info" for v in vpx_names]
    try:
        candidates += sorted(e for e in os.listdir(folder) if e.lower().endswith(".info"))
    except OSError:
        pass
    seen = set()
    for c in candidates:
        if c in seen:
            continue
        seen.add(c)
        data = common.read_json(os.path.join(folder, c), {})
        vp = data.get("vpinfe")
        if not isinstance(vp, dict):
            continue
        info = {}
        if isinstance(vp.get("alt_vpsid"), str) and vp["alt_vpsid"].strip():
            info["alt_vpsid"] = vp["alt_vpsid"].strip()
        files = []
        manifest = vp.get("manifest") if isinstance(vp.get("manifest"), dict) else {}
        for t in manifest.get("tables") or []:
            if not isinstance(t, dict):
                continue
            entry = {}
            for src, dst in (("file", "file"), ("id", "vps_file_id"), ("version", "version"), ("rom", "rom")):
                if isinstance(t.get(src), str) and t[src].strip():
                    entry[dst] = t[src].strip()
            authors = [a for a in t.get("authors") or [] if isinstance(a, str) and a.strip()]
            if authors:
                entry["authors"] = authors
            if entry:
                files.append(entry)
        if files:
            info["tables"] = files
        return info
    return {}


def scan_table(folder, label, types, cache, remembered):
    name = os.path.basename(folder)
    entry = {"folder": name, "root": label}
    try:
        top = sorted(os.listdir(folder))
    except OSError:
        top = []
    vpx = [f for f in top if f.lower().endswith(".vpx") and os.path.isfile(os.path.join(folder, f))]
    b2s = [f for f in top if f.lower().endswith(".directb2s") and os.path.isfile(os.path.join(folder, f))]
    if vpx:
        entry["vpx"] = vpx
    if b2s:
        entry["b2s"] = b2s
    try:
        roms = sorted(f[:-4] for f in os.listdir(os.path.join(folder, "pinmame", "roms"))
                      if f.lower().endswith(".zip"))
    except OSError:
        roms = []
    if roms:
        entry["roms"] = roms
    info = vpinfe_info(folder, vpx)
    if info:
        entry["info"] = info
    vps_id = remembered.get("%s/%s" % (label, name))
    if vps_id:
        entry["vps_id"] = vps_id
    media = []
    medias = os.path.join(folder, "medias")
    try:
        files = sorted(os.listdir(medias))
    except OSError:
        files = []
    for f in files:
        tag = media_tag(f)
        if tag is None or tag.lower() not in types:
            continue
        path = os.path.join(medias, f)
        if not os.path.isfile(path):
            continue
        try:
            media.append({"file": f, "size": os.path.getsize(path), "sha1": cache.sha1(path)})
        except OSError:
            continue
        if len(media) >= MAX_MEDIA:
            say("%s: more than %d media files, the rest aren't sent." % (name, MAX_MEDIA))
            break
    entry["media"] = media
    return entry


def build_scan(state, types, roots):
    """The scan document and {label: path} for the folders it names."""
    folders, loose = find_table_folders(roots)
    for folder in loose:
        say("Tables right in %s (not in a folder of their own) are skipped." % folder)
    if not folders:
        raise Error("No tables found in %s. Each table needs a folder of its own." % ", ".join(roots))
    parents = sorted({os.path.dirname(f) for f in folders}, key=str.lower)
    if len(parents) > MAX_ROOTS:
        say("Tables are in %d different folders; only the first %d are sent." % (len(parents), MAX_ROOTS))
        parents = parents[:MAX_ROOTS]
    labels = assign_labels(parents, state["labels"])
    types = {t.lower() for t in types}
    cache = HashCache()
    tables = []
    for i, folder in enumerate(folders, 1):
        common.UI.progress(i, len(folders), "Scanning tables")
        parent = os.path.dirname(folder)
        name = os.path.basename(folder)
        if parent not in labels or name.startswith("."):
            continue
        if len(tables) >= MAX_TABLES:
            say("More than %d tables; the rest aren't sent." % MAX_TABLES)
            break
        tables.append(scan_table(folder, labels[parent], types, cache, state["matches"]))
    cache.save()
    used = {labels[p]: p for p in parents}
    scan = {
        "format": 1,
        "profile": state.get("profile") or "",
        "client": {"name": common.CMD, "version": __version__, "id": state["client_id"]},
        "root": ", ".join(sorted(used)),
        "roots": [{"label": label} for label in sorted(used)],
        "tables": tables,
    }
    return scan, used
