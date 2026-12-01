"""Unified cluster mode: signed forwarding header, placement, mode adoption (unit level, no processes)."""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import clusterunified as cu  # noqa: E402
import cluster  # noqa: E402

KEYS = (b"e" * 32, b"m" * 32)


class SignedHeader(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(cluster, "enabled", return_value=True),
                  mock.patch.object(cluster, "keys", return_value=KEYS)):
            p.start()
            self.addCleanup(p.stop)

    def test_valid_header_sets_client_address_host_scheme(self):
        v = cu.sign(None, "203.0.113.9", "bravo.example.com", "https", "GET", "/api/x?a=1")
        env = {}
        self.assertTrue(cu.accept(env, "GET", "/api/x?a=1", v))
        self.assertEqual(env["REMOTE_ADDR"], "203.0.113.9")
        self.assertEqual(env["HTTP_HOST"], "bravo.example.com")
        self.assertEqual(env["wsgi.url_scheme"], "https")

    def test_tampering_is_rejected(self):
        v = cu.sign(None, "203.0.113.9", "h", "https", "GET", "/a")
        self.assertFalse(cu.accept({}, "POST", "/a", v))           # method
        self.assertFalse(cu.accept({}, "GET", "/b", v))            # path
        self.assertFalse(cu.accept({}, "GET", "/a", v.replace("203.0.113.9", "10.0.0.1")))
        self.assertFalse(cu.accept({}, "GET", "/a", "garbage"))

    def test_old_header_is_rejected(self):
        with mock.patch.object(cu.time, "time", return_value=time.time() - 3600):
            v = cu.sign(None, "1.2.3.4", "h", "http", "GET", "/a")
        self.assertFalse(cu.accept({}, "GET", "/a", v))

    def test_other_cluster_key_is_rejected(self):
        v = cu.sign(None, "1.2.3.4", "h", "http", "GET", "/a")
        with mock.patch.object(cluster, "keys", return_value=(b"x" * 32, b"y" * 32)):
            self.assertFalse(cu.accept({}, "GET", "/a", v))


class Mode(unittest.TestCase):
    def test_outside_a_cluster_it_is_replicated(self):
        with mock.patch.object(cluster, "enabled", return_value=False):
            self.assertEqual(cu.mode(), "replicated")
            self.assertFalse(cu.is_gateway())

    def test_member_is_gateway_head_is_not(self):
        with mock.patch.object(cluster, "enabled", return_value=True), \
                mock.patch.object(cluster, "_load", return_value={"mode": "unified"}), \
                mock.patch.object(cluster, "bootstrapped", return_value=True):
            with mock.patch.object(cluster, "am_head", return_value=False):
                self.assertTrue(cu.is_gateway())
            with mock.patch.object(cluster, "am_head", return_value=True):
                self.assertFalse(cu.is_gateway())

    def test_unknown_mode_falls_back(self):
        with mock.patch.object(cluster, "enabled", return_value=True), \
                mock.patch.object(cluster, "_load", return_value={"mode": "weird"}):
            self.assertEqual(cu.mode(), "replicated")


class Placement(unittest.TestCase):
    def _fake(self, nodes, head="alpha", me="alpha"):
        """nodes: name -> (free_mb, cpus, cpu_pct)"""
        def free(n):
            return nodes[n][0]

        class P:
            def __init__(s, n):
                s.info = {"tags": []}
                s.metrics = {"cpus": nodes[n][1], "cpu": nodes[n][2]}
        patches = [
            mock.patch.object(cluster, "usable_nodes", return_value=list(nodes)),
            mock.patch.object(cluster, "free_mem", side_effect=free),
            mock.patch.object(cluster, "my_name", return_value=me),
            mock.patch.object(cluster, "head_name", return_value=head),
            mock.patch.object(cluster, "my_tags", return_value=[]),
            mock.patch.object(cluster, "get_peer", side_effect=lambda n: P(n)),
            mock.patch.object(cluster, "metrics", return_value={"cpus": nodes[me][1], "cpu": nodes[me][2]}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_most_room_wins_and_head_keeps_a_reserve(self):
        self._fake({"alpha": (300, 0.1, 5), "bravo": (250, 0.1, 5), "charlie": (180, 0.1, 5)})
        self.assertEqual(cu.best(), "bravo")      # alpha has 300 but 128 are reserved: 172 < 250

    def test_busy_cpu_lowers_the_score(self):
        self._fake({"alpha": (100, 1, 5), "bravo": (400, 1, 95), "charlie": (300, 1, 5)})
        self.assertEqual(cu.best(), "charlie")

    def test_nothing_usable(self):
        self._fake({"alpha": (300, 1, 5)})
        self.assertEqual(cu.best(need=("gpu",)), None)


if __name__ == "__main__":
    unittest.main()
