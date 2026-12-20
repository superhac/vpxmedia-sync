"""The sync itself: send the scan, then (after the person picked media on
the review page) download and apply the plan, report, and undo.

The website makes the choices; this only reports what the cabinet has
and carries out what was chosen (spec sections 1, 6 and 7)."""

import hashlib
import json
import os
import secrets
import shutil
import time

from . import api, common, paths, profile, tables
from .common import Error, NotSentYet, say

BACKUP = ".vpxmedia-backup"
KEEP_BACKUPS = 3
SENT_SCANS_KEPT = 20

# Names Windows can't hold, or would read as something else (":" writes
# an alternate data stream, "CON" is the console).
WIN_BAD_CHARS = set('<>:"|?*')
WIN_RESERVED = {"con", "prn", "aux", "nul"} | {"com%d" % i for i in range(1, 10)} \
    | {"lpt%d" % i for i in range(1, 10)}


# --- Send -------------------------------------------------------------------

def roots_for(state, override=None):
    """The tables folders to scan; asks when none are set anywhere."""
    folders, source = tables.configured_folders(state, override)
    if not folders:
        folders = tables.choose_folders(state, "Where are your tables? This is asked once.")
        source = "settings"
    roots = tables.table_roots(folders)
    if not roots:
        raise Error("None of the tables folders exist (%s). Change them in Settings, or run: "
                    "%s tables <folder>" % ("; ".join(folders), common.CMD))
    if source not in ("settings", "--tables"):
        say("Tables folders from %s." % source)
    return roots


def send(dry_run=False, folders=None):
    """Scans and uploads. Returns the review URL ("" on a dry run)."""
    state = common.load_state()
    client = api.Client()
    if dry_run:
        types = tables.STANDARD_TYPES
        if common.read_key():
            _, me = client.call("GET", "/me")
            types = me.get("standard_types") or types
        scan, _ = tables.build_scan(state, types, roots_for(state, folders))
        say(json.dumps(scan, indent=1, ensure_ascii=False))
        return ""
    _, me = client.call("GET", "/me")
    if 1 not in (me.get("formats") or [1]):
        raise Error("This vpxmedia server no longer reads this client's scans. Update %s." % common.CMD)
    if me.get("spec_version"):
        common.log("server spec %s" % me["spec_version"])
    if not profile.valid(state.get("profile")):
        profile.choose(client, state, "This cabinet has no vpxmedia profile yet.")
        say()
    roots = roots_for(state, folders)
    say("Scanning the tables as profile %s..." % state["profile"])
    scan, roots = tables.build_scan(state, me.get("standard_types") or tables.STANDARD_TYPES, roots)
    n_media = sum(len(t["media"]) for t in scan["tables"])
    say("%d tables, %d media files. Sending..." % (len(scan["tables"]), n_media))
    status, reply = client.call("POST", "/scans", scan)
    if status == 409:
        raise Error("vpxmedia didn't take the table list: %s\n\nAn account can have up to 10 "
                    "cabinet profiles. Remove one on %s, or pick one of this account's\n"
                    "profiles (Settings > Profile, or: %s profile)." % (
                        reply.get("error") or "too many profiles", api.BASE, common.CMD))
    scan_id = reply.get("scan_id") or ""
    if not scan_id:
        raise Error("vpxmedia didn't return a scan id.")
    review_url = reply.get("review_url") or api.BASE
    state["scans"][scan_id] = {"roots": roots, "created": int(time.time()), "review_url": review_url}
    for old in sorted(state["scans"], key=lambda s: state["scans"][s].get("created", 0))[:-SENT_SCANS_KEPT]:
        del state["scans"][old]
    # The name as the server keeps it (its first spelling).
    if profile.valid(reply.get("profile")) and profile.same(reply["profile"], state["profile"]):
        state["profile"] = reply["profile"]
    common.save_state(state)
    common.log("sent scan %s as %s: %d tables, %d media" % (scan_id, state["profile"], len(scan["tables"]), n_media))
    s = reply.get("summary") or {}
    say()
    say("Sent. %s tables: %s matched, %s to check, %s not matched." % (
        s.get("tables", len(scan["tables"])), s.get("matched", "?"), s.get("need_check", "?"),
        s.get("unmatched", "?")))
    if s.get("missing_types") is not None:
        say("Media types the cabinet is missing: %s." % s["missing_types"])
    if s.get("new_tables") or s.get("new_files"):
        say("Since the last scan: %s new tables, %s new library files." % (
            s.get("new_tables", 0), s.get("new_files", 0)))
    say()
    if reply.get("other_client"):
        say("Note: profile %s's last table list came from another install. If this" % state["profile"])
        say("cabinet was reinstalled, that's expected. If another cabinet syncs as")
        say("%s too, give one of them its own profile, or each one's table list" % state["profile"])
        say("will replace the other's.")
        say()
        common.log("profile %s: last scan was from another client" % state["profile"])
    say("Now open the review page, logged in to the same account (pick cabinet")
    say("%s there if the page asks):" % state["profile"])
    say()
    say("    " + review_url)
    say()
    say("Check the matches, pick the media, and click \"Send to cabinet\".")
    say("Then come back here and download.")
    return review_url


