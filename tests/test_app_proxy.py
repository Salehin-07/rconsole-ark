"""The app proxy: big bodies are streamed, and an app can ask for a placeholder to be fetched."""
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import helpers  # noqa: F401  (isolated data folder)
import app as console

BIG = b"x" * (3 * 1024 * 1024)


class Upstream(BaseHTTPRequestHandler):
    wanted = True

    def log_message(self, *args):
        pass

    def reply(self, status, body, headers=()):
        self.send_response(status)
        for k, v in (("Content-Length", str(len(body))), ("Content-Type", "application/octet-stream"), *headers):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/stub") and Upstream.wanted:
            Upstream.wanted = False
            return self.reply(409, b"stub", [("X-Rconsole-Hydrate", "games/a%20b.nes")])
        self.reply(200, BIG)

    def do_POST(self):
        self.reply(200, str(len(self.rfile.read(int(self.headers["Content-Length"])))).encode())


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, **kw):
        with console.app.test_request_context("/x/" + path, **kw):
            res = console._proxy_to(self.server.server_port, path, "x", "/x")
            streamed = res.is_streamed
            res.direct_passthrough = False
            return res.status_code, streamed, res.get_data()

    def test_big_download_is_streamed(self):
        self.assertEqual(self.call("file"), (200, True, BIG))

    def test_big_upload_arrives_whole(self):
        self.assertEqual(self.call("up", method="POST", data=BIG)[2], str(len(BIG)).encode())

    def test_placeholder_is_fetched_then_retried(self):
        Upstream.wanted = True
        with mock.patch.object(console, "_hydrate_for_app", return_value=True) as fetch:
            self.assertEqual(self.call("stub")[0], 200)
        fetch.assert_called_once_with("games/a%20b.nes", mock.ANY, mock.ANY)


if __name__ == "__main__":
    unittest.main()
