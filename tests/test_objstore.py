"""Storage drivers (objstore.py) and their use by repo storage and backups."""
import base64
import datetime
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (sets up the test data folder)

import backup
import cloudconnect
import config
import objstore


class FolderAndSigning(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_folder_driver_roundtrip_and_selftest(self):
        with mock.patch.object(config, "STORE_DIR", self.tmp):
            ok, msg = objstore.selftest("folder")
            self.assertTrue(ok, msg)
            d = objstore.driver("folder")
            d.put_bytes("a/b/c", b"x")
            self.assertEqual(d.list("a"), ["b/c"])
            self.assertIsNone(d.get("a/nothing"))
            self.assertEqual(d.get("../../a/b/c"), b"x")          # ".." never leaves the folder

    def test_s3_signature_is_stable_and_hides_the_secret(self):
        with mock.patch.multiple(config, S3_BUCKET="bk", S3_ACCESS_KEY="AKID", S3_SECRET_KEY="TOPSECRET",
                                 S3_ENDPOINT="", S3_REGION="eu-west-1"):
            d = objstore.S3Driver()
            now = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
            h = d._headers("GET", d._url("a b.txt"), "0" * 64, now)
        self.assertIn("Credential=AKID/20260101/eu-west-1/s3/aws4_request", h["Authorization"])
        self.assertNotIn("TOPSECRET", str(h))
        self.assertEqual(d._url("a b.txt"), "https://bk.s3.eu-west-1.amazonaws.com/a%20b.txt")

    def test_missing_settings_are_reported(self):
        with mock.patch.multiple(config, S3_BUCKET="", S3_ACCESS_KEY="", S3_SECRET_KEY=""):
            self.assertEqual(len(objstore.problems("s3")), 3)

    def test_backup_can_go_to_a_provider(self):
        blob = Path(self.tmp) / "blob"
        blob.write_bytes(b"snapshot")
        with mock.patch.multiple(config, BACKUP_TO="folder", BACKUP_DIR="", STORE_DIR=str(Path(self.tmp) / "s")):
            backup.backend().push(blob)
            out = Path(self.tmp) / "out"
            out.mkdir()
            self.assertEqual(backup.restore_backends()[-1].pull(out).read_bytes(), b"snapshot")


class CloudSignIn(unittest.TestCase):
    def test_redirect_flow_is_single_use_and_tied_to_the_admin(self):
        url = cloudconnect.start_redirect("drive", "id", "sec", "https://x.example", "ann")
        self.assertIn("redirect_uri=https%3A%2F%2Fx.example%2Fconnect%2Fcallback", url)
        state = url.split("state=")[1].split("&")[0]
        with self.assertRaises(cloudconnect.ConnectError):
            cloudconnect.finish_redirect(state, "code", "bob")
        got = {"access_token": "a", "refresh_token": "r", "expires_in": 3600}
        with mock.patch.object(cloudconnect, "_http_json", return_value=got), \
                mock.patch.object(cloudconnect, "_save", return_value="ok") as save:
            self.assertEqual(cloudconnect.finish_redirect(state, "code", "ann"), "ok")
        self.assertIn("refresh_token", save.call_args[0][1]["token"])
        with self.assertRaises(cloudconnect.ConnectError):
            cloudconnect.finish_redirect(state, "code", "ann")

    def test_token_is_read_from_both_output_forms(self):
        token = '{"access_token":"a"}'
        self.assertEqual(cloudconnect.parse_token(f"--->\n{token}\n<---End paste")["access_token"], "a")
        blob = base64.urlsafe_b64encode(json.dumps({"token": token}).encode()).decode().rstrip("=")
        self.assertEqual(cloudconnect.parse_token(f"--->\n{blob}\n<---")["access_token"], "a")
        self.assertIsNone(cloudconnect.parse_token("failed"))

    def test_pasted_address_must_be_the_local_sign_in(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        with mock.patch.dict(cloudconnect._paste, {"proc": proc, "actor": "ann"}):
            with self.assertRaises(cloudconnect.ConnectError):
                cloudconnect.finish_paste("https://evil.example/?code=1&state=2", "ann")


if __name__ == "__main__":
    unittest.main()
