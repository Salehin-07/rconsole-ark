"""VM /root and system files in repo storage (vmlayer + gitstore), and `rconsole setup-env`."""
import os
import shutil
import tarfile
import unittest

import helpers  # noqa: F401

import config
import envfile
import gitstore
import sandbox
import vmlayer
from test_storage import StoreBase


def put(root, rel, data=b"x", mtime=1_000_000):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    os.utime(p, (mtime, mtime))
    return p


def image(rootfs):
    """A tiny 'distro image'."""
    for d in ("etc", "usr/bin", "usr/lib", "var/log", "var/cache", "root", "home", "tmp"):
        (rootfs / d).mkdir(parents=True, exist_ok=True)
    put(rootfs, "etc/os-release", b"ID=test\n")
    put(rootfs, "etc/motd", b"hello\n")
    put(rootfs, "usr/bin/tool", b"old tool")
    put(rootfs, "usr/lib/doc.txt", b"remove me")
    os.symlink("tool", rootfs / "usr/bin/alias")


class SystemLayerTests(StoreBase):
    def setUp(self):
        self._system = config.STORAGE_SYSTEM
        config.STORAGE_SYSTEM = True
        shutil.rmtree(config.VM_DIR, ignore_errors=True)
        super().setUp()
        self.base = config.VM_DIR / "ark" / "debian"
        self.root = self.base / "rootfs"
        self.home = self.base / "home"
        self.install()

    def tearDown(self):
        config.STORAGE_SYSTEM = self._system
        super().tearDown()
        shutil.rmtree(config.VM_DIR, ignore_errors=True)

    def install(self):
        """What sandbox._install_one does: image, baseline, restore, ready."""
        self.base.mkdir(parents=True, exist_ok=True)
        image(self.root)
        put(self.home, ".bashrc", b"# from the image\n")
        vmlayer.record(self.base, self.root)
        gitstore.materialize_vm("ark", "debian", log=lambda m: None)
        (self.base / ".ready").write_text("1")

    def wipe_and_reinstall(self):
        shutil.rmtree(config.VM_DIR)
        self.wipe_disk()
        self.install()

    def change(self):
        put(self.root, "usr/bin/tool", b"new tool!", 2_000_000)
        put(self.root, "usr/lib/python/site-packages/pkg/mod.py", b"installed by pip")
        put(self.root, "etc/nginx/nginx.conf", b"server {}")
        put(self.root, "usr/lib/big.so", os.urandom(2 * 1024 * 1024))      # over STUB_MB
        put(self.root, "var/log/app.log", b"noise")
        (self.root / "var/log/nginx").mkdir()
        (self.root / "usr/lib/doc.txt").unlink()
        os.unlink(self.root / "usr/bin/alias")
        os.symlink("other", self.root / "usr/bin/alias")
        put(self.home, ".bashrc", b"# mine\n", 2_000_000)
        put(self.home, "bot/main.py", b"print(1)")
        put(self.home, "bot/.venv/lib/dep.py", b"dep")

    def test_only_differences_are_stored(self):
        ok, msg = self.sync()
        self.assertTrue(ok, msg)
        keys = set(gitstore.STATE["man"])
        self.assertNotIn("vm/ark/debian/sys/etc/os-release", keys)
        self.assertNotIn("vm/ark/debian/sys/usr/bin/tool", keys)
        self.assertIn("vm/ark/debian/root/.bashrc", keys)

    def test_wipe_and_restore_brings_back_root_and_system(self):
        self.change()
        big = (self.root / "usr/lib/big.so").read_bytes()
        ok, msg = self.sync()
        self.assertTrue(ok, msg)
        self.wipe_and_reinstall()
        self.assertEqual((self.root / "usr/bin/tool").read_bytes(), b"new tool!")
        self.assertEqual((self.root / "usr/lib/python/site-packages/pkg/mod.py").read_bytes(), b"installed by pip")
        self.assertEqual((self.root / "etc/nginx/nginx.conf").read_bytes(), b"server {}")
        self.assertEqual((self.root / "usr/lib/big.so").read_bytes(), big)          # not a placeholder
        self.assertFalse((self.root / "usr/lib/doc.txt").exists())
        self.assertEqual(os.readlink(self.root / "usr/bin/alias"), "other")
        self.assertTrue((self.root / "var/log/nginx").is_dir())
        self.assertFalse((self.root / "var/log/app.log").exists())
        self.assertEqual((self.home / ".bashrc").read_bytes(), b"# mine\n")
        self.assertEqual((self.home / "bot/.venv/lib/dep.py").read_bytes(), b"dep")
        self.assertTrue(gitstore.has_system("ark", "debian"))
        # and a second sync changes nothing in the repo
        self.sync()
        self.assertEqual((self.root / "usr/bin/tool").read_bytes(), b"new tool!")
        self.assertIn("vm/ark/debian/sys/usr/lib/doc.txt", gitstore.STATE["man"])

    def test_reverting_a_file_to_the_image_removes_it_from_the_repo(self):
        self.change()
        self.sync()
        put(self.root, "usr/bin/tool", b"old tool")
        gitstore._last_up.clear()
        self.settle()
        gitstore.sync_once("command", force=True)
        self.assertNotIn("vm/ark/debian/sys/usr/bin/tool", gitstore.STATE["man"])

    def test_option_off_keeps_them_on_the_host(self):
        config.STORAGE_SYSTEM = False
        self.change()
        self.sync()
        self.assertFalse([k for k in gitstore.STATE["man"] if "/sys" in k or "/root/" in k])
        self.assertFalse(gitstore.has_system("ark", "debian"))

    def test_unreachable_repo_is_retried_and_never_overwritten(self):
        self.change()
        self.sync()
        shutil.rmtree(config.VM_DIR)
        self.wipe_disk()
        url, config.BACKUP_URL = config.BACKUP_URL, "file:///nonexistent/repo.git"
        self.install()
        self.assertTrue((self.base / gitstore.PENDING).exists())
        self.assertNotIn(("vm/ark/debian/sys", self.root), gitstore.roots())
        config.BACKUP_URL = url
        gitstore.retry_restores()
        self.assertFalse((self.base / gitstore.PENDING).exists())
        self.assertEqual((self.home / ".bashrc").read_bytes(), b"# mine\n")

    def test_baseline_from_an_image_tarball_matches_the_extracted_system(self):
        tar = self.base / "img.tar.gz"
        with tarfile.open(tar, "w:gz") as tf:
            tf.add(self.root, arcname=".")
        fresh = self.base / "fresh"
        sandbox._extract(tar, fresh)
        vmlayer.record(self.base, fresh)
        recorded = vmlayer.load(self.base)
        vmlayer.from_tarball(self.base, tar, sandbox._extract_filter)
        self.assertEqual(vmlayer.load(self.base), recorded)


class SetupEnvTests(StoreBase):
    def test_file_is_complete_private_and_never_stored(self):
        text = envfile.render()
        for name in ("RCONSOLE_SECRET=", "RCONSOLE_PEPPER=", "RCONSOLE_BACKUP_URL=",
                     "RCONSOLE_BACKUP_PASSPHRASE=test-passphrase", "RCONSOLE_STORAGE=github",
                     "RCONSOLE_STORAGE_SYSTEM="):
            self.assertIn(name, text)
        path = envfile.write()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.sync()
        self.assertNotIn("host/rconsole.env", gitstore.STATE["man"])
        import backup
        self.assertNotIn("workspace/rconsole.env", [a for a, _ in backup.iter_files()])


if __name__ == "__main__":
    unittest.main()