# --- Checking the plan ------------------------------------------------------

def bad_name(name):
    if (not isinstance(name, str) or not name or "/" in name or "\\" in name
            or name in (".", "..") or name.startswith(".") or any(ord(c) < 32 for c in name)):
        return True
    if paths.WINDOWS:
        if any(c in WIN_BAD_CHARS for c in name) or name[-1] in " .":
            return True
        if name.split(".")[0].strip().lower() in WIN_RESERVED:
            return True
    return False


def validate(plan, roots):
    """Every item checked before anything is written (spec 7.2). Returns
    (good items, [(item, why)] refused)."""
    good, refused = [], []
    seen = set()
    for item in plan.get("items") or []:
        if not isinstance(item, dict) or not isinstance(item.get("n"), int):
            refused.append(({"n": None}, "not a plan item"))
            continue
        replaces = item.get("replaces") or []
        if item["n"] in seen:
            why = "item number used twice"
        elif item.get("root") not in roots:
            why = "unknown tables folder %r" % item.get("root")
        elif bad_name(item.get("table")):
            why = "bad table name %r" % item.get("table")
        elif bad_name(item.get("name")):
            why = "bad file name %r" % item.get("name")
        elif not isinstance(replaces, list) or any(bad_name(r) for r in replaces):
            why = "bad file name in replaces"
        elif not api.check_url(item.get("url")):
            why = "download not from %s" % api.BASE
        elif not isinstance(item.get("size"), int) or isinstance(item.get("size"), bool) or item["size"] < 0:
            why = "no size"
        elif not isinstance(item.get("sha1"), str) or len(item["sha1"]) != 40:
            why = "no SHA-1"
        elif not os.path.isdir(os.path.join(roots[item["root"]], item["table"])):
            why = "table folder not found"
        else:
            why = None
        seen.add(item["n"])
        if why:
            refused.append((item, why))
        else:
            good.append(item)
    return good, refused


# --- Journals ---------------------------------------------------------------

def journal_path(scan_id):
    return os.path.join(paths.JOURNALS, scan_id + ".json")


def save_journal(j):
    common.write_json(journal_path(j["scan_id"]), j)


def journals():
    out = []
    try:
        names = os.listdir(paths.JOURNALS)
    except OSError:
        return out
    for f in names:
        if f.endswith(".json"):
            j = common.read_json(os.path.join(paths.JOURNALS, f), {})
            if j.get("scan_id"):
                out.append(j)
    return sorted(out, key=lambda j: j.get("started", 0))


# --- Download ---------------------------------------------------------------

def medias_of(roots, item):
    return os.path.join(roots[item["root"]], item["table"], "medias")


def backup_dir(roots, scan_id, item):
    return os.path.join(roots[item["root"]], BACKUP, scan_id, item["table"], "medias")


