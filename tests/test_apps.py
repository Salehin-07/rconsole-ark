"""ra-apps: install, run, commands, safety and backup."""
import io
import json
import shutil
import tempfile
import time
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401

import app as rapp
import apps
import auth
import backup
import exposure
import interp
import services
import state

EXAMPLE = {"name": "demo", "title": "Demo", "version": "1.0.0", "web": True, "commands": ["rademo"]}
MAIN = '''import os
from rconsole_apps import App
app = App("demo")
app.get("/")(lambda req: "hi " + req.prefix + " secret=" + str("RCONSOLE_PEPPER" in os.environ))
app.command("rademo")(lambda args: print("ran", *args))
app.run()
'''


def archive(meta=EXAMPLE, extra=()):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ra-app-demo-main/metadata.json", json.dumps(meta))
        z.writestr("ra-app-demo-main/main.py", MAIN)
        for name in extra:
            z.writestr(name, "x")
        z.comment = b"a" * 40
    return buf.getvalue()


class Apps(unittest.TestCase):
    def setUp(self):
        apps.clear()
        services.clear()
        exposure.clear()
        auth.seed_defaults()
        self.src = Path(tempfile.mkdtemp()) / "demo"
        self.src.mkdir()
        (self.src / "metadata.json").write_text(json.dumps(EXAMPLE))
        (self.src / "main.py").write_text(MAIN)

    def tearDown(self):
        services.stop_all_processes()
        services.clear()
        exposure.clear()
        apps.clear()
        shutil.rmtree(self.src.parent, ignore_errors=True)

    def test_install_run_update_remove(self):
        ok, msg = apps.install(str(self.src), "ark")
        self.assertTrue(ok, msg)
        rec = apps.installed()["demo"]
        self.assertEqual(exposure.get("demo")["port"], rec["port"])
        self.assertFalse(exposure.get("demo")["public"])

        services.tick()
        page = None
        for _ in range(100):
            try:
                page = urllib.request.urlopen(f"http://127.0.0.1:{rec['port']}/", timeout=1).read().decode()
                break
            except OSError:
                time.sleep(0.1)
        self.assertEqual(page, "hi /demo secret=False", services.logs("app-demo"))

        state.new_session("ark")
        tab = state.ensure_tab(state.get_session("ark"), "ark", "main")
        out = interp.process(tab, "ark", True, "ark", "rademo one two")
        self.assertIn("ran one two", out["output"])

        (apps.app_dir("demo") / "data" / "keep").write_text("1")
        ok, msg = apps.update("demo", "ark")
        self.assertTrue(ok, msg)
        self.assertEqual(apps.installed()["demo"]["port"], rec["port"])
        names = [n for n, _ in backup.iter_files()]
        for n in ("apps/apps.json", "apps/demo/data/keep", "apps/demo/code/main.py"):
            self.assertIn(n, names)
            self.assertTrue(backup._allowed(n))

        ok, msg = apps.uninstall("demo", keep_data=True)
        self.assertTrue(ok, msg)
        self.assertIsNone(exposure.get("demo"))
        self.assertIsNone(services.get("app-demo"))
        self.assertTrue((apps.app_dir("demo") / "data" / "keep").is_file())

    def test_uninstall_deletes_or_keeps_data(self):
        self.assertTrue(apps.install(str(self.src), "ark")[0])
        data = apps.app_dir("demo") / "data"
        (data / "keep").write_text("1")
        self.assertTrue(apps.uninstall("demo", keep_data=True)[0])
        self.assertIn("demo", apps.kept_data())
        self.assertIn("apps/kept.json", [n for n, _ in backup.iter_files()])
        self.assertTrue(backup._allowed("apps/kept.json"))
        self.assertTrue(apps.install(str(self.src), "ark")[0])
        self.assertTrue((data / "keep").is_file())
        self.assertNotIn("demo", apps.kept_data())
        self.assertTrue(apps.uninstall("demo")[0])
        self.assertFalse(apps.app_dir("demo").exists())

    def test_kept_data_is_guarded_and_can_be_deleted(self):
        self.assertTrue(apps.install(str(self.src), "ark")[0])
        (apps.app_dir("demo") / "data" / "keep").write_text("1")
        apps.uninstall("demo", keep_data=True)
        other = self.src.parent / "other"
        shutil.copytree(self.src, other)
        ok, msg = apps.install(str(other), "ark", yes=True)
        self.assertFalse(ok)
        self.assertIn("data kept from", msg)
        self.assertTrue(apps.uninstall("demo")[0])
        self.assertFalse(apps.app_dir("demo").exists())
        self.assertEqual(apps.kept_data(), {})
        self.assertFalse(apps.uninstall("..")[0])
        self.assertFalse(apps.uninstall("demo")[0])

    def test_update_leaves_a_stopped_app_stopped(self):
        self.assertTrue(apps.install(str(self.src), "ark")[0])
        apps.set_enabled("demo", "ark", False)
        self.assertTrue(apps.update("demo", "ark")[0])
        self.assertFalse(apps.installed()["demo"]["enabled"])
        self.assertIsNone(services.get("app-demo"))

    def test_store_uses_the_github_backup_token(self):
        seen = []

        def get(url, timeout, headers):
            seen.append(headers.get("Authorization"))
            return mock.Mock(status_code=401 if "Authorization" in headers else 200, json=lambda: [])
        session = mock.Mock(get=get)
        with mock.patch.object(apps, "_session", return_value=session), \
                mock.patch.object(apps.config, "BACKUP_TOKEN", "t0k"):
            with mock.patch.object(apps.config, "BACKUP_URL", "https://github.com/me/data.git"):
                self.assertEqual(apps._get_json("https://api.github.com/x"), [])
            self.assertEqual(seen, ["Bearer t0k", None])          # refused: asked again without it
            seen.clear()
            with mock.patch.object(apps.config, "BACKUP_URL", "https://gitlab.com/me/data.git"):
                apps._get_json("https://api.github.com/x")
            self.assertEqual(seen, [None])                        # another host's token stays home

    def test_untrusted_owner_needs_yes(self):
        with mock.patch.object(apps, "_download", return_value=archive()):
            ok, msg = apps.install("stranger/demo", "ark")
            self.assertFalse(ok)
            self.assertTrue(msg.startswith("CONFIRM:"), msg)
            self.assertEqual(apps.installed(), {})
            ok, msg = apps.install("stranger/demo", "ark", yes=True)
            self.assertTrue(ok, msg)
            self.assertEqual(apps.installed()["demo"]["commit"], "a" * 40)

    def test_bad_sources_and_archives(self):
        for bad in ("a/b/c", "x;rm", ""):
            self.assertFalse(apps.install(bad, "ark")[0])
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(apps.AppError):
                apps.unpack(archive(extra=["top/../../evil"]), d)
        (self.src / "metadata.json").write_text(json.dumps({**EXAMPLE, "commands": ["ls"]}))
        ok, msg = apps.install(str(self.src), "ark")
        self.assertFalse(ok)
        self.assertIn("already taken", msg)

    def test_store_lists_valid_apps_and_reads_only_changes(self):
        read = []

        def repo(owner, name, stars=0, pushed="t1"):
            return {"full_name": f"{owner}/{name}", "name": name, "owner": {"login": owner},
                    "stargazers_count": stars, "pushed_at": pushed}

        repos = [repo("stranger", "ra-app-demo", 9), repo("stranger", "ra-app-broken")]

        def fake(url):
            if "/users/" in url:
                return [repo("Salehin-07", "ra-app-demo"), repo("Salehin-07", "other")]
            if "search" in url:
                return {"items": repos}
            read.append(url.split("/")[4])
            return None if "broken" in url else {**EXAMPLE, "logo_url": "logo.png", "docs_link": "https://d.example"}

        apps.STORE_CACHE.unlink(missing_ok=True)
        apps._store_failed[:] = [0.0, ""]
        with mock.patch.object(apps, "_get_json", side_effect=fake):
            listing, note = apps.store(refresh=True)
            self.assertEqual([(a["owner"], a["trusted"]) for a in listing],
                             [("Salehin-07", True), ("stranger", False)])
            self.assertEqual(listing[0]["logo"], "https://raw.githubusercontent.com/Salehin-07/ra-app-demo/HEAD/logo.png")
            self.assertEqual((note, listing[0]["docs_link"], len(read)), ("", "https://d.example", 3))
            apps.store(refresh=True)
            self.assertEqual(len(read), 3)                    # nothing was pushed: nothing read again
            repos[0] = repo("stranger", "ra-app-demo", 9, "t2")
            apps.store(refresh=True)
            self.assertEqual(len(read), 4)
        first = apps.overview(True)
        self.assertEqual(len(first["store"]), 2)
        self.assertIsNone(apps.overview(True, have=first["stamp"])["store"])
        with mock.patch.object(apps, "_get_json", side_effect=apps.AppError("limited")):
            self.assertEqual(apps.store(refresh=True)[1], "limited")
            self.assertEqual(len(apps.store()[0]), 2)         # the old list is kept
        apps._store_failed[:] = [0.0, ""]

    def test_an_old_list_is_answered_without_waiting(self):
        apps._write(apps.STORE_CACHE, {"at": 0, "apps": [], "seen": {}})
        with mock.patch.object(apps, "_refresh_in_background") as background, \
                mock.patch.object(apps, "_refresh", side_effect=AssertionError("must not wait")):
            self.assertEqual(apps.store(), ([], ""))
        background.assert_called_once()

    def test_command_and_api_permissions(self):
        auth.create_user("alice", "longenough1")
        state.new_session("alice")
        tab = state.ensure_tab(state.get_session("alice"), "alice", "main")
        out = interp.process(tab, "alice", False, "alice", f"app install {self.src}")
        self.assertIn("only admins", out["output"])
        client = rapp.app.test_client()
        self.assertEqual(client.get("/api/apps").status_code, 401)
        with client.session_transaction() as s:
            s["username"], s["last_activity"] = "alice", time.time()
        with mock.patch.object(apps, "store", side_effect=AssertionError("admins only")):
            body = client.get("/api/apps").get_json()
        self.assertEqual((body["installed"], body["store"]), ([], []))


if __name__ == "__main__":
    unittest.main()
