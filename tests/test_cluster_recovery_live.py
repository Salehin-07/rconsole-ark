"""Cluster memory, for real: a head redeployed on a blank disk, a key typed into `cluster join`, backup sharing."""
import os
import re
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from clusterlab import KEY, Lab, wait_for  # noqa: E402


def up(n, count):
    try:
        return sum(x["state"] == "up" for x in n.status().get("nodes", [])) >= count
    except Exception:       # noqa: BLE001 - polling
        return False


class Recovery(unittest.TestCase):
    def setUp(self):
        self.lab = Lab()
        self.addCleanup(self.lab.close)

    def test_01_key_typed_into_join_beats_a_stale_environment_key(self):
        a = self.lab.node("alpha").start()
        self.assertTrue(a.login())
        stale = "stale-key-from-an-old-deploy-0123456789"
        b = self.lab.node("bravo", key=stale).start()
        self.assertTrue(b.login())
        out = b.run(f"cluster join {a.url} {KEY}")
        self.assertIn("joined", out, out)
        wait_for(lambda: up(a, 2), 30, what="2 nodes")
        b.stop()
        b.start()                                       # restart: the typed key stays in force
        self.assertTrue(b.login())
        wait_for(lambda: up(a, 2), 40, what="bravo back after its restart")

    def test_02_wrong_key_is_explained(self):
        a = self.lab.node("alpha").start()
        b = self.lab.node("bravo", key="").start()
        self.assertTrue(b.login())
        out = b.run("cluster join " + a.url + " not-the-right-key-not-the-right-key-1234")
        self.assertIn("fingerprint", out, out)

    def test_03_head_redeployed_on_a_blank_disk_gets_its_cluster_back_from_a_member(self):
        a = self.lab.node("alpha").start()
        b = self.lab.node("bravo", join=[a.url]).start()
        self.assertTrue(a.login())
        wait_for(lambda: up(a, 2), 40, what="2 nodes")
        self.assertTrue(a.action("user.create", username="eve", password="Evepass1234")["ok"])
        wait_for(lambda: b.login() and "eve" in str(b.users()), 30, what="eve on bravo")
        a.stop(kill=True)
        a.start(wipe=True)                              # a redeploy with no disk and no backup
        self.assertTrue(a.login())
        wait_for(lambda: up(a, 2), 90, 2, what="bravo reconnected to the new head")
        self.assertTrue(a.login("eve", "Evepass1234"), "the accounts came back from the member")

    def test_04_cluster_state_and_backup_repo_follow_the_head(self):
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        repo = self.lab.dir / "backup.git"
        subprocess.run(["git", "init", "-q", "--bare", str(repo)], check=True)
        env = {"RCONSOLE_BACKUP_URL": str(repo), "RCONSOLE_BACKUP_TOKEN": "x",
               "RCONSOLE_BACKUP_PASSPHRASE": "a-long-lab-passphrase", "RCONSOLE_BACKUP_INTERVAL": "3600"}
        a = self.lab.node("alpha", key="", env=env).start()
        self.assertTrue(a.login())
        out = a.run("cluster init")
        key = re.search(r"[A-Za-z0-9_-]{40,}", out)
        self.assertTrue(key, out)
        key = key.group(0)
        # the member has no backup settings of its own: it uses the head's repository
        b = self.lab.node("bravo", key="").start()
        self.assertTrue(b.login())
        self.assertIn("joined", b.run(f"cluster join {a.url} {key}"))
        wait_for(lambda: "head's repo" in b.run("cluster"), 30, what="bravo to adopt the head's repo")

        def branches():
            return subprocess.run(["git", "--git-dir", str(repo), "branch", "--list"], capture_output=True,
                                  text=True).stdout
        wait_for(lambda: "rconsole-backup-alpha" in branches(), 60, 2, what="the head's snapshot")
        wait_for(lambda: "rconsole-backup-bravo" in branches(), 90, 2, what="the member's snapshot")
        a.stop()                                        # SIGTERM: the shutdown backup runs
        a.start(wipe=True)                              # redeploy: blank disk, no cluster key in the environment
        self.assertTrue(a.login())
        wait_for(lambda: up(a, 2), 90, 2, what="the cluster remembered after the redeploy")
        self.assertIn("this node: alpha (head)", a.run("cluster"))


if __name__ == "__main__":
    unittest.main()
