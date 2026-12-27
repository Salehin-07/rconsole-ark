"""The App class: web routes, console commands, background tasks and storage."""
import argparse
import html
import json
import mimetypes
import os
import re
import secrets
import shutil
import sys
import threading
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
MAX_BODY = 8 * 1024 * 1024          # for body()/json(); save_to() streams and takes its own limit


PLACEHOLDER = b"#RCONSOLE-REMOTE-FILE v1\n"  # what repo storage leaves in place of a large file


def is_placeholder(path):
    """Is this file still in repo storage? Only happens to apps with ``"lazy_data": true``."""
    try:
        with open(path, "rb") as f:
            return f.read(len(PLACEHOLDER)) == PLACEHOLDER
    except OSError:
        return False


def _fetch_first(path):
    """For a placeholder in the app's data folder: the reply that asks Rconsole to bring the file back."""
    data = os.environ.get("RA_APP_DATA")
    if not data or not is_placeholder(path):
        return None
    try:
        rel = Path(path).resolve().relative_to(Path(data).resolve()).as_posix()
    except ValueError:
        return None
    return Response("This file is still in repo storage. Reload to try again.", 409, "text/plain; charset=utf-8",
                    {"X-Rconsole-Hydrate": "app-data:" + quote(rel)})


class HTTPError(Exception):
    """Raise it in a route to answer with an error status: ``raise HTTPError(404, "no such note")``."""

    def __init__(self, status, message=""):
        super().__init__(message)
        self.status, self.message = status, message


class Response:
    def __init__(self, body=b"", status=200, content_type="text/html; charset=utf-8", headers=None):
        self.body = body.encode("utf-8") if isinstance(body, str) else body
        self.status, self.content_type, self.headers = status, content_type, dict(headers or {})


class File:
    """Return one to send a file. Range requests work, so video, audio and big files can seek."""

    def __init__(self, path, content_type=None, download_as=None):
        self.path = Path(path)
        self.content_type = content_type or mimetypes.guess_type(self.path.name)[0] or "application/octet-stream"
        self.download_as = download_as


