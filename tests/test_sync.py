"""Tests for vpxmedia_sync, against a fake vpxmedia server on 127.0.0.1.
No network.

    python3 -m unittest discover -s tests
"""

import hashlib
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import fakeserver  # noqa: E402
from fakeserver import KEY, TYPES  # noqa: E402
from vpxmedia_sync import api, cli, common, paths, profile, sync, tables  # noqa: E402


def sha1(data):
    return hashlib.sha1(data).hexdigest()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = fakeserver.Fake()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), None)
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]
        cls.server.RequestHandlerClass = fakeserver.handler_for(cls.fake, cls.base)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vpxmedia-sync-test-")
        self.saved_dirs = (paths.CONFIG, paths.CACHE, paths.STATE)
        paths.set_dirs(os.path.join(self.tmp, "config"), os.path.join(self.tmp, "cache"),
                       os.path.join(self.tmp, "state"))
        self.patches = [
            mock.patch.object(api, "BASE", self.base),
            mock.patch.object(api, "API", self.base + "/api/v1"),
            mock.patch("time.sleep", lambda s: None),
            mock.patch.object(paths, "vpx_pref_base", lambda: os.path.join(self.tmp, "VPinballX")),
            mock.patch.object(paths, "vpx_legacy_inis", lambda: []),
        ]
        for p in self.patches:
            p.start()
        common.set_ui(common.ConsoleUI())
        self.tables = os.path.join(self.tmp, "tables")
        os.makedirs(self.tables)
        self.vpx_folders = [self.tables]
        f = self.fake
        f.scans.clear()
        f.files.clear()
        f.requests.clear()
        f.plan_items = []
        f.key = KEY
        f.profiles.clear()
        f.max_profiles = 10
        # Most tests are about one cabinet that already has its profile.
        state = common.load_state()
        state["profile"] = "basement"
        common.save_state(state)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        paths.set_dirs(*self.saved_dirs)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_table(self, folder, vpx=None, media=(), root=None, info=None):
        path = os.path.join(root or self.tables, folder)
        os.makedirs(os.path.join(path, "medias"), exist_ok=True)
        vpx = vpx or folder
        open(os.path.join(path, vpx + ".vpx"), "wb").close()
        for name, data in media:
            with open(os.path.join(path, "medias", name), "wb") as f:
                f.write(data)
        if info is not None:
            with open(os.path.join(path, folder + ".info"), "w") as f:
                json.dump(info, f)
        return path

    def run_cmd(self, *argv, stdin_tty=False, inputs=()):
        out = io.StringIO()
        answers = iter(inputs)
        with redirect_stdout(out), \
                mock.patch.object(sys.stdin, "isatty", lambda: stdin_tty), \
                mock.patch("builtins.input", lambda *a: next(answers)), \
                mock.patch("getpass.getpass", lambda *a: next(answers)), \
                mock.patch.object(common, "open_browser", lambda url: True), \
                mock.patch.object(tables, "vpx_table_folders",
                                  lambda: (list(self.vpx_folders), "VPinballX.ini")):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def save_key(self):
        common.save_key(KEY)