def show_plan(items, refused, skipped):
    by_table = {}
    for item in items:
        by_table.setdefault((item["root"], item["table"]), []).append(item)
    total = 0
    for (root, table), its in sorted(by_table.items(), key=lambda kv: (kv[0][1].lower(), kv[0][0])):
        say(table)
        for item in sorted(its, key=lambda i: i["n"]):
            total += item["size"]
            say("  %-8s %s  (%s)" % (item.get("action") or "add", item["name"], common.human(item["size"])))
            for r in item.get("replaces") or []:
                say("           replaces %s" % r)
    if skipped:
        say()
        say("Not in this download (%d):" % len(skipped))
        for s in skipped:
            say("  %s %s: %s" % (s.get("folder", ""), s.get("type", ""), s.get("reason", "")))
    if refused:
        say()
        say("Refused, unsafe or not for this cabinet (%d):" % len(refused))
        for item, why in refused:
            say("  #%s %s %s: %s" % (item.get("n"), item.get("table", ""), item.get("name", ""), why))
    say()
    say("%d files, %s." % (len(items), common.human(total)))
    return total


def move(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.lexists(dst):
        base, ext = os.path.splitext(dst)
        n = 2
        while os.path.lexists("%s.%d%s" % (base, n, ext)):
            n += 1
        dst = "%s.%d%s" % (base, n, ext)
    shutil.move(src, dst)
    return dst


def apply_item(j, item, roots):
    """Spec 7.1: download to a .part file in medias/, check it, move what
    it replaces to the backup folder, rename. Each step is recorded in
    the journal before the next."""
    rec = j["items"].setdefault(str(item["n"]), {"moved": []})
    medias = medias_of(roots, item)
    os.makedirs(medias, exist_ok=True)
    part = os.path.join(medias, ".vpxmedia-%s.part" % secrets.token_hex(6))
    try:
        api.fetch(item, part)
        backup = backup_dir(roots, j["scan_id"], item)
        names = list(item.get("replaces") or [])
        if item["name"] not in names:
            names.append(item["name"])
        for name in names:
            src = os.path.join(medias, name)
            if os.path.lexists(src):
                dst = move(src, os.path.join(backup, name))
                rec["moved"].append([src, dst])
                save_journal(j)
        final = os.path.join(medias, item["name"])
        os.replace(part, final)
        rec["written"] = final
        rec["sha1"] = item["sha1"]
        rec["result"] = "ok"
        rec.pop("error", None)
    except (Error, OSError) as e:
        rec["result"] = "failed"
        rec["error"] = str(e)
    finally:
        if os.path.lexists(part):
            try:
                os.remove(part)
            except OSError:
                pass
    save_journal(j)
    return rec


def send_report(client, j):
    items = []
    for item in j["plan"].get("items") or []:
        n = item.get("n") if isinstance(item, dict) else None
        if not isinstance(n, int):
            continue
        rec = j["items"].get(str(n), {})
        entry = {"n": n, "result": rec.get("result") or "skipped"}
        if rec.get("error"):
            entry["error"] = rec["error"][:200]
        items.append(entry)
    status, reply = client.call("POST", "/scans/%s/report" % j["scan_id"], {"items": items})
    j["reported"] = True
    j["counts"] = reply.get("counts") or {}
    save_journal(j)
    common.log("reported scan %s (HTTP %d): %s" % (j["scan_id"], status, json.dumps(j["counts"])))
    return j["counts"]


def remember_matches(client, j):
    """Spec 7.4: sure matches (exact, high, or confirmed by the person)
    are sent as vps_id next time."""
    try:
        _, scan = client.call("GET", "/scans/%s" % j["scan_id"])
    except Error:
        return
    state = common.load_state()
    for t in scan.get("tables") or []:
        m = t.get("match") or {}
        if m.get("vps_id") and (m.get("confidence") in ("exact", "high") or m.get("how") == "person"):
            # "folder" is the table as the scan identifies it
            # (label/folder); "root" and "name" are its parts.
            if t.get("root") and t.get("name"):
                key = "%s/%s" % (t["root"], t["name"])
            else:
                key = t.get("folder") or ""
            if "/" in key:
                state["matches"][key] = m["vps_id"]
    common.save_state(state)


def remove_backup(j):
    for path in (j.get("roots") or {}).values():
        shutil.rmtree(os.path.join(path, BACKUP, j["scan_id"]), ignore_errors=True)
        try:
            os.rmdir(os.path.join(path, BACKUP))
        except OSError:
            pass


def prune_backups():
    """Keeps the backups of the last KEEP_BACKUPS downloads; older ones
    (and their undo) go."""
    done = [j for j in journals() if j.get("finished") and not j.get("undone")]
    done.sort(key=lambda j: j["finished"])
    for j in done[:-KEEP_BACKUPS]:
        remove_backup(j)
        try:
            os.remove(journal_path(j["scan_id"]))
        except OSError:
            pass
    for j in journals():
        if j.get("undone"):
            try:
                os.remove(journal_path(j["scan_id"]))
            except OSError:
                pass


def finish_pending_reports(client):
    for j in journals():
        if j.get("finished") and not j.get("reported"):
            say("Sending the report of an earlier download (%s)..." % j["scan_id"])
            send_report(client, j)


def pick_scan(client, state):
    """The newest scan sent to this cabinet, else why there's none.
    Asks for every profile's scans: a scan sent from here is this
    cabinet's whatever profile it went under. Scans of other profiles
    are other cabinets' and are never blamed on this one."""
    prof = state.get("profile") or ""
    _, data = client.call("GET", "/scans")
    scans = data.get("scans") or []
    for s in scans:
        if s.get("status") == "selected" and s.get("id") in state["scans"]:
            return s["id"]
    if prof:
        scans = [s for s in scans if s.get("id") in state["scans"] or profile.same(s.get("profile"), prof)]
    for s in scans:
        if s.get("status") == "selected":
            raise Error("The scan sent to the cabinet (%s) wasn't made here. "
                        "Send the table list from here first." % s.get("id"))
    if scans and scans[0].get("status") == "matched":
        url = (state["scans"].get(scans[0].get("id")) or {}).get("review_url") or api.BASE
        raise NotSentYet("Nothing has been sent to the cabinet yet. Open\n\n    %s\n\n"
                         "pick the media and click \"Send to cabinet\", then download again." % url, url)
    raise Error("Nothing to download. Send the table list first.")


def download(dry_run=False, yes=False, scan_id=None):
    """Returns (downloaded, failed)."""
    state = common.load_state()
    client = api.Client()
    if not dry_run:
        finish_pending_reports(client)
    # A download that was cut off half way is finished first.
    unfinished = [j for j in journals() if not j.get("finished") and not j.get("undone")]
    if scan_id is None and unfinished and not dry_run:
        scan_id = unfinished[-1]["scan_id"]
        say("Finishing the download that was cut off (%s)." % scan_id)
    if scan_id is None:
        scan_id = pick_scan(client, state)
    j = common.read_json(journal_path(scan_id), {})
    if j.get("finished"):
        raise Error("Scan %s was already downloaded." % scan_id)
    roots = j.get("roots") or (state["scans"].get(scan_id) or {}).get("roots")
    if not roots:
        raise Error("Scan %s wasn't made here. Send the table list from here first." % scan_id)
    for label, path in roots.items():
        if not os.path.isdir(path):
            raise Error("The tables folder %s (%s) is missing. Stopping." % (path, label))
    status, plan = client.call("GET", "/scans/%s/plan" % scan_id)
    if status == 409:
        if j.get("plan"):
            plan = j["plan"]
        else:
            raise Error("No download list for scan %s: %s" % (scan_id, plan.get("error") or "not sent yet"))
    items, refused = validate(plan, roots)
    say()
    total = show_plan(items, refused, plan.get("skipped") or [])
    if not items:
        say("Nothing to download.")
        if not dry_run and not refused:
            j = j or {"scan_id": scan_id, "items": {}, "started": int(time.time())}
            j.update(plan=plan, roots=roots, finished=int(time.time()))
            save_journal(j)
            send_report(client, j)
        return 0, 0
    if dry_run:
        say("Dry run: nothing was changed.")
        return 0, 0
    if not yes and not common.ask("Download %d files (%s) and put them in the tables' medias folders?"
                                  % (len(items), common.human(total))):
        say("Nothing was changed.")
        raise Error("Download cancelled.")
    if not j:
        j = {"scan_id": scan_id, "items": {}, "started": int(time.time())}
    j.update(plan=plan, roots=roots)
    for item, why in refused:
        if isinstance(item.get("n"), int):
            j["items"][str(item["n"])] = {"result": "failed", "error": "refused: " + why, "moved": []}
    save_journal(j)
    common.log("downloading scan %s: %d items" % (scan_id, len(items)))
    ok = failed = 0
    ordered = sorted(items, key=lambda x: x["n"])
    for i, item in enumerate(ordered, 1):
        common.UI.progress(i - 1, len(ordered), "Downloading")
        rec = j["items"].get(str(item["n"])) or {}
        if rec.get("result") == "ok":
            ok += 1
            continue
        say("[%d/%d] %s: %s" % (i, len(items), item["table"], item["name"]))
        rec = apply_item(j, item, roots)
        if rec["result"] == "ok":
            ok += 1
        else:
            failed += 1
            say("        failed: %s" % rec.get("error"))
    common.UI.progress(len(ordered), len(ordered), "Downloading")
    j["finished"] = int(time.time())
    save_journal(j)
    counts = send_report(client, j)
    remember_matches(client, j)
    prune_backups()
    say()
    say("Done: %d downloaded, %d failed." % (ok, failed + len(refused)))
    if counts:
        say("vpxmedia counts: %s added, %s replaced, %s skipped, %s failed." % (
            counts.get("added", 0), counts.get("replaced", 0), counts.get("skipped", 0), counts.get("failed", 0)))
    say("Replaced files are in %s%s<scan> in each tables folder; Undo puts them back." % (BACKUP, os.sep))
    return ok, failed


# --- Undo -------------------------------------------------------------------

def file_sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def undoable():
    return [j for j in journals() if not j.get("undone") and j.get("items")]


def undo(scan_id=None):
    candidates = undoable()
    if scan_id:
        candidates = [j for j in candidates if j["scan_id"] == scan_id]
    if not candidates:
        raise Error("Nothing to undo." if not scan_id else "No download of scan %s to undo." % scan_id)
    j = max(candidates, key=lambda j: j.get("finished") or j.get("started") or 0)
    say("Undoing the download of scan %s..." % j["scan_id"])
    removed = restored = kept = 0
    for n in sorted(j["items"], key=lambda k: int(k), reverse=True):
        rec = j["items"][n]
        written = rec.get("written")
        if written and os.path.lexists(written):
            try:
                same = file_sha1(written).lower() == (rec.get("sha1") or "").lower()
            except OSError:
                same = False
            if same:
                os.remove(written)
                removed += 1
            else:
                # Someone's own file now: it stays, and so do the backups
                # it replaced (two files of one type would leave the
                # frontend picking either).
                say("  %s was changed since; left alone, its backup stays." % written)
                kept += 1
                continue
        for src, dst in reversed(rec.get("moved") or []):
            if not os.path.lexists(dst):
                continue
            if os.path.lexists(src):
                say("  %s exists; its backup stays in %s." % (src, dst))
                kept += 1
                continue
            shutil.move(dst, src)
            restored += 1
    j["undone"] = int(time.time())
    save_journal(j)
    if not kept:
        remove_backup(j)
    common.log("undid scan %s: %d removed, %d restored, %d kept" % (j["scan_id"], removed, restored, kept))
    say("Done: %d downloaded files removed, %d files put back." % (removed, restored))
    return removed, restored


# --- List, auto-missing -----------------------------------------------------

def list_scans():
    state = common.load_state()
    _, data = api.Client().call("GET", "/scans")
    local = {j["scan_id"]: j for j in journals()}
    scans = data.get("scans") or []
    if not scans:
        say("No scans.")
    for s in scans:
        j = local.get(s.get("id"), {})
        here = ("undone" if j.get("undone") else "downloaded" if j.get("finished")
                else "cut off" if j else "sent from here" if s.get("id") in state["scans"] else "")
        say("%-12s %s  %-12s %-9s %5s tables  %s" % (
            s.get("id"), time.strftime("%Y-%m-%d %H:%M", time.localtime(s.get("created") or 0)),
            s.get("profile") or "-", s.get("status"), s.get("tables_n"), here))
    return scans


def auto_missing(scan_id):
    """Makes the plan without the website (testing only)."""
    status, plan = api.Client().call("POST", "/scans/%s/select" % scan_id, {"auto": "missing"})
    if status == 409:
        raise Error(plan.get("error") or "scan %s can't be changed" % scan_id)
    say("Plan made: %d items, %d skipped." % (len(plan.get("items") or []), len(plan.get("skipped") or [])))
