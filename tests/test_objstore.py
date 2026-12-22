"""Storage drivers (objstore.py) and their use by repo storage and backups."""
import datetime
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (sets up the test data folder)

import backup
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


if __name__ == "__main__":
    unittest.main()
