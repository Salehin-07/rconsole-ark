"""1.10.1: where apps live, installing into a VM, and what the file manager may open."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401

import app as rapp
import apps
import auth
import backup
import interp
import sandbox
import services
import state


def source(files=None, **extra):
    folder = Path(tempfile.mkdtemp())
    meta = {"name": "demo", "web": True, "commands": ["rademo"], **extra}
    if files is not None:
        meta["files"] = files
    (folder / "metadata.json").write_text(json.dumps(meta))
    (folder / "main.py").write_text("print('hi')\n")
    return str(folder)


class Base(unittest.TestCase):
    def setUp(self):
        apps.clear()
        helpers.wipe_vms()
        if auth.get_user("boss") is None:
            auth.create_user("boss", "password123", True)
        for target in ((services, "add", (True, "created")), (services, "remove", (True, ""))):
            p = mock.patch.object(target[0], target[1], return_value=target[2])
            setattr(self, target[1], p.start())
            self.addCleanup(p.stop)
        self.addCleanup(apps.clear)

    def install(self, **kw):
        ok, msg = apps.install(kw.pop("src", None) or source(kw.pop("files", None)), "boss", **kw)
        self.assertTrue(ok, msg)
        return msg

    def vm(self, python=True):
        base = sandbox.vm_dir("boss", "debian")
        (base / "rootfs" / "usr" / "bin").mkdir(parents=True)
        if python:
            (base / "rootfs" / "usr" / "bin" / "python3").write_text("")
        p = mock.patch.object(sandbox, "resolve", return_value=None)
        p.start()
        self.addCleanup(p.stop)
        return base


class Home(Base):
    def test_apps_appear_in_home_apps(self):
        msg = self.install()
        self.assertEqual(apps.shown_path("demo"), str(apps.HOST_HOME / "demo"))
        self.assertTrue((apps.HOST_HOME / "demo" / "code" / "main.py").is_file())
        self.assertIn(str(apps.HOST_HOME / "demo"), msg)

    def test_an_existing_folder_is_moved_in(self):
        other = Path(tempfile.mkdtemp()) / "apps"
        (other / "old" / "data").mkdir(parents=True)
        (other / "old" / "data" / "n.txt").write_text("keep")
        with mock.patch.object(apps, "HOST_HOME", other):
            self.assertTrue(apps.ensure_home())
            self.assertTrue(other.is_symlink())
        self.assertEqual((apps.ROOT / "old" / "data" / "n.txt").read_text(), "keep")


class InVm(Base):
    def test_installs_inside_the_vm(self):
        base = self.vm()
        self.install(system="vm:debian")
        home = base / "apps" / "demo"
        self.assertTrue((home / "code" / "main.py").is_file())
        self.assertTrue((base / "rootfs" / "home" / "apps").is_dir())
        self.assertFalse((apps.ROOT / "demo").exists())
        self.assertEqual(apps.command_line("demo"), "sh /home/apps/demo/run.sh")
        self.assertEqual(sandbox._binds("boss", "debian")["/home/apps"], base / "apps")

    def test_launcher_runs(self):
        base = self.vm()
        self.install(system="vm:debian")
        rec = apps.installed()["demo"]
        apps._write_launcher("demo", rec)
        script = (base / "apps" / "demo" / "run.sh").read_text()
        self.assertIn("exec python3 /home/apps/demo/code/main.py", script)
        self.assertTrue((base / "apps" / "demo" / "sdk" / "rconsole_apps" / "app.py").is_file())

    def test_a_folder_swapped_for_a_link_is_not_followed(self):
        base = self.vm()
        self.install(system="vm:debian")
        outside = Path(tempfile.mkdtemp())
        (outside / "data").mkdir()
        (outside / "data" / "secret").write_text("x")
        shutil.rmtree(base / "apps" / "demo")
        os.symlink(outside, base / "apps" / "demo")
        apps.sync_vm("boss", "debian")
        self.assertEqual(sorted(os.listdir(outside)), ["data"])
        self.assertFalse(any(a.endswith("secret") for a, _ in backup.iter_files()))

    def test_needs_python(self):
        self.vm(python=False)
        ok, msg = apps.install(source(), "boss", system="vm:debian")
        self.assertFalse(ok)
        self.assertIn("vm setup python", msg)

    def test_backup_takes_code_and_data(self):
        base = self.vm()
        self.install(system="vm:debian")
        (base / "apps" / "demo" / "data" / "n.txt").write_text("x")
        names = [a for a, _ in backup.iter_files()]
        self.assertIn("vm/boss/debian/apps/demo/data/n.txt", names)
        self.assertTrue(all(backup._allowed(n) for n in names if "/apps/" in n))

    def test_deleting_the_vm_forgets_its_apps(self):
        self.vm()
        self.install(system="vm:debian")
        sandbox.reset("boss", "debian", keep_home=False)
        self.assertEqual(apps.installed(), {})

    def test_command_runs_where_the_app_is(self):
        self.vm()
        self.install(system="vm:debian")
        with mock.patch.object(interp, "_passthrough", return_value="ran") as run:
            interp.process({"cwd": "/home", "gen": None}, "boss", True, "boss", "rademo a")
        self.assertEqual(run.call_args[0][1], "@vm:debian sh /home/apps/demo/run.sh --command rademo a")

    def test_command_follows_the_current_system(self):
        with mock.patch.object(sandbox, "current_target", return_value="vm:debian"), \
                mock.patch.object(apps, "install", return_value=(True, "ok")) as run:
            import cmd_app
            ctx = {"username": "boss", "sid": "boss", "is_admin": True}
            cmd_app.cmd_app(ctx, ["install", "x"])
            self.assertEqual(run.call_args.kwargs["system"], "vm:debian")
            cmd_app.cmd_app(ctx, ["install", "x", "--host"])
            self.assertEqual(run.call_args.kwargs["system"], "host")


class FileManager(Base):
    def setUp(self):
        super().setUp()
        self.client = rapp.app.test_client()
        self.client.post("/login", data={"username": "boss", "password": "password123"})
        with self.client.session_transaction() as s:
            s["username"] = "boss"
        state.set_mode("boss", "host")

    def names(self, path):
        r = self.client.get("/api/dir", query_string={"path": str(path)})
        return [e["name"] for e in r.get_json().get("entries", [])]

    def prepare(self, files):
        self.install(files=files)
        root = apps.host_dir("demo")
        for rel in ("data/shared/a.txt", "data/secret.txt"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("s")
        return root

    def get(self, path):
        return self.client.get("/api/file", query_string={"path": str(path)}).get_json()

    def test_hidden_by_default(self):
        root = self.prepare(None)
        self.assertEqual(self.names(apps.HOST_HOME), [])
        self.assertIn("error", self.get(root / "data" / "secret.txt"))
        self.assertIn("error", self.get(apps.ROOT / "demo" / "data" / "secret.txt"))

    def test_only_listed_paths(self):
        root = self.prepare(["data/shared"])
        self.assertEqual(self.names(apps.HOST_HOME), ["demo"])
        self.assertEqual(self.names(root), ["data"])
        self.assertEqual(self.names(root / "data"), ["shared"])
        self.assertEqual(self.get(root / "data" / "shared" / "a.txt")["content"], "s")
        self.assertIn("error", self.get(root / "data" / "secret.txt"))
        self.assertIn("error", self.get(root / "code" / "main.py"))

    def test_folders_holding_private_files_cannot_be_taken_whole(self):
        root = self.prepare(["data/shared"])
        for folder in (root / "data", apps.ROOT.parent):
            r = self.client.get("/api/download", query_string={"path": str(folder)})
            self.assertNotEqual(r.status_code, 200, folder)
            r = self.client.post("/api/fs", json={"action": "delete_many", "paths": [str(folder)]},
                                 headers={"Origin": "http://localhost"})
            self.assertNotEqual(r.status_code, 200, folder)
        self.assertTrue((root / "data" / "secret.txt").is_file())
        shutil.rmtree(root / "data" / "shared")

    def test_a_link_cannot_reach_private_files(self):
        root = self.prepare(["data/shared"])
        os.symlink("../secret.txt", root / "data" / "shared" / "link")
        self.assertIn("error", self.get(root / "data" / "shared" / "link"))


if __name__ == "__main__":
    unittest.main()
