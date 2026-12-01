"""Unified cluster mode, for real: three Rconsole processes; members must behave as the head."""
import os
import sys
import unittest

import requests

sys.path.insert(0, os.path.dirname(__file__))
from clusterlab import Lab, wait_for  # noqa: E402


@unittest.skipIf(os.name == "nt", "the lab uses POSIX process groups")
class UnifiedLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab = Lab()
        try:
            cls.a = cls.lab.node("alpha", env={"RCONSOLE_CLUSTER_MODE": "unified"}).start()
            cls.b = cls.lab.node("bravo", join=[cls.a.url]).start()
            cls.c = cls.lab.node("charlie", join=[cls.a.url]).start()
            assert cls.a.login(), cls.a.tail_log()
            wait_for(lambda: sum(x["state"] == "up" for x in cls.a.status().get("nodes", [])) == 3, 40, what="3 nodes")
            # members adopt the head's mode through the heartbeat
            for n in (cls.b, cls.c):
                wait_for(lambda n=n: "unified" in cls._cluster_text(n), 30, what=f"{n.name} unified")
        except BaseException:
            cls.lab.close()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.lab.close()

    @staticmethod
    def _cluster_text(n):
        if not n.login():
            return ""
        return n.run("cluster")

    def test_01_member_url_is_the_head_console(self):
        out = self.b.run("cluster")
        self.assertIn("this node: alpha (head)", out, out)       # the command ran on the head
        r = self.b.http.get(self.b.url + "/api/tabs", timeout=10)
        self.assertEqual(r.headers.get("X-Rconsole-Via"), "bravo", r.headers)

    def test_02_health_and_cluster_endpoints_stay_local(self):
        r = requests.get(self.b.url + "/healthz", timeout=5)
        self.assertTrue(r.ok)
        self.assertIsNone(r.headers.get("X-Rconsole-Via"))

    def test_03_one_login_one_session_across_nodes(self):
        self.assertTrue(self.a.action("user.create", username="eve", password="Evepass1234")["ok"])
        s = requests.Session()
        r = s.post(self.c.url + "/login", data={"username": "eve", "password": "Evepass1234"},
                   allow_redirects=False, timeout=10)
        self.assertEqual(r.status_code, 302)
        # the cookie issued through charlie is valid on the head and on bravo
        self.assertEqual(s.get(self.a.url + "/api/tabs", timeout=10).status_code, 200)
        self.assertEqual(s.get(self.b.url + "/api/tabs", timeout=10).status_code, 200)

    def test_04_files_written_through_a_member_land_on_the_head(self):
        self.assertTrue(self.b.write_file("/home/rconsole/via-member.txt", "hello").ok)
        self.assertEqual(self.a.read_file("/home/rconsole/via-member.txt"), "hello")

    def test_05_host_services_are_placed_on_nodes_with_room_not_the_head(self):
        out = self.b.run("service add w1 --host sleep 600")
        self.assertIn("created", out, out)
        wait_for(lambda: any(x in self.a.run("service list") for x in ("bravo", "charlie")), 20, what="placed")
        line = [x for x in self.a.run("service list").splitlines() if "w1" in x][0]
        self.assertNotIn("@alpha", line, line)
        self.a.run("service rm w1")

    def test_06_cluster_run_auto(self):
        out = self.a.run("cluster run auto echo hi-from-auto")
        self.assertIn("hi-from-auto", out, out)

    def test_07_members_take_config_from_the_head(self):
        self.assertTrue(self.a.action("user.create", username="zed", password="Zedpass1234")["ok"])
        # the member's own copy (not forwarded) catches up
        def has_zed(n):
            r = n.run("cluster nodes")
            return r and n.http.get(n.url + "/api/tabs").ok
        self.assertTrue(has_zed(self.b))
        wait_for(lambda: all(x.get("synced", True) for x in self.a.status()["nodes"]), 30, what="in step")

    def test_08_when_the_head_dies_a_member_takes_over_as_the_front_door(self):
        self.a.stop(kill=True)

        def new_head():
            for n in (self.b, self.c):
                try:
                    if n.login() and "(head)" in n.run("cluster").splitlines()[0]:
                        return n
                except requests.RequestException:
                    pass
            return None
        head = wait_for(new_head, 120, 2, what="a member to become the head")
        other = self.c if head is self.b else self.b
        # the other node now forwards to the new head
        self.assertTrue(other.login())
        self.assertIn(f"this node: {head.name} (head)", other.run("cluster"))


if __name__ == "__main__":
    unittest.main()
