"""VMs without /proc/self (procfd.so) and PATH in interactive shells."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sandbox

ROOT = Path(__file__).resolve().parent.parent


class UserPathTests(unittest.TestCase):
    def test_snippet_restores_user_bins_after_etc_profile_reset(self):
        out = subprocess.run(["sh", "-c", sandbox.USER_PATH_SNIPPET * 2 + 'echo "$PATH"'],
                             env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, check=True).stdout
        parts = out.strip().split(":")
        self.assertEqual(parts, list(sandbox.USER_BIN_DIRS) + ["/usr/bin", "/bin"])   # once each, in order

    def test_login_and_prompt_files_carry_it(self):
        self.assertIn(sandbox.USER_PATH_SNIPPET, sandbox.PROMPT_FILE_TEXT)
        self.assertIn(sandbox.USER_PATH_SNIPPET, sandbox.ENV_FILE_TEXT)


class ProcfdTests(unittest.TestCase):
    def test_binaries_are_shipped_elf_files(self):
        for cpu, machine in (("x86_64", 62), ("aarch64", 183)):
            data = (ROOT / "vmtools" / f"procfd-{cpu}.so").read_bytes()
            self.assertEqual(data[:4], b"\x7fELF")
            self.assertEqual(int.from_bytes(data[18:20], "little"), machine)

    def test_copy_and_launch_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "rootfs"
            (root / "usr/bin").mkdir(parents=True)
            (root / "usr/bin/env").touch()
            with mock.patch.object(sandbox, "rootfs_path", return_value=root), \
                    mock.patch.object(sandbox.platform, "machine", return_value="x86_64"):
                self.assertEqual(sandbox._with_procfd("s", "v", ["sh"], False), ["sh"])    # not copied yet
                sandbox._sync_procfd(root)
                self.assertEqual(sandbox._with_procfd("s", "v", ["sh"], False),
                                 ["/usr/bin/env", f"LD_PRELOAD={sandbox.PROCFD_GUEST}", "sh"])
                self.assertEqual(sandbox._with_procfd("s", "v", ["sh"], False, {"LD_PRELOAD": "/x.so"})[1],
                                 f"LD_PRELOAD={sandbox.PROCFD_GUEST}:/x.so")
                self.assertEqual(sandbox._with_procfd("s", "v", ["sh"], True), ["sh"])     # own /proc

    def test_copy_does_not_follow_a_link_out_of_the_vm(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, outside = Path(tmp) / "rootfs", Path(tmp) / "outside"
            (root / "usr/local/lib").mkdir(parents=True)
            outside.mkdir()
            os.symlink(outside, root / "usr/local/lib/rconsole")
            sandbox._sync_procfd(root)
            self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
