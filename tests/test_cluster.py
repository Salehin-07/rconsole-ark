"""Cluster building blocks: sealed transport, tokens, replication merge rules, placement, file-sync safety.

The end-to-end behaviour (real nodes talking to each other) is in test_cluster_live.py."""
import io
import os
import time
import unittest

import helpers  # noqa: F401

import cluster
import clusterfs
import clusterio
import config
import services

KEY = "unit-test-cluster-key-0123456789"
OTHER = "another-cluster-key-0123456789ab"


class SealedTransport(unittest.TestCase):
    def setUp(self):
        self.k = clusterio.derive(KEY)

    def roundtrip(self, chunks, key=None, aad=b"aad"):
        base = os.urandom(12)
        wire = b"".join(clusterio.seal_frames(self.k[0], base, aad, chunks))
        r = io.BytesIO(wire)
        return list(clusterio.open_frames((key or self.k)[0], base, aad, r.read)), wire, base

    def test_many_frames_roundtrip_and_are_not_plaintext(self):
        data = [b'{"op":1}', os.urandom(clusterio.FRAME), b"tail", b""]
        out, wire, _ = self.roundtrip(data)
        self.assertEqual(out, data)
        self.assertNotIn(b'{"op":1}', wire)

    def test_a_single_flipped_bit_is_rejected(self):
        base = os.urandom(12)
        wire = bytearray(b"".join(clusterio.seal_frames(self.k[0], base, b"x", [b"hello world"])))
        wire[10] ^= 1
        with self.assertRaises(clusterio.ClusterAuthError):
            list(clusterio.open_frames(self.k[0], base, b"x", io.BytesIO(bytes(wire)).read))

    def test_a_truncated_stream_is_rejected(self):
        base = os.urandom(12)
        frames = list(clusterio.seal_frames(self.k[0], base, b"x", [b"one", b"two", b"three"]))
        with self.assertRaises(clusterio.ClusterAuthError):
            list(clusterio.open_frames(self.k[0], base, b"x", io.BytesIO(b"".join(frames[:-1])).read))

    def test_reordered_frames_are_rejected(self):
        base = os.urandom(12)
        f = list(clusterio.seal_frames(self.k[0], base, b"x", [b"one", b"two", b"three"]))
        with self.assertRaises(clusterio.ClusterAuthError):
            list(clusterio.open_frames(self.k[0], base, b"x", io.BytesIO(f[1] + f[0] + f[2]).read))

    def test_wrong_key_or_wrong_context_cannot_read_it(self):
        base = os.urandom(12)
        wire = b"".join(clusterio.seal_frames(self.k[0], base, b"path-a", [b"secret"]))
        with self.assertRaises(clusterio.ClusterAuthError):
            list(clusterio.open_frames(clusterio.derive(OTHER)[0], base, b"path-a", io.BytesIO(wire).read))
        with self.assertRaises(clusterio.ClusterAuthError):
            list(clusterio.open_frames(self.k[0], base, b"path-b", io.BytesIO(wire).read))

    def headers(self, path="/_cluster/hb", node="n1", ts=None, nonce=None, key=KEY):
        ts = str(int(time.time()) if ts is None else ts)
        nh = nonce or os.urandom(12).hex()
        return {"X-RC-Node": node, "X-RC-Ts": ts, "X-RC-N": nh,
                "X-RC-Sig": clusterio.sign(clusterio.derive(key)[1], "POST", path, node, ts, nh)}

    def test_request_headers_are_checked(self):
        h = self.headers()
        self.assertEqual(clusterio.verify_request(self.k, "POST", "/_cluster/hb", h)[0], "n1")
        with self.assertRaises(clusterio.ClusterAuthError):                      # replay
            clusterio.verify_request(self.k, "POST", "/_cluster/hb", h)
        with self.assertRaises(clusterio.ClusterAuthError):                      # other path
            clusterio.verify_request(self.k, "POST", "/_cluster/push", self.headers())
        with self.assertRaises(clusterio.ClusterAuthError):                      # other key
            clusterio.verify_request(self.k, "POST", "/_cluster/hb", self.headers(key=OTHER))
        with self.assertRaises(clusterio.ClusterAuthError):                      # clock too far off
            clusterio.verify_request(self.k, "POST", "/_cluster/hb", self.headers(ts=time.time() - 600))
        with self.assertRaises(clusterio.ClusterAuthError):                      # nothing at all
            clusterio.verify_request(self.k, "POST", "/_cluster/hb", {})

    def test_short_keys_are_refused(self):
        self.assertIsNotNone(clusterio.check_key("short"))
        self.assertIsNone(clusterio.check_key(KEY))
        self.assertNotEqual(clusterio.fingerprint(KEY), clusterio.fingerprint(OTHER))

    def test_hop_tokens_work_once_and_expire(self):
        t = clusterio.make_token(self.k, {"u": "ark", "to": "n2"})
        self.assertEqual(clusterio.read_token(self.k, t)["u"], "ark")
        self.assertIsNone(clusterio.read_token(self.k, t), "a token must work only once")
        self.assertIsNone(clusterio.read_token(clusterio.derive(OTHER), clusterio.make_token(self.k, {"u": "x"})))
        self.assertIsNone(clusterio.read_token(self.k, clusterio.make_token(self.k, {"u": "x"}, ttl=-1)))
        self.assertIsNone(clusterio.read_token(self.k, "garbage"))


