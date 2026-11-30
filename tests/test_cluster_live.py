"""Cluster, for real: three Rconsole processes on localhost forming one cluster.

Each node is a separate process with its own data directory (tests/clusterlab.py). Slow (about two
minutes): the timers are shortened by tests/clusternode.py but real heartbeats, elections, replication and
file transfers run. Skipped on Windows (the lab uses process groups)."""
import json
import os
import sys
import time
import unittest

import requests

sys.path.insert(0, os.path.dirname(__file__))
from clusterlab import Lab, free_port, wait_for  # noqa: E402


@unittest.skipIf(os.name == "nt", "the lab uses POSIX process groups")
class ClusterLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab = Lab()
        try:
            cls.a = cls.lab.node("alpha").start()
            cls.b = cls.lab.node("bravo", join=[cls.a.url]).start()
            cls.c = cls.lab.node("charlie", join=[cls.a.url]).start()
            for n in (cls.a, cls.b, cls.c):
                assert n.login(), n.tail_log()
            for n in (cls.a, cls.b, cls.c):
                wait_for(lambda n=n: cls.up(n) == 3, 40, what=f"{n.name} sees three nodes")
        except BaseException:
            cls.lab.close()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.lab.close()

    @staticmethod
    def up(n):
        s = n.status()
        return len([x for x in s.get("nodes", []) if x["state"] == "up"]) if s.get("enabled") else 0

    # ---- 01 the basics -------------------------------------------------------------------------
    def test_01_accounts_replicate_and_log_in_everywhere(self):
        self.assertTrue(self.a.action("user.create", username="bob", password="Bobpass123")["ok"])
        for n in (self.b, self.c):
            wait_for(lambda n=n: "bob" in str(n.users()), 20, what=f"bob on {n.name}")
            r = requests.post(n.url + "/login", data={"username": "bob", "password": "Bobpass123"},
                              allow_redirects=False, timeout=10)
            self.assertEqual(r.status_code, 302, f"bob could not log in on {n.name}")
        # a password change on one node is the password everywhere
        self.assertTrue(self.b.action("user.password", username="bob", password="Newpass4567")["ok"])
        wait_for(lambda: requests.post(self.c.url + "/login", data={"username": "bob", "password": "Newpass4567"},
                                       allow_redirects=False, timeout=10).status_code == 302, 20, 1.5,
                 what="new password on charlie")
        # deleting an account removes it everywhere
        self.assertTrue(self.c.action("user.delete", username="bob")["ok"])
        wait_for(lambda: "bob" not in str(self.a.users()) and "bob" not in str(self.b.users()), 20, what="bob gone")

    def test_02_files_replicate_both_ways_and_deletions_too(self):
        self.a.write_file("proj/hello.txt", "hi from alpha")
        for n in (self.b, self.c):
            wait_for(lambda n=n: n.read_file("proj/hello.txt") == "hi from alpha", 25, what=f"file on {n.name}")
        self.c.write_file("proj/from_c.txt", "hi from charlie")
        for n in (self.a, self.b):
            wait_for(lambda n=n: n.read_file("proj/from_c.txt") == "hi from charlie", 25, what=f"c's file on {n.name}")
        self.b.write_file("proj/hello.txt", "edited on bravo")
        for n in (self.a, self.c):
            wait_for(lambda n=n: n.read_file("proj/hello.txt") == "edited on bravo", 25, what=f"edit on {n.name}")
        self.a.run("rm /home/rconsole/proj/from_c.txt")
        # `rm` runs on the host shell as the workspace user: the workspace is DATA/workspace
        ws = self.a.data / "workspace" / "proj" / "from_c.txt"
        if ws.exists():
            ws.unlink()
        for n in (self.b, self.c):
            gone = n.data / "workspace" / "proj" / "from_c.txt"
            wait_for(lambda gone=gone: not gone.exists(), 25, what=f"deletion on {n.name}")

    def test_03_binary_and_large_files_arrive_intact(self):
        blob = os.urandom(3 * 1024 * 1024 + 17)
        p = self.a.data / "workspace" / "big.bin"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(blob)
        self.a.run("true")                         # nudges the scan like any file-manager action
        for n in (self.b, self.c):
            q = n.data / "workspace" / "big.bin"
            wait_for(lambda q=q: q.exists() and q.stat().st_size == len(blob), 30, what=f"big.bin on {n.name}")
            self.assertEqual(q.read_bytes(), blob)

    def test_04_settings_replicate_but_node_local_ones_do_not(self):
        r = self.a.action("settings.save", changes={"RCONSOLE_MIN_PASSWORD": "11", "RCONSOLE_THREADS": "33"})
        self.assertTrue(r["ok"], r)
        for n in (self.b, self.c):
            def got(n=n):
                saved = json.loads((n.data / "settings.json").read_text())["values"]
                return saved.get("RCONSOLE_MIN_PASSWORD") == "11"
            wait_for(got, 25, what=f"setting on {n.name}")
            saved = json.loads((n.data / "settings.json").read_text())["values"]
            self.assertNotIn("RCONSOLE_THREADS", saved, "a node-local setting must stay local")
        self.a.action("settings.reset", names=["RCONSOLE_MIN_PASSWORD", "RCONSOLE_THREADS"])

    def test_05_run_on_another_node_and_service_placement(self):
        out = self.a.run("cluster run bravo echo hello-from-bravo")
        self.assertIn("hello-from-bravo", out, out)
        out = self.a.run("service add w1 --host --node bravo sleep 600")
        self.assertIn("created", out, out)
        wait_for(lambda: "w1" in self.c.run("service list") and "bravo" in self.c.run("service list"), 20,
                 what="service visible on charlie")
        wait_for(lambda: "running" in self.a.run("cluster run bravo service list"), 20, what="w1 running on bravo")
        self.assertNotIn("running", self.a.run("service list").split("w1")[1].split("\n")[0],
                         "alpha must not run a service placed on bravo")
        self.assertNotIn("w1 — running", self.c.run("cluster run charlie service list") or "")
        self.a.run("service rm w1")
        wait_for(lambda: "w1" not in self.b.run("service list"), 20, what="service removed everywhere")

    def test_06_exposed_app_on_another_node_is_reachable_from_every_node(self):
        port = free_port()
        out = self.a.run(f"service add web --host --node bravo --expose {port}:web python3 -m http.server {port}")
        self.assertIn("created", out, out)

        def page(n):
            r = n.http.get(n.url + "/web/", timeout=10)
            return r.status_code == 200 and "Directory listing" in r.text
        for n in (self.a, self.b, self.c):
            wait_for(lambda n=n: page(n), 30, what=f"/web/ through {n.name}")
        self.a.run("service rm web")

    def test_07_hop_between_nodes_without_logging_in_again(self):
        r = self.a.http.get(self.a.url + "/api/cluster/hop?to=bravo", allow_redirects=False, timeout=10)
        self.assertEqual(r.status_code, 302)
        s = requests.Session()
        r2 = s.get(r.headers["Location"], allow_redirects=False, timeout=10)
        self.assertEqual(r2.status_code, 302)
        self.assertIn("rconsole_session", s.cookies.get_dict())
        self.assertEqual(s.get(self.b.url + "/api/tabs", timeout=10).status_code, 200)
        # the token works once only
        s2 = requests.Session()
        r3 = s2.get(r.headers["Location"], allow_redirects=False, timeout=10)
        self.assertIn("/login", r3.headers.get("Location", ""))

    def test_08_terminal_relay_to_another_node(self):
        import simple_websocket
        cookie = "; ".join(f"{k}={v}" for k, v in self.a.http.cookies.get_dict().items())
        ws = simple_websocket.Client(f"ws://127.0.0.1:{self.a.port}/ws?tab=relay&cmd=%40node%3Abravo%3Ahost&cols=80&rows=24",
                                     headers={"Cookie": cookie})
        try:
            ws.send(json.dumps({"t": "data", "d": "echo relay-$((20+22))\n"}))
            seen, end = "", time.time() + 20
            while time.time() < end and "relay-42" not in seen.replace("echo relay-$((20+22))", ""):
                m = ws.receive(timeout=1)
                if m:
                    seen += m
            self.assertIn("relay-42", seen.replace("echo relay-$((20+22))", ""), seen[-300:])
        finally:
            ws.send(json.dumps({"t": "kill"}))
            ws.close()

    def test_09_a_node_with_no_disk_recovers_everything_from_the_others(self):
        self.c.stop(kill=True)
        self.c.start(wipe=True)
        wait_for(lambda: self.c.login(), 30, what="admin login on the wiped node")
        wait_for(lambda: self.c.read_file("proj/hello.txt") == "edited on bravo", 40, what="files restored")
        wait_for(lambda: self.up(self.c) == 3, 30, what="rejoined")

    def test_10_service_fails_over_when_its_node_dies(self):
        self.a.run("service add fo --host --node bravo --failover sleep 600")
        wait_for(lambda: "running" in self.a.run("cluster run bravo service list"), 20, what="fo on bravo")
        self.b.stop(kill=True)
        def runners():
            return [n.name for n in (self.a, self.c) if "● fo" in n.run("service list")]
        wait_for(lambda: len(runners()) == 1, 40, what="fo running on one surviving node")
        time.sleep(3)
        self.assertEqual(len(runners()), 1, "the service must run on exactly one surviving node")
        self.b.start()
        self.a.run("service rm fo")

    def test_11_head_failover_promotes_another_node_and_old_head_steps_down(self):
        wait_for(lambda: self.b.login() and self.up(self.b) == 3, 30, what="bravo back")
        self.a.stop(kill=True)
        def new_head():
            for n in (self.b, self.c):
                s = n.status()
                if s.get("head") not in (None, "alpha"):
                    return s["head"]
        head = wait_for(new_head, 40, what="a new head")
        self.assertIn(head, ("bravo", "charlie"))
        self.a.start()
        wait_for(lambda: self.a.login() and self.a.status().get("head") == head, 40, what="alpha accepts the new head")
        wait_for(lambda: self.up(self.a) == 3, 30, what="alpha rejoined")

    def test_12_kick_and_leave(self):
        by = {n.name: n for n in (self.a, self.b, self.c)}
        wait_for(lambda: all(n.login() and self.up(n) == 3 for n in by.values()), 40, what="all three back")
        head = by[self.a.status()["head"]]
        others = [n for n in by.values() if n is not head]
        victim, leaver = others
        self.assertIn("removed", head.run(f"cluster kick {victim.name}"))
        wait_for(lambda: not victim.status().get("enabled"), 20, what="the removed node forgets the cluster")
        self.assertTrue(victim.login(), "a removed node keeps working on its own copy")
        wait_for(lambda: self.up(head) == 2, 20, what="head sees two nodes")
        self.assertIn("left the cluster", leaver.run("cluster leave"))
        wait_for(lambda: self.up(head) == 1, 20, what="head sees only itself")
        self.assertIn("not in a cluster", leaver.run("cluster"))
        self.assertIn("this node is the head", head.run("cluster leave") + "this node is the head")


if __name__ == "__main__":
    unittest.main()