class TestTables(Base):
    def test_finds_nested_tables_and_skips_the_rest(self):
        self.make_table("A (X 1990)")
        os.makedirs(os.path.join(self.tables, "Bally"))
        self.make_table("B (Bally 1991)", root=os.path.join(self.tables, "Bally"))
        self.make_table(".hidden")
        self.make_table("_old")
        os.makedirs(os.path.join(self.tables, "C", "autosave"))
        open(os.path.join(self.tables, "C", "autosave", "c.vpx"), "wb").close()
        os.makedirs(os.path.join(self.tables, "A (X 1990)", "pinmame", "x"))
        open(os.path.join(self.tables, "A (X 1990)", "pinmame", "x", "y.vpx"), "wb").close()
        open(os.path.join(self.tables, "loose.vpx"), "wb").close()
        root = os.path.realpath(self.tables)
        folders, loose = tables.find_table_folders([root])
        self.assertEqual([os.path.basename(f) for f in folders], ["_old", "A (X 1990)", "B (Bally 1991)"])
        self.assertEqual(loose, [root])

    def test_two_table_folders(self):
        spike = os.path.join(self.tmp, "spike-tables")
        self.make_table("A (X 1990)")
        self.make_table("S (Stern 2020)", root=spike)
        roots = tables.table_roots([self.tables, spike, self.tables])
        scan, labels = tables.build_scan(common.load_state(), TYPES, roots)
        self.assertEqual(labels, {"tables": os.path.realpath(self.tables),
                                  "spike-tables": os.path.realpath(spike)})
        self.assertEqual(sorted((t["root"], t["folder"]) for t in scan["tables"]),
                         [("spike-tables", "S (Stern 2020)"), ("tables", "A (X 1990)")])

    def test_labels_unique_and_stable(self):
        labels = {}
        a, b = "/x/tables", "/y/tables"
        out = tables.assign_labels([a, b], labels)
        self.assertEqual(out, {a: "tables", b: "tables-2"})
        out = tables.assign_labels([b], labels)
        self.assertEqual(out, {b: "tables-2"})
        self.assertEqual(tables.assign_labels(["/z/.dots"], labels), {"/z/.dots": "dots"})

    def test_scan_contents(self):
        info = {"vpinfe": {"game_id": "G", "alt_vpsid": "ALT", "manifest": {
                    "tables": [{"file": "A.vpx", "id": "FILEID", "version": "1.0", "rom": "afm",
                                "authors": ["x"], "file_hash": "secret"}],
                    "media": [{"file": "medias/wheel.png"}]}},
                "User": {"RunCount": 5}}
        path = self.make_table("A (X 1990)", vpx="A", info=info, media=[
            ("(Wheel) A.png", b"wheel"), ("(Backglass) A.png", b"bg"), ("wheel.png", b"w"),
            ("(logo) A.png", b"logo")])
        open(os.path.join(path, "A.directb2s"), "wb").close()
        os.makedirs(os.path.join(path, "pinmame", "roms"))
        open(os.path.join(path, "pinmame", "roms", "afm_113b.zip"), "wb").close()
        state = common.load_state()
        state["matches"]["tables/A (X 1990)"] = "REMEMBERED"
        scan, roots = tables.build_scan(state, TYPES, tables.table_roots([self.tables]))
        self.assertEqual(roots, {"tables": os.path.realpath(self.tables)})
        self.assertEqual(scan["roots"], [{"label": "tables"}])
        self.assertEqual(scan["client"]["name"], "vpxmedia-sync")
        t = scan["tables"][0]
        self.assertEqual(t["folder"], "A (X 1990)")
        self.assertEqual(t["root"], "tables")
        self.assertEqual(t["vpx"], ["A.vpx"])
        self.assertEqual(t["b2s"], ["A.directb2s"])
        self.assertEqual(t["roms"], ["afm_113b"])
        self.assertEqual(t["vps_id"], "REMEMBERED")
        self.assertEqual(t["info"], {"alt_vpsid": "ALT", "tables": [
            {"file": "A.vpx", "vps_file_id": "FILEID", "version": "1.0", "rom": "afm", "authors": ["x"]}]})
        self.assertEqual(sorted(x["file"] for x in t["media"]), ["(Wheel) A.png", "(logo) A.png"])
        w = [x for x in t["media"] if x["file"] == "(Wheel) A.png"][0]
        self.assertEqual((w["size"], w["sha1"]), (5, sha1(b"wheel")))
        text = json.dumps(scan, ensure_ascii=False)
        self.assertNotIn(self.tmp, text)
        self.assertNotIn(os.path.realpath(self.tmp), text)
        self.assertNotIn("secret", text)
        self.assertNotIn("RunCount", text)

    def test_hash_cache_reused(self):
        self.make_table("A", media=[("(Wheel) A.png", b"wheel")])
        state = common.load_state()
        roots = tables.table_roots([self.tables])
        tables.build_scan(state, TYPES, roots)
        with mock.patch.object(tables.hashlib, "sha1", side_effect=AssertionError("hashed again")):
            scan, _ = tables.build_scan(state, TYPES, roots)
        self.assertEqual(scan["tables"][0]["media"][0]["sha1"], sha1(b"wheel"))

    def test_media_tag(self):
        self.assertEqual(tables.media_tag("(Wheel) x.png"), "Wheel")
        self.assertIsNone(tables.media_tag("wheel.png"))
        self.assertIsNone(tables.media_tag("(Wheel x.png"))