class FakeDoc:
    name = "users"

    def __init__(self):
        self.data = {}

    def sig(self):
        return len(self.data)

    def read(self):
        return dict(self.data)

    def write(self, changes):
        cluster._apply_changes(self.data, changes)

    def valid(self, k, v):
        return isinstance(v, dict)


class Replication(unittest.TestCase):
    def setUp(self):
        self.old = dict(cluster.DOCS)
        self.doc = FakeDoc()
        cluster.DOCS.clear()
        cluster.DOCS["users"] = self.doc
        cluster._meta["docs"].clear()
        cluster._sigs.clear()

    def tearDown(self):
        cluster.DOCS.clear()
        cluster.DOCS.update(self.old)
        cluster._meta["docs"].clear()
        cluster._sigs.clear()

    def entry(self, key, wall, value, deleted=0, node="peer"):
        return ["users", key, [wall, 0, node], deleted, value]

    def test_newest_stamp_wins_per_key_not_per_document(self):
        cluster.apply_docs([self.entry("a", 100, {"v": 1}), self.entry("b", 100, {"v": 1})])
        cluster.apply_docs([self.entry("a", 50, {"v": "old"}), self.entry("b", 200, {"v": 2})])
        self.assertEqual(self.doc.data, {"a": {"v": 1}, "b": {"v": 2}})

    def test_deletion_is_a_tombstone_that_a_later_write_overrides(self):
        cluster.apply_docs([self.entry("a", 100, {"v": 1})])
        cluster.apply_docs([self.entry("a", 200, None, deleted=1)])
        self.assertEqual(self.doc.data, {})
        cluster.apply_docs([self.entry("a", 150, {"v": "late"})])       # older than the delete: stays deleted
        self.assertEqual(self.doc.data, {})
        cluster.apply_docs([self.entry("a", 300, {"v": 3})])
        self.assertEqual(self.doc.data, {"a": {"v": 3}})

    def test_equal_stamps_break_ties_by_node_name_the_same_way_everywhere(self):
        cluster.apply_docs([self.entry("a", 100, {"v": "x"}, node="aaa")])
        cluster.apply_docs([self.entry("a", 100, {"v": "y"}, node="zzz")])
        self.assertEqual(self.doc.data["a"], {"v": "y"})
        cluster.apply_docs([self.entry("a", 100, {"v": "x"}, node="aaa")])
        self.assertEqual(self.doc.data["a"], {"v": "y"})

    def test_invalid_values_and_unknown_documents_are_ignored(self):
        n = cluster.apply_docs([self.entry("a", 100, "not a dict"), ["nope", "k", [1, 0, "p"], 0, {}], ["bad"]])
        self.assertEqual((n, self.doc.data), (0, {}))

    def test_local_edits_get_stamps_and_remote_changes_are_not_echoed_back(self):
        cluster.apply_docs([self.entry("remote", 100, {"v": 1})])
        self.assertEqual(cluster.scan_docs(), [], "applying a peer's change must not look like a local edit")
        self.doc.data["mine"] = {"v": 2}
        out = cluster.scan_docs()
        self.assertEqual([(e[0], e[1], e[3]) for e in out], [("users", "mine", 0)])
        del self.doc.data["remote"]
        out = cluster.scan_docs()
        self.assertEqual([(e[1], e[3]) for e in out], [("remote", 1)])
        self.assertEqual(cluster.scan_docs(), [])

    def test_digest_changes_with_content_and_matches_between_equal_states(self):
        d0 = cluster.digests()["users"]
        cluster.apply_docs([self.entry("a", 100, {"v": 1})])
        d1 = cluster.digests()["users"]
        self.assertNotEqual(d0, d1)
        cluster._meta["docs"].clear()
        cluster.apply_docs([self.entry("a", 100, {"v": 1})])
        self.assertEqual(cluster.digests()["users"], d1)

    def test_mirror_replaces_local_data_with_the_peers(self):
        self.doc.data.update({"default-admin": {"v": 0}, "x": {"v": 1}})
        cluster.mirror({"docs": {"users": {"values": {"x": {"v": 9}, "y": {"v": 2}},
                                           "meta": {"x": [[5, 0, "p"], "h", 0], "y": [[6, 0, "p"], "h", 0]}}}})
        self.assertEqual(self.doc.data, {"x": {"v": 9}, "y": {"v": 2}})
        self.assertEqual(cluster.scan_docs(), [], "after a mirror nothing is a pending local edit")