class Request:
    def __init__(self, handler, prefix):
        parts = urlsplit(handler.path)
        self.method = handler.command
        self.path = unquote(parts.path) or "/"
        self.query = {k: v[-1] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        self.headers = handler.headers
        self.prefix = (handler.headers.get("X-Forwarded-Prefix") or prefix).rstrip("/")
        self._stream = handler.rfile
        try:
            self.length = max(0, int(handler.headers.get("Content-Length") or 0))
        except ValueError:
            raise HTTPError(400, "bad Content-Length") from None
        self.unread = self.length

    def url(self, path=""):
        """An address inside this app, with the console's prefix (``/hello/...``)."""
        return f"{self.prefix}/{path.lstrip('/')}"

    def _read(self, n):
        chunk = self._stream.read(min(n, self.unread))
        self.unread -= len(chunk)
        return chunk

    def body(self):
        if self.length > MAX_BODY:
            raise HTTPError(413, "request too large")
        return self._read(self.unread)

    def json(self):
        try:
            return json.loads(self.body() or b"null")
        except ValueError:
            raise HTTPError(400, "not JSON") from None

    def save_to(self, path, max_bytes=512 * 1024 * 1024):
        """Stream the raw request body into ``path`` (for uploads). Returns the size."""
        if self.length > max_bytes:
            raise HTTPError(413, "file too large")
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.part")
        try:
            with open(tmp, "wb") as out:
                while self.unread:
                    chunk = self._read(65536)
                    if not chunk:
                        raise HTTPError(400, "upload was cut off")
                    out.write(chunk)
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()
        return self.length


class App:
    def __init__(self, name=None):
        self.name = name or os.environ.get("RA_APP_NAME") or "app"
        self.prefix = os.environ.get("RA_APP_PREFIX", "")
        self.root = Path(sys.argv[0] or ".").resolve().parent
        self._routes, self._commands, self._tasks = [], {}, []
        self.lock = threading.RLock()      # guards save(); hold it around a load-change-save

    # ------------------------------------------------------------ declaring
    def route(self, path, methods=("GET",), csrf=True):
        """``@app.route("/items/<id>")``. ``<name>`` matches one segment, ``<path:name>`` the rest.

        Cross-site POSTs are refused; pass ``csrf=False`` for a webhook."""
        regex = ""
        for part in re.split(r"(<(?:path:)?\w+>)", path):
            m = re.fullmatch(r"<(path:)?(\w+)>", part)
            regex += f"(?P<{m.group(2)}>{'.+' if m.group(1) else '[^/]+'})" if m else re.escape(part)

        def deco(fn):
            self._routes.append((re.compile(regex + r"\Z"), tuple(methods), csrf, fn))
            return fn
        return deco

    def get(self, path, **kw):
        return self.route(path, ("GET",), **kw)

    def post(self, path, **kw):
        return self.route(path, ("POST",), **kw)

    def static(self, url, folder):
        """Serve the files of ``folder`` (inside the app) under ``url``."""
        base = (self.root / folder).resolve()

        def send(req, file):
            return File(self._inside(base, file))
        self.route(url.rstrip("/") + "/<path:file>")(send)

    def command(self, name=None, help=""):
        """``@app.command("hello")``: the function gets the list of arguments. List it in metadata.json too."""
        def deco(fn):
            self._commands[name or fn.__name__] = (fn, help)
            return fn
        return deco

    def background(self, every):
        """Run the function every ``every`` seconds while the app is running."""
        def deco(fn):
            self._tasks.append((float(every), fn))
            return fn
        return deco

    # ------------------------------------------------------------ storage
    @property
    def data_dir(self):
        """The only place to keep files: it survives updates and is included in backups."""
        d = Path(os.environ.get("RA_APP_DATA") or self.root / ".data")
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def _inside(base, *parts):
        base = Path(base).resolve()
        target = base.joinpath(*parts).resolve()
        if target != base and base not in target.parents:
            raise HTTPError(404)
        return target

    def path(self, *parts):
        """A path inside :attr:`data_dir`; anything that climbs out is refused."""
        return self._inside(self.data_dir, *parts)

    def load(self, key, default=None):
        try:
            return json.loads(self.path(key + ".json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def save(self, key, value):
        with self.lock:
            target = self.path(key + ".json")
            tmp = target.with_name(f".{target.name}.{secrets.token_hex(4)}")
            tmp.write_text(json.dumps(value), encoding="utf-8")
            os.replace(tmp, target)

    escape = staticmethod(html.escape)

    # ------------------------------------------------------------ running
    def handle(self, req):
        """Find the route for ``req`` and return a Response or File."""
        allowed = False
        for regex, methods, csrf, fn in self._routes:
            m = regex.match(req.path)
            if not m:
                continue
            method = "GET" if req.method == "HEAD" else req.method
            if method not in methods:
                allowed = True
                continue
            if csrf and req.method not in SAFE_METHODS and _cross_site(req.headers):
                raise HTTPError(403, "cross-site request blocked")
            return _to_response(fn(req, **m.groupdict()))
        raise HTTPError(405 if allowed else 404)

    def server(self, port, host="127.0.0.1"):
        app = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "ra-app"
            timeout = 120

            def _go(self):
                req = None
                try:
                    req = Request(self, app.prefix)
                    res = app.handle(req)
                except HTTPError as e:
                    res = Response(e.message or HTTPStatus(e.status).phrase, e.status, "text/plain; charset=utf-8")
                except Exception:
                    traceback.print_exc()
                    res = Response("Internal Server Error", 500, "text/plain; charset=utf-8")
                if req is None or req.unread:
                    self.close_connection = True
                _send(self, res)

            do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = _go

        return ThreadingHTTPServer((host, port), Handler)

    def _start_tasks(self):
        stop = threading.Event()

        def loop(every, fn):
            while True:
                try:
                    fn()
                except Exception:
                    traceback.print_exc()
                if stop.wait(every):
                    return
        for every, fn in self._tasks:
            threading.Thread(target=loop, args=(every, fn), daemon=True).start()
        return stop

    def run(self, argv=None):
        argv = sys.argv[1:] if argv is None else argv
        if argv[:1] == ["--command"] and len(argv) > 1:
            entry = self._commands.get(argv[1])
            if not entry:
                print(f"{self.name}: no command '{argv[1]}'", file=sys.stderr)
                raise SystemExit(127)
            result = entry[0](argv[2:])
            if isinstance(result, str):
                print(result)
            raise SystemExit(result if isinstance(result, int) else 0)
        p = argparse.ArgumentParser(prog=self.name)
        p.add_argument("--port", type=int, default=int(os.environ.get("RA_APP_PORT") or os.environ.get("PORT") or 8000))
        port = p.parse_args(argv).port
        stop = self._start_tasks()
        try:
            if self._routes:
                print(f"{self.name} listening on http://127.0.0.1:{port}/", flush=True)
                self.server(port).serve_forever()
            else:
                threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()


def _cross_site(headers):
    site = headers.get("Sec-Fetch-Site")
    if site:
        return site not in ("same-origin", "none")
    origin = headers.get("Origin")
    if not origin:
        return False                    # not a browser
    return urlsplit(origin).netloc != (headers.get("X-Forwarded-Host") or headers.get("Host"))


def _to_response(value):
    if isinstance(value, (Response, File)):
        return value
    if isinstance(value, (dict, list)):
        return Response(json.dumps(value), content_type="application/json")
    if value is None:
        return Response(b"", 204)
    return Response(value)


def _range(header, size):
    """``(start, end)`` inclusive for a single ``bytes=`` range, else ``None``."""
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", header or "")
    if not m or m.groups() == ("", ""):
        return None
    a, b = m.groups()
    start = int(a) if a else max(0, size - int(b))
    end = min(int(b), size - 1) if a and b else size - 1
    if start > end or start >= size:
        raise HTTPError(416)
    return start, end


def _send(handler, res):
    try:
        if isinstance(res, File):
            _send_file(handler, res)
            return
        handler.send_response(res.status)
        handler.send_header("Content-Type", res.content_type)
        handler.send_header("Content-Length", str(len(res.body)))
        for k, v in res.headers.items():
            handler.send_header(k, v)
        handler.end_headers()
        if handler.command != "HEAD":
            handler.wfile.write(res.body)
    except (BrokenPipeError, ConnectionResetError):
        pass


def _send_file(handler, res):
    wait = _fetch_first(res.path)
    if wait:
        _send(handler, wait)
        return
    try:
        f = open(res.path, "rb")
    except OSError:
        _send(handler, Response("Not Found", 404, "text/plain"))
        return
    with f:
        size = os.fstat(f.fileno()).st_size
        try:
            span = _range(handler.headers.get("Range"), size)
        except HTTPError:
            _send(handler, Response(b"", 416, "text/plain", {"Content-Range": f"bytes */{size}"}))
            return
        start, end = span or (0, size - 1)
        handler.send_response(206 if span else 200)
        handler.send_header("Content-Type", res.content_type)
        handler.send_header("Content-Length", str(end - start + 1))
        handler.send_header("Accept-Ranges", "bytes")
        if span:
            handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if res.download_as:
            name = re.sub(r'[^\w. -]', "_", res.download_as)
            handler.send_header("Content-Disposition", f'attachment; filename="{name}"')
        handler.end_headers()
        if handler.command == "HEAD":
            return
        f.seek(start)
        left = end - start + 1
        if span is None:
            shutil.copyfileobj(f, handler.wfile)
            return
        while left > 0:
            chunk = f.read(min(65536, left))
            if not chunk:
                break
            handler.wfile.write(chunk)
            left -= len(chunk)