class TestFolders(Base):
    def write_ini(self, version, value):
        folder = os.path.join(self.tmp, "VPinballX", *([version] if version else []))
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "VPinballX.ini"), "w") as f:
            f.write("[Player]\nBGSet = 0\n\n[Frontend]\nTableFolders = %s\n" % value)

    def test_newest_vpx_settings_win(self):
        self.write_ini("", "/old")
        self.write_ini("10.8", "/a")
        self.write_ini("10.10", '"/b"; ~/c ;')
        folders, ini = tables.vpx_table_folders()
        self.assertEqual(folders, ["/b", os.path.expanduser("~/c")])
        self.assertTrue(ini.endswith(os.path.join("10.10", "VPinballX.ini")))

    def test_no_vpx_settings(self):
        self.assertEqual(tables.vpx_table_folders(), ([], ""))

    def test_saved_folders_before_vpx_and_override_before_both(self):
        state = common.load_state()
        with mock.patch.object(tables, "vpx_table_folders", lambda: (["/vpx"], "ini")):
            self.assertEqual(tables.configured_folders(state), (["/vpx"], "ini"))
            state["table_folders"] = ["/mine"]
            self.assertEqual(tables.configured_folders(state), (["/mine"], "settings"))
            self.assertEqual(tables.configured_folders(state, ["/cli"])[0], ["/cli"])

    def test_no_folders_without_keyboard(self):
        common.save_key(KEY)
        self.vpx_folders = []
        self.make_table("T (X 1990)")
        code, out = self.run_cmd("send")
        self.assertEqual(code, 1)
        self.assertIn("vpxmedia-sync tables", out)
        self.assertEqual(self.fake.scans, {})

    def test_asked_once_and_kept(self):
        common.save_key(KEY)
        self.vpx_folders = []
        self.make_table("T (X 1990)")
        code, out = self.run_cmd("send", stdin_tty=True,
                                 inputs=[os.path.join(self.tmp, "nowhere"), '"%s"' % self.tables])
        self.assertEqual(code, 0, out)
        self.assertIn("Not found", out)
        self.assertEqual(common.load_state()["table_folders"], [os.path.abspath(self.tables)])
        code, out = self.run_cmd("send")
        self.assertEqual(code, 0, out)

    def test_tables_command(self):
        code, out = self.run_cmd("tables", self.tables)
        self.assertEqual(code, 0, out)
        self.assertEqual(common.load_state()["table_folders"], [os.path.abspath(self.tables)])
        code, out = self.run_cmd("tables", os.path.join(self.tmp, "nowhere"))
        self.assertEqual(code, 1)
        code, out = self.run_cmd("tables", "--vpx")
        self.assertEqual(common.load_state()["table_folders"], [])

    def test_send_with_tables_flag(self):
        common.save_key(KEY)
        other = os.path.join(self.tmp, "other")
        self.make_table("O (Y 2000)", root=other)
        code, out = self.run_cmd("send", "--tables", other)
        self.assertEqual(code, 0, out)
        self.assertEqual([t["folder"] for t in self.fake.scans["s1"]["scan"]["tables"]], ["O (Y 2000)"])