class Placement(unittest.TestCase):
    def setUp(self):
        self.saved = (dict(cluster._peers), cluster.my_name, cluster.my_tags, cluster.my_priority,
                      cluster.free_mem, cluster.usable_nodes)
        cluster.my_name = lambda: "me"
        cluster.my_tags = lambda: ["render", "sleeps"]
        cluster.my_priority = lambda: 50
        cluster._peers.clear()

    def tearDown(self):
        (peers, cluster.my_name, cluster.my_tags, cluster.my_priority, cluster.free_mem,
         cluster.usable_nodes) = self.saved
        cluster._peers.clear()
        cluster._peers.update(peers)

    def peer(self, name, tags, prio=50, up=True, mem_free=300):
        p = cluster.Peer(name, {"url": "http://x", "tags": tags, "priority": prio})
        p.last_seen = time.monotonic() if up else 0
        p.metrics = {"mem_total": 512 << 20, "mem": (512 - mem_free) << 20}
        cluster._peers[name] = p
        return p

    def test_services_stay_on_this_node_unless_it_cannot_host_them(self):
        cluster.free_mem = lambda n: 200
        self.peer("vps", ["vps", "always-on"], mem_free=4000)
        self.assertEqual(cluster.pick_node(), "me", "no extra hop when this node has room")
        cluster.free_mem = lambda n: 40 if n == "me" else 4000
        self.assertEqual(cluster.pick_node(), "vps")

    def test_need_tags_decide_which_nodes_qualify(self):
        cluster.free_mem = lambda n: 200
        self.peer("vps", ["vps", "always-on"])
        self.peer("r2", ["render", "sleeps"])
        self.assertEqual(cluster.pick_node(["always-on"]), "vps")
        self.assertIsNone(cluster.pick_node(["gpu"]))
        self.peer("down-vps", ["always-on"], up=False)
        self.assertNotIn("down-vps", cluster.usable_nodes())

    def test_new_head_is_chosen_by_priority_then_always_on_then_name(self):
        self.peer("b", ["vps", "always-on"], prio=100)
        self.peer("a", ["vps", "always-on"], prio=100)
        self.peer("c", ["render"], prio=99)
        self.assertEqual(cluster.best_candidate(), "a")
        self.assertEqual(cluster.best_candidate(exclude=("a",)), "b")
        cluster._peers["a"].last_seen = 0
        self.assertEqual(cluster.best_candidate(), "b", "a node that is not up cannot be elected")


