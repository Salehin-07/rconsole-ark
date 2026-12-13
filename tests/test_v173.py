"""1.7.3: nothing a slow browser or a noisy command does may stall the server."""
import os
import sys
import threading
import time
import unittest
from unittest import mock

import helpers  # noqa: F401

import app
import termsess


class Stuck:
    """A browser that stopped reading: send blocks until its socket is shut down."""

    def __init__(self):
        self.gone = threading.Event()
        self.sock = self

    def send(self, data):
        self.gone.wait(30)

    def shutdown(self, how):
        self.gone.set()


class Collect:
    def __init__(self):
        self.got = []
        self.event = threading.Event()

    def send(self, data):
        self.got.append(data)
        self.event.set()


class SlowBrowser(unittest.TestCase):
    def session(self):
        s = termsess.TermSession.__new__(termsess.TermSession)
        s.lock, s.clients, s.buffer = threading.Lock(), {}, ""
        return s

    def test_a_stuck_browser_blocks_nobody_and_is_dropped(self):
        s, stuck, ok = self.session(), Stuck(), Collect()

        def work():
            s.attach(stuck)
            s.attach(ok)
            for _ in range(40):
                s._broadcast("x" * 65536)

        with mock.patch.object(termsess, "STALL_MAX", 0.2):
            t = threading.Thread(target=work, daemon=True)
            t.start()
            t.join(5)
            self.assertFalse(t.is_alive(), "output must never wait for a browser")
            self.assertTrue(ok.event.wait(5))
            time.sleep(0.4)
            s.check(stuck)
            self.assertTrue(stuck.gone.wait(5))

    def test_a_flood_keeps_the_newest_output_and_the_exit_message(self):
        stuck = Stuck()
        client = termsess._Client(stuck)
        for i in range(100):
            client.put(str(i % 10) * 65536)
        client.put("\x01exit")
        self.assertLessEqual(client._size, termsess.CLIENT_QUEUE_MAX + 65536)
        self.assertEqual(client._queue[-1], "\x01exit")
        client.drop()

    def test_websockets_are_pinged(self):
        self.assertTrue(app.app.config["SOCK_SERVER_OPTIONS"]["ping_interval"])


@unittest.skipIf(sys.platform == "win32", "POSIX shell")
class NoisyCommand(unittest.TestCase):
    def test_endless_output_is_stopped(self):
        import subprocess

        import agent_tools as at

        def spawn(ctx, cmd, out):
            return subprocess.Popen(["sh", "-c", "yes"], stdout=out, start_new_session=True), None

        ctx = at.Ctx("admin", type("S", (), {"runtime": {}, "meta": {}})(), os.getcwd(), threading.Event(),
                     opts={}, keys=[], turn=0)
        with mock.patch.object(at, "_spawn", spawn), mock.patch.object(at, "guard_bash", lambda *a: None), \
                mock.patch.object(at, "OUTPUT_MAX", 1_000_000):
            res = at.t_bash(ctx, {"command": "yes", "timeout": 20})
        self.assertFalse(res["ok"])
        self.assertIn("MB of output", res["content"])


if __name__ == "__main__":
    unittest.main()