class TestValidate(Base):
    def item(self, **kw):
        os.makedirs(os.path.join(self.tables, "T", "medias"), exist_ok=True)
        it = {"n": 1, "root": "tables", "table": "T", "action": "add", "type": "Wheel",
              "url": self.base + "/media/B/x.webp", "size": 3, "sha1": "a" * 40,
              "name": "(Wheel) T.webp", "replaces": []}
        it.update(kw)
        return it

    def check(self, **kw):
        good, refused = sync.validate({"items": [self.item(**kw)]}, {"tables": self.tables})
        return refused[0][1] if refused else None

    def test_good(self):
        self.assertIsNone(self.check())

    def test_refusals(self):
        for kw in ({"table": "../x"}, {"table": "a/b"}, {"table": ".."}, {"table": ".x"},
                   {"name": "a\\b"}, {"name": "."}, {"name": ".x.webp"}, {"name": "../../etc"},
                   {"name": "a\nb"}, {"replaces": ["../x"]}, {"replaces": [".x"]},
                   {"root": "other"}, {"root": ""},
                   {"table": "Missing"}, {"url": "https://evil.example/media/x"},
                   {"url": self.base + "/api/v1/me"}, {"url": "ftp://127.0.0.1/media/x"},
                   {"sha1": "x"}, {"size": "3"}, {"size": True}):
            self.assertIsNotNone(self.check(**kw), kw)

    def test_windows_names(self):
        with mock.patch.object(paths, "WINDOWS", True):
            for name in ("(Wheel) a:b.png", "(Wheel) a?.png", "(Wheel) a.png ", "(Wheel) a.",
                         "CON.png", "nul", "com1.txt", "a|b", 'a"b'):
                self.assertTrue(sync.bad_name(name), name)
            self.assertFalse(sync.bad_name("(Wheel) Ripley's Believe It or Not! (Stern 2004).png"))
        with mock.patch.object(paths, "WINDOWS", False):
            self.assertFalse(sync.bad_name("(Wheel) a:b.png"))