class FileSyncSafety(unittest.TestCase):
    def test_keys_cannot_escape_the_replicated_roots(self):
        for bad in ("host/../../etc/passwd", "../x", "/etc/passwd", "etc/passwd", "host/a/../../../x",
                    "vm/alice/debian/etc/shadow", "vm/../../x"):
            with self.assertRaises(ValueError, msg=bad):
                clusterfs._safe_path(bad, create=True)

    def test_caches_and_temp_files_are_not_replicated(self):
        for key in ("host/p/node_modules/x/y.js", "host/a/__pycache__/m.pyc", "host/.cache/z", "host/p/.rcf-1-file"):
            self.assertTrue(clusterfs._excluded_key(key), key)
        self.assertFalse(clusterfs._excluded_key("host/projects/site/index.html"))

    def test_a_peer_cannot_make_us_write_outside_the_workspace_via_an_announcement(self):
        before = set(os.listdir(config.DATA_DIR))
        cluster_enabled = clusterfs.enabled
        clusterfs.enabled = lambda: True
        try:
            n = clusterfs.on_entries("peer", [["host/../../evil", [1, 0, "p"], "d", 0, 0, 0, 0o755],
                                              ["../evil.txt", [1, 0, "p"], "f", 0, 5, 0, 0o644]])
        finally:
            clusterfs.enabled = cluster_enabled
        self.assertEqual(n, 0)
        self.assertEqual(set(os.listdir(config.DATA_DIR)), before)

    def test_deleting_a_file_we_never_tracked_only_records_the_tombstone(self):
        ws = config.WORKSPACE_DIR
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "keep-me.txt").write_text("mine")
        cluster_enabled = clusterfs.enabled
        clusterfs.enabled = lambda: True
        try:
            clusterfs.on_entries("peer", [["host/keep-me.txt", [9e12, 0, "p"], "f", 1, 0, 0, 0]])
        finally:
            clusterfs.enabled = cluster_enabled
        self.assertEqual((ws / "keep-me.txt").read_text(), "mine")


class ServicesAndSettings(unittest.TestCase):
    def test_services_outside_a_cluster_ignore_the_node_field(self):
        self.assertTrue(services.mine({"name": "x", "node": "anything"}))
        self.assertTrue(services.mine({"name": "x"}))

    def test_cluster_settings_stay_on_their_node_and_the_key_is_a_secret(self):
        self.assertIn("RCONSOLE_CLUSTER_KEY", config.SECRET_ENV_VARS)
        for name in ("RCONSOLE_CLUSTER_KEY", "RCONSOLE_CLUSTER_URL", "PORT", "RCONSOLE_PUBLIC_URL"):
            self.assertFalse(cluster._settings_replicable(name), name)
        self.assertTrue(cluster._settings_replicable("RCONSOLE_MIN_PASSWORD"))

    def test_branch_names_get_the_node_suffix_only_inside_a_cluster(self):
        self.assertEqual(cluster.node_branch("rconsole-backup"), "rconsole-backup")

    def test_node_names_are_sanitised(self):
        self.assertEqual(cluster._sanitize("My_Node.Example"), "my-node-example")
        self.assertEqual(cluster._sanitize("!!!"), "")


if __name__ == "__main__":
    unittest.main()
