"""Storage drivers (objstore.py) and their use by repo storage and backups."""
import datetime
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
    def test_device_flow_waits_then_saves(self):
        answers = [({"device_code": "d", "user_code": "AB-CD", "verification_url": "https://g/device"}, True),
                   ({"error": "authorization_pending"}, False), ({"refresh_token": "r"}, True)]
        with mock.patch.multiple(config, GOOGLE_CLIENT_ID="i", GOOGLE_CLIENT_SECRET="s"), \
                mock.patch.object(cloudconnect, "_post", side_effect=answers), \
                mock.patch.object(cloudconnect, "_save", return_value="ok") as save:
            self.assertEqual(cloudconnect.start("gdrive", "ann")["code"], "AB-CD")
            with self.assertRaises(cloudconnect.ConnectError):
                cloudconnect.finish("gdrive", "bob")                # another admin's sign-in
            self.assertIsNone(cloudconnect.finish("gdrive", "ann"))
            self.assertEqual(cloudconnect.finish("gdrive", "ann"), "ok")
        self.assertEqual(save.call_args[0][0]["refresh_token"], "r")

    def test_dropbox_uses_pkce_and_no_secret(self):
        with mock.patch.object(config, "DROPBOX_APP_KEY", "k"):
            url = cloudconnect.start("dropbox", "ann")["url"]
        self.assertIn("code_challenge_method=S256", url)
        self.assertNotIn("redirect_uri", url)

    def test_boxes_are_asked_for_only_without_an_app(self):
        with mock.patch.multiple(config, GOOGLE_CLIENT_ID="i", GOOGLE_CLIENT_SECRET="s", DROPBOX_APP_KEY=""):
            need = {s["id"]: s["need"] for s in cloudconnect.catalogue()}
        self.assertEqual((need["gdrive"], need["dropbox"]), ([], ["client_id"]))

    def test_account_value_roundtrips(self):
        acc = {"service": "dropbox", "client_id": "k", "client_secret": "", "refresh_token": "r"}
        self.assertEqual(objstore.parse_account(objstore.pack_account(acc)), acc)
        with self.assertRaises(objstore.ObjError):
            objstore.parse_account("junk")


if __name__ == "__main__":
    unittest.main()