class TestFlow(Base):
    def setup_table(self):
        self.save_key()
        old = b"old wheel"
        self.make_table("T (X 1990)", vpx="T", media=[("(Wheel) T.png", old)])
        wheel, info = b"new wheel", b"gameinfo!"
        self.fake.plan_items = [
            {"n": 1, "root": "tables", "table": "T (X 1990)", "action": "replace", "type": "Wheel",
             "url": self.base + self.fake.add_file("(Wheel) T.webp", wheel), "size": len(wheel),
             "sha1": sha1(wheel), "name": "(Wheel) T.webp", "replaces": ["(Wheel) T.png"]},
            {"n": 2, "root": "tables", "table": "T (X 1990)", "action": "add", "type": "GameInfo",
             "url": self.base + self.fake.add_file("(GameInfo) T.webp", info), "size": len(info),
             "sha1": sha1(info), "name": "(GameInfo) T.webp", "replaces": []},
        ]
        return old, wheel, info

    def medias(self):
        return sorted(os.listdir(os.path.join(self.tables, "T (X 1990)", "medias")))

    def test_send_download_undo(self):
        old, wheel, info = self.setup_table()
        code, out = self.run_cmd("send")
        self.assertEqual(code, 0, out)
        self.assertIn("/review/s1", out)
        sent = self.fake.scans["s1"]["scan"]
        self.assertEqual(sent["tables"][0]["media"][0]["sha1"], sha1(old))
        ua = [r[2].get("User-Agent") for r in self.fake.requests]
        self.assertTrue(all(u.startswith("vpxmedia-sync/") for u in ua))

        code, out = self.run_cmd("download", "--yes")
        self.assertEqual(code, 1, out)
        self.assertIn("Nothing has been sent", out)

        self.run_cmd("auto-missing", "s1")
        code, out = self.run_cmd("download", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("replaces (Wheel) T.png", out)
        self.assertEqual(self.medias(), ["(Wheel) T.png"])

        # No to the question: nothing changes.
        code, out = self.run_cmd("download", stdin_tty=True, inputs=["n"])
        self.assertEqual(code, 1, out)
        self.assertEqual(self.medias(), ["(Wheel) T.png"])

        code, out = self.run_cmd("download", "--yes")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.medias(), ["(GameInfo) T.webp", "(Wheel) T.webp"])
        backup = os.path.join(self.tables, ".vpxmedia-backup", "s1", "T (X 1990)", "medias", "(Wheel) T.png")
        with open(backup, "rb") as f:
            self.assertEqual(f.read(), old)
        self.assertEqual(self.fake.scans["s1"]["report"],
                         {"items": [{"n": 1, "result": "ok"}, {"n": 2, "result": "ok"}]})
        # The media library is public: the key never goes there.
        media_gets = [r for r in self.fake.requests if r[1].startswith("/media/")]
        self.assertTrue(media_gets)
        self.assertTrue(all("Authorization" not in r[2] for r in media_gets))
        # Sure matches are remembered for the next scan.
        self.assertEqual(common.load_state()["matches"], {"tables/T (X 1990)": "VPST ("})

        code, out = self.run_cmd("undo")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.medias(), ["(Wheel) T.png"])
        self.assertFalse(os.path.exists(os.path.join(self.tables, ".vpxmedia-backup")))

    def test_bad_download_changes_nothing(self):
        self.setup_table()
        self.fake.plan_items[0]["sha1"] = "0" * 40
        self.run_cmd("send")
        self.run_cmd("auto-missing", "s1")
        code, out = self.run_cmd("download", "--yes")
        self.assertEqual(code, 1, out)
        self.assertEqual(self.medias(), ["(GameInfo) T.webp", "(Wheel) T.png"])
        report = self.fake.scans["s1"]["report"]["items"]
        self.assertEqual(report[0]["result"], "failed")
        self.assertIn("SHA-1", report[0]["error"])
        self.assertEqual(report[1], {"n": 2, "result": "ok"})

    def test_resume_after_cut_off(self):
        self.setup_table()
        self.run_cmd("send")
        self.run_cmd("auto-missing", "s1")
        real = sync.apply_item

        def cut(j, item, roots):
            if item["n"] == 2:
                raise KeyboardInterrupt
            return real(j, item, roots)

        with mock.patch.object(sync, "apply_item", cut):
            code, _ = self.run_cmd("download", "--yes")
        self.assertEqual(code, 130)
        self.assertNotIn("report", self.fake.scans["s1"])
        self.assertEqual(self.medias(), ["(Wheel) T.webp"])
        code, out = self.run_cmd("download", "--yes")
        self.assertEqual(code, 0, out)
        self.assertIn("cut off", out)
        self.assertEqual(self.medias(), ["(GameInfo) T.webp", "(Wheel) T.webp"])
        self.assertEqual([i["result"] for i in self.fake.scans["s1"]["report"]["items"]], ["ok", "ok"])

    def test_undo_leaves_changed_files(self):
        self.setup_table()
        self.run_cmd("send")
        self.run_cmd("auto-missing", "s1")
        self.run_cmd("download", "--yes")
        mine = os.path.join(self.tables, "T (X 1990)", "medias", "(Wheel) T.webp")
        with open(mine, "wb") as f:
            f.write(b"my own wheel")
        code, out = self.run_cmd("undo")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.medias(), ["(Wheel) T.webp"])
        with open(mine, "rb") as f:
            self.assertEqual(f.read(), b"my own wheel")
        self.assertTrue(os.path.isdir(os.path.join(self.tables, ".vpxmedia-backup", "s1")))

    def test_only_three_backups_kept(self):
        self.save_key()
        self.make_table("T", media=[])
        for i in range(1, 6):
            data = b"wheel %d" % i
            self.fake.plan_items = [
                {"n": 1, "root": "tables", "table": "T", "action": "replace", "type": "Wheel",
                 "url": self.base + self.fake.add_file("w%d.webp" % i, data), "size": len(data),
                 "sha1": sha1(data), "name": "(Wheel) T.webp", "replaces": []}]
            self.run_cmd("send")
            self.run_cmd("auto-missing", "s%d" % i)
            with mock.patch.object(sync.time, "time", lambda i=i: 1000 + i):
                code, out = self.run_cmd("download", "--yes")
            self.assertEqual(code, 0, out)
        kept = sorted(os.listdir(os.path.join(self.tables, ".vpxmedia-backup")))
        self.assertEqual(kept, ["s3", "s4", "s5"])

    def test_scan_from_elsewhere_refused(self):
        self.setup_table()
        self.run_cmd("send")
        self.run_cmd("auto-missing", "s1")
        os.remove(paths.STATE_FILE)
        code, out = self.run_cmd("download", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("wasn't made here", out)


class TestProfile(Base):
    def forget_profile(self):
        state = common.load_state()
        del state["profile"]
        common.save_state(state)

    def test_every_scan_names_the_profile(self):
        self.save_key()
        self.make_table("T (X 1990)")
        code, out = self.run_cmd("send")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.fake.scans["s1"]["scan"]["profile"], "basement")
        self.assertIn("profile basement", out)

    def test_first_send_asks_and_keeps_it(self):
        self.save_key()
        self.forget_profile()
        self.make_table("T (X 1990)")
        with mock.patch.object(profile.socket, "gethostname", lambda: "DESKTOP-4KQ2M1"):
            # Enter alone: a Windows stock hostname isn't offered, so it's refused.
            code, out = self.run_cmd("send", stdin_tty=True, inputs=["", "bad/name", "Game Room"])
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("Use 1 to 40"), 2)
        self.assertEqual(common.load_state()["profile"], "Game Room")
        self.assertEqual(self.fake.scans["s1"]["scan"]["profile"], "Game Room")
        code, out = self.run_cmd("send")       # never asked again
        self.assertEqual(code, 0, out)
        self.assertEqual(self.fake.scans["s2"]["scan"]["profile"], "Game Room")

    def test_hostname_suggested(self):
        self.save_key()
        self.forget_profile()
        self.make_table("T (X 1990)")
        with mock.patch.object(profile.socket, "gethostname", lambda: "garage.lan"):
            code, out = self.run_cmd("send", stdin_tty=True, inputs=[""])
        self.assertEqual(code, 0, out)
        self.assertEqual(common.load_state()["profile"], "garage")   # Enter took the suggestion

    def test_no_profile_without_keyboard(self):
        self.save_key()
        self.forget_profile()
        self.make_table("T (X 1990)")
        code, out = self.run_cmd("send")
        self.assertEqual(code, 1)
        self.assertIn("vpxmedia-sync profile", out)
        self.assertEqual(self.fake.scans, {})

    def test_pick_existing_profile_by_number(self):
        self.save_key()
        self.fake.profiles["basement"] = {"profile": "Basement", "client_id": "old-install"}
        self.forget_profile()
        self.make_table("T (X 1990)")
        code, out = self.run_cmd("send", stdin_tty=True, inputs=["1", "y"])
        self.assertEqual(code, 0, out)
        self.assertIn("1) Basement", out)
        self.assertEqual(common.load_state()["profile"], "Basement")
        self.assertIn("came from another install", out)

    def test_existing_profile_needs_a_yes(self):
        self.save_key()
        self.fake.profiles["basement"] = {"profile": "Basement", "client_id": "other"}
        self.forget_profile()
        code, out = self.run_cmd("profile", stdin_tty=True, inputs=["basement", "n", "Garage"])
        self.assertEqual(code, 0, out)
        self.assertEqual(common.load_state()["profile"], "Garage")

    def test_stored_spelling_kept(self):
        self.save_key()
        self.fake.profiles["basement"] = {"profile": "BaseMent", "client_id": common.load_state()["client_id"]}
        self.make_table("T (X 1990)")
        code, out = self.run_cmd("send")
        self.assertEqual(code, 0, out)
        self.assertEqual(common.load_state()["profile"], "BaseMent")
        self.assertNotIn("another install", out)

    def test_too_many_profiles(self):
        self.save_key()
        self.fake.max_profiles = 0
        self.make_table("T (X 1990)")
        code, out = self.run_cmd("send")
        self.assertEqual(code, 1)
        self.assertIn("up to 10", out)

    def test_profile_set_by_argument(self):
        code, out = self.run_cmd("profile", "Den")
        self.assertEqual(code, 0, out)
        self.assertEqual(common.load_state()["profile"], "Den")
        code, out = self.run_cmd("profile", "-bad")
        self.assertNotEqual(code, 0)
        self.assertEqual(common.load_state()["profile"], "Den")

    def test_other_cabinets_scans_left_alone(self):
        self.save_key()
        self.make_table("T (X 1990)")
        self.fake.scans["s9"] = {"status": "selected", "scan": {"tables": []}, "plan": None,
                                 "profile": "garage"}
        code, out = self.run_cmd("download", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("Send the table list first", out)
        self.assertNotIn("s9", out)

    def test_scan_under_an_old_profile_still_downloads(self):
        self.setup_table()
        self.run_cmd("send")
        self.fake.scans["s1"]["profile"] = "default"
        self.run_cmd("auto-missing", "s1")
        self.run_cmd("profile", "Den")
        code, out = self.run_cmd("download", "--yes")
        self.assertEqual(code, 0, out)

    setup_table = TestFlow.setup_table


class TestLogin(Base):
    def test_no_key_without_keyboard(self):
        code, out = self.run_cmd("list")
        self.assertEqual(code, 1)
        self.assertIn("vpxmedia-sync login", out)

    def test_login_when_no_key_then_saved(self):
        code, out = self.run_cmd("list", stdin_tty=True, inputs=["bob", "wrong", "bob", "secret"])
        self.assertEqual(code, 0, out)
        self.assertIn("Wrong username or password", out)
        self.assertEqual(common.read_key(), KEY)
        if not paths.WINDOWS:
            self.assertEqual(stat.S_IMODE(os.stat(paths.KEY_FILE).st_mode), 0o600)
        with open(paths.KEY_FILE) as f:
            self.assertNotIn("secret", f.read())
        code, out = self.run_cmd("list")
        self.assertEqual(code, 0, out)

    def test_replaced_key_logs_in_again(self):
        common.save_key("vpxm_old")
        code, out = self.run_cmd("list", stdin_tty=True, inputs=["bob", "secret"])
        self.assertEqual(code, 0, out)
        self.assertIn("didn't accept the saved key", out)
        self.assertEqual(common.read_key(), KEY)

    def test_logout(self):
        self.save_key()
        code, out = self.run_cmd("logout")
        self.assertEqual(code, 0, out)
        self.assertEqual(common.read_key(), "")


class TestPaths(unittest.TestCase):
    def test_dirs_per_platform(self):
        for platform, flags in (("win32", (True, False)), ("darwin", (False, True)), ("linux", (False, False))):
            with mock.patch.object(paths, "WINDOWS", flags[0]), mock.patch.object(paths, "MACOS", flags[1]):
                config, cache, state = paths.default_dirs()
                base = paths.vpx_pref_base()
            for d in (config, cache, state):
                self.assertIn("vpxmedia-sync", d, platform)
            self.assertTrue(base.endswith("VPinballX"), platform)


if __name__ == "__main__":
    unittest.main()
