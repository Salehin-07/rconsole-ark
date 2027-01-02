"""The experimental desktop: setup profile, command, routes and the socket guard (no X server needed)."""
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (isolated data directory)

import devsetup
import gui


class ProfileTests(unittest.TestCase):
    def test_alpine_only(self):
        self.assertIn("tigervnc", devsetup.script("gui", "alpine"))
        self.assertIsNone(devsetup.check_target("gui", "alpine"))
        self.assertIsNotNone(devsetup.check_target("gui", "debian"))
        with self.assertRaises(ValueError):
            devsetup.script("gui", "debian")
        self.assertNotIn("gui", devsetup.expand("all"))

    def test_session_opens_no_network_port(self):
        for flag in ("-rfbport -1", "-nolisten tcp", "-nolisten local", "-rfbunixpath"):
            self.assertIn(flag, gui.SESSION)


@unittest.skipUnless(hasattr(os, "O_PATH"), "Linux only")
class SocketGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.other = self.tmp / "other"
        self.other.mkdir()
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(self.other / gui.SOCK_NAME))
        self.server.listen()
        self.addCleanup(self.server.close)
        self.root = self.tmp / "rootfs"
        (self.root / "tmp").mkdir(parents=True)
        patch = mock.patch.object(gui.sandbox, "rootfs_path", return_value=self.root)
        patch.start()
        self.addCleanup(patch.stop)

    def test_own_socket_connects(self):
        (self.root / "tmp").rmdir()
        (self.root / "tmp" / ".rconsole-gui").mkdir(parents=True)
        os.rename(self.other / gui.SOCK_NAME, self.root / "tmp" / ".rconsole-gui" / gui.SOCK_NAME)
        gui.connect("u", "alpine").close()

    def test_links_out_of_the_vm_are_refused(self):
        link = self.root / "tmp" / ".rconsole-gui"
        link.symlink_to(self.other)                       # a linked folder
        with self.assertRaises(OSError):
            gui.connect("u", "alpine")
        link.unlink()
        link.mkdir()
        (link / gui.SOCK_NAME).symlink_to(self.other / gui.SOCK_NAME)      # a linked socket
        with self.assertRaises(OSError):
            gui.connect("u", "alpine")


class WebTests(unittest.TestCase):
    def setUp(self):
        import app
        self.client = app.app.test_client()

    def test_login_required(self):
        self.assertEqual(self.client.get("/gui").status_code, 302)
        self.assertEqual(self.client.get("/api/gui").status_code, 401)
        self.assertEqual(self.client.post("/api/gui", json={"action": "on"}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
