"""Repo storage for ra-app data: backup, wipe the disk, restore, fetch."""
import hashlib
import os
import shutil
import unittest

import helpers  # noqa: F401

import app as server
import apps
import backup
import config
import gitstore
from test_storage import StoreBase


class AppDataTests(StoreBase):
    def setUp(self):
        shutil.rmtree(apps.ROOT, ignore_errors=True)
        shutil.rmtree(config.VM_DIR, ignore_errors=True)
        super().setUp()
        self.rom = os.urandom(45 * 1024 * 1024)
        self.db = os.urandom(3 * 1024 * 1024)
        self.register()

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(apps.ROOT, ignore_errors=True)
        shutil.rmtree(config.VM_DIR, ignore_errors=True)

    def register(self):
        apps.ROOT.mkdir(parents=True, exist_ok=True)
        apps._write(apps.REGISTRY, {
            "retroemu": {"system": "host", "lazy_data": True, "port": 4001},
            "notes": {"system": "host", "port": 4002}})

    def put(self, rel, data):
        path = apps.ROOT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def wipe_all(self):
        shutil.rmtree(apps.ROOT)
        shutil.rmtree(config.VM_DIR, ignore_errors=True)
        self.register()                      # the snapshot brings the list back before repo storage runs
        self.wipe_disk()

    def sha(self, path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_wipe_restore_and_fetch(self):
        rom = self.put("retroemu/data/games/psx/big.bin", self.rom)
        db = self.put("notes/data/notes.db", self.db)
        vm = config.VM_DIR / "u1" / "v1" / "apps" / "notes" / "data" / "vm.db"
        vm.parent.mkdir(parents=True)
        vm.write_bytes(self.db)
        ok, msg = self.sync()
        self.assertTrue(ok, msg)

        self.wipe_all()
        self.assertEqual(db.read_bytes(), self.db)          # not opted in: real files, never placeholders
        self.assertEqual(vm.read_bytes(), self.db)
        self.assertIsNotNone(gitstore.stub_size(rom))       # opted in: fetched on first use
        key = "apps/retroemu/data/games/psx/big.bin"
        self.assertFalse(server._hydrate_for_app("app-data:games/psx/big.bin", "notes", 4002))
        self.assertFalse(server._hydrate_for_app("app-data:games/psx/big.bin", "retroemu", 9999))
        self.assertFalse(server._hydrate_for_app("app-data:../../notes/data/notes.db", "retroemu", 4001))
        self.assertTrue(server._hydrate_for_app("app-data:games/psx/big.bin", "retroemu", 4001))
        self.assertEqual(self.sha(rom), hashlib.sha256(self.rom).hexdigest())
        self.assertFalse(gitstore.evict("apps/notes/data/notes.db"))
        self.assertTrue(gitstore.evict(key))

    def test_snapshot_skips_only_what_the_repo_holds(self):
        self.put("notes/data/notes.db", self.db)
        arc = "apps/notes/data/notes.db"
        names = lambda: {a for a, _p in backup.iter_files()}
        self.assertIn(arc, names())                         # not uploaded yet
        self.sync()
        self.assertNotIn(arc, names())
        self.put("notes/data/notes.db", b"changed")
        self.assertIn(arc, names())

    def test_removed_data_stays_removed(self):
        self.put("notes/data/notes.db", self.db)
        self.sync()
        shutil.rmtree(apps.ROOT / "notes")
        gitstore.forget("apps/notes/data")
        self.sync()
        self.wipe_all()
        self.assertFalse((apps.ROOT / "notes").exists())

    def test_kept_data_stays_in_the_repo(self):
        self.put("notes/data/notes.db", self.db)
        self.sync()
        self.wipe_all()
        self.assertTrue((apps.ROOT / "notes/data/notes.db").is_file())

    def test_linked_data_folder_is_not_followed(self):
        (apps.ROOT / "notes").mkdir(parents=True)
        os.symlink("/etc", apps.ROOT / "notes" / "data")
        self.assertNotIn("apps/notes/data", [p for p, _ in gitstore.roots()])
        with self.assertRaises(gitstore.StoreError):
            gitstore._safe_target("apps/notes/data/x", create_dirs=True)


if __name__ == "__main__":
    unittest.main()
