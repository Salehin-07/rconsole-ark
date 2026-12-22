"""Object-storage drivers used by repo storage (gitstore.py) and backups (backup.py).

Four drivers, standard library only:

* ``s3``     any S3-compatible service (AWS, Cloudflare R2, Backblaze B2, Wasabi, MinIO, DigitalOcean Spaces,
             Google Cloud Storage with HMAC keys, Tigris, Supabase ...), signed with AWS Signature v4;
* ``webdav`` Nextcloud, ownCloud and any other WebDAV server;
* ``rclone`` everything else (Google Drive, OneDrive, Dropbox, Box, Mega, pCloud, Azure Blob, SFTP, FTP ...)
             through the rclone program, downloaded and checksum-verified on first use;
* ``folder`` a local folder or mounted disk.

A driver has ``put(key, path)``, ``put_bytes``, ``fetch(key, sink) -> bool``, ``get(key)``, ``delete`` and ``list``.
"""
import base64
import configparser
import datetime
import hashlib
import hmac
import http.client
import io
import json
import os
import platform
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import config

PROVIDERS = ("s3", "webdav", "rclone", "folder")
LABELS = {"s3": "S3-compatible storage", "webdav": "WebDAV", "rclone": "rclone remote", "folder": "folder"}
CHUNK = 1024 * 1024
TIMEOUT = 120
TRIES = 3
RCLONE_VERSION = "v1.76.0"
RCLONE_BASE = f"https://github.com/rclone/rclone/releases/download/{RCLONE_VERSION}"


class ObjError(Exception):
    pass


def secrets_in_use():
    return [s for s in (config.S3_SECRET_KEY, config.WEBDAV_PASSWORD, config.RCLONE_CONFIG_TEXT) if len(s) >= 4]


def problems(kind):
    """Why this provider cannot work yet (empty list: it can)."""
    out = []
    if kind == "s3":
        for value, env in ((config.S3_BUCKET, "RCONSOLE_S3_BUCKET"), (config.S3_ACCESS_KEY, "RCONSOLE_S3_ACCESS_KEY"),
                           (config.S3_SECRET_KEY, "RCONSOLE_S3_SECRET_KEY")):
            if not value:
                out.append(f"{env} is not set")
    elif kind == "webdav":
        if not config.WEBDAV_URL.startswith(("http://", "https://")):
            out.append("RCONSOLE_WEBDAV_URL must be an http(s) address")
    elif kind == "rclone":
        if ":" not in config.RCLONE_REMOTE:
            out.append("RCONSOLE_RCLONE_REMOTE must look like name:folder")
    elif kind == "folder":
        if not config.STORE_DIR:
            out.append("RCONSOLE_STORE_DIR is not set")
    else:
        out.append(f"unknown storage provider {kind!r}")
    return out


def describe(kind):
    if kind == "s3":
        return f"S3 bucket {config.S3_BUCKET or '?'}" + (f" at {config.S3_ENDPOINT}" if config.S3_ENDPOINT else "")
    if kind == "webdav":
        u = urllib.parse.urlsplit(config.WEBDAV_URL)
        return f"WebDAV {u.hostname or '?'}{u.path}"
    if kind == "rclone":
        return f"rclone {config.RCLONE_REMOTE or '?'}"
    return f"folder {config.STORE_DIR or '?'}"


class _Driver:
    workers = 4

    def put_bytes(self, key, data):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(data)
        try:
            self.put(key, f.name)
        finally:
            os.unlink(f.name)

    def get(self, key):
        """The bytes of a small object, or ``None`` when it does not exist."""
        buf = io.BytesIO()
        return buf.getvalue() if self.fetch(key, buf.write) else None


class FolderDriver(_Driver):
    def __init__(self, root):
        self.root = Path(root)

    def _p(self, key):
        return self.root.joinpath(*[x for x in key.split("/") if x not in ("", ".", "..")])

    def put(self, key, path):
        dst = self._p(key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        shutil.copyfile(path, tmp)
        os.replace(tmp, dst)

    def fetch(self, key, sink):
        try:
            with open(self._p(key), "rb") as f:
                for buf in iter(lambda: f.read(CHUNK), b""):
                    sink(buf)
            return True
        except FileNotFoundError:
            return False

    def delete(self, key):
        self._p(key).unlink(missing_ok=True)

    def list(self, prefix):
        base = self._p(prefix)
        return [p.relative_to(base).as_posix() for p in base.rglob("*")
                if p.is_file() and not p.name.endswith(".part")] if base.is_dir() else []


def _request(method, url, headers, body_path=None, sink=None):
    """One HTTP request with retries. Returns ``(status, body_bytes)``; a 200 body goes to ``sink`` if given."""
    u = urllib.parse.urlsplit(url)
    target = (u.path or "/") + ("?" + u.query if u.query else "")
    for attempt in range(TRIES):
        conn = (http.client.HTTPSConnection(u.netloc, timeout=TIMEOUT, context=ssl.create_default_context())
                if u.scheme == "https" else http.client.HTTPConnection(u.netloc, timeout=TIMEOUT))
        sent_to_sink = False
        try:
            hdrs = dict(headers() if callable(headers) else headers)
            if body_path is not None:
                hdrs["Content-Length"] = str(os.path.getsize(body_path))
                with open(body_path, "rb") as body:
                    conn.request(method, target, body=body, headers=hdrs)
                    r = conn.getresponse()
            else:
                if method in ("PUT", "MKCOL"):
                    hdrs.setdefault("Content-Length", "0")
                conn.request(method, target, headers=hdrs)
                r = conn.getresponse()
            if r.status >= 500 or r.status == 429:
                r.read()
                if attempt + 1 < TRIES:
                    time.sleep(1 + attempt * 2)
                    continue
                return r.status, b""
            if sink is not None and r.status == 200:
                for buf in iter(lambda: r.read(CHUNK), b""):
                    sent_to_sink = True
                    sink(buf)
                if r.length:                     # the connection closed early
                    raise ObjError("the download was cut short")
                return 200, b""
            return r.status, r.read()
        except (OSError, http.client.HTTPException) as e:
            if sent_to_sink or attempt + 1 >= TRIES:
                raise ObjError(f"cannot reach {u.hostname}: {type(e).__name__}: {e}") from None
            time.sleep(1 + attempt * 2)
        finally:
            conn.close()
    raise ObjError("request failed")


class S3Driver(_Driver):
    def __init__(self):
        self.bucket, self.region = config.S3_BUCKET, config.S3_REGION or "us-east-1"
        endpoint = config.S3_ENDPOINT.rstrip("/")
        if endpoint and "://" not in endpoint:
            endpoint = "https://" + endpoint
        if endpoint:                             # path style: works for R2, B2, MinIO, Wasabi, Spaces, GCS
            self.base = f"{endpoint}/{urllib.parse.quote(self.bucket)}"
        elif "." in self.bucket:
            self.base = f"https://s3.{self.region}.amazonaws.com/{self.bucket}"
        else:
            self.base = f"https://{self.bucket}.s3.{self.region}.amazonaws.com"

    def _headers(self, method, url, payload_hash, now=None):
        u = urllib.parse.urlsplit(url)
        now = now or datetime.datetime.now(datetime.timezone.utc)
        stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
        headers = {"host": u.netloc, "x-amz-content-sha256": payload_hash, "x-amz-date": stamp}
        signed = ";".join(sorted(headers))
        canonical = "\n".join([method, u.path or "/", u.query,
                               "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), signed, payload_hash])
        scope = f"{day}/{self.region}/s3/aws4_request"
        to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
        key = ("AWS4" + config.S3_SECRET_KEY).encode()
        for part in (day, self.region, "s3", "aws4_request"):
            key = hmac.new(key, part.encode(), hashlib.sha256).digest()
        sig = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
        headers["Authorization"] = (f"AWS4-HMAC-SHA256 Credential={config.S3_ACCESS_KEY}/{scope}, "
                                    f"SignedHeaders={signed}, Signature={sig}")
        return headers

    def _url(self, key="", query=None):
        url = self.base + "/" + urllib.parse.quote(key, safe="/-_.~")
        if query:
            url += "?" + "&".join(f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(v, safe='-_.~')}"
                                  for k, v in sorted(query.items()))
        return url

    def _call(self, method, url, body_path=None, sink=None):
        digest = hashlib.sha256()
        if body_path:
            with open(body_path, "rb") as f:
                for buf in iter(lambda: f.read(CHUNK), b""):
                    digest.update(buf)
        payload = digest.hexdigest()
        return _request(method, url, lambda: self._headers(method, url, payload), body_path, sink)

    @staticmethod
    def _fail(what, status, body):
        code = ""
        try:
            code = ET.fromstring(body).findtext("Code") or ""
        except ET.ParseError:
            pass
        hint = " (check the region and endpoint)" if status in (301, 307) else ""
        raise ObjError(f"S3 {what} failed: HTTP {status} {code}{hint}")

    def put(self, key, path):
        status, body = self._call("PUT", self._url(key), body_path=path)
        if status not in (200, 201):
            self._fail("upload", status, body)

    def fetch(self, key, sink):
        status, body = self._call("GET", self._url(key), sink=sink)
        if status == 200:
            return True
        if status == 404 and b"NoSuchBucket" not in body:
            return False
        self._fail("download", status, body)

    def delete(self, key):
        status, body = self._call("DELETE", self._url(key))
        if status not in (200, 204, 404):
            self._fail("delete", status, body)

    def list(self, prefix):
        out, token = [], None
        while True:
            query = {"list-type": "2", "prefix": prefix + "/"}
            if token:
                query["continuation-token"] = token
            status, body = self._call("GET", self._url("", query))
            if status != 200:
                self._fail("list", status, body)
            root = ET.fromstring(body)
            ns = root.tag[:root.tag.index("}") + 1] if root.tag.startswith("{") else ""
            out += [c.findtext(ns + "Key")[len(prefix) + 1:] for c in root.findall(ns + "Contents")]
            token = root.findtext(ns + "NextContinuationToken")
            if root.findtext(ns + "IsTruncated") != "true" or not token:
                return out


class WebDAVDriver(_Driver):
    workers = 2

    def __init__(self):
        self.base = config.WEBDAV_URL.rstrip("/")
        self._made = set()

    def _headers(self, extra=None):
        h = dict(extra or {})
        if config.WEBDAV_USER or config.WEBDAV_PASSWORD:
            raw = f"{config.WEBDAV_USER}:{config.WEBDAV_PASSWORD}".encode()
            h["Authorization"] = "Basic " + base64.b64encode(raw).decode()
        return h

    def _url(self, key):
        return self.base + "/" + urllib.parse.quote(key, safe="/-_.~")

    def _make_base(self):
        """The configured folder itself may not exist yet (failures are fine: the upload reports the real problem)."""
        u = urllib.parse.urlsplit(self.base)
        parts = [p for p in u.path.split("/") if p]
        for i in range(1, len(parts) + 1):
            _request("MKCOL", f"{u.scheme}://{u.netloc}/{'/'.join(parts[:i])}/", self._headers())

    def _mkdirs(self, key):
        if not self._made:
            self._make_base()
            self._made.add("")
        parts = key.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            d = "/".join(parts[:i])
            if d not in self._made:
                status, _ = _request("MKCOL", self._url(d) + "/", self._headers())
                if status in (201, 405, 301):    # made, or already there
                    self._made.add(d)

    def put(self, key, path):
        self._mkdirs(key)
        status, _ = _request("PUT", self._url(key), self._headers(), body_path=path)
        if status not in (200, 201, 204):
            raise ObjError(f"WebDAV upload failed: HTTP {status}")

    def fetch(self, key, sink):
        status, _ = _request("GET", self._url(key), self._headers(), sink=sink)
        if status in (200, 404):
            return status == 200
        raise ObjError(f"WebDAV download failed: HTTP {status}")

    def delete(self, key):
        status, _ = _request("DELETE", self._url(key), self._headers())
        if status not in (200, 202, 204, 404):
            raise ObjError(f"WebDAV delete failed: HTTP {status}")

    def list(self, prefix):
        out, todo = [], [prefix]
        root_path = urllib.parse.unquote(urllib.parse.urlsplit(self._url(prefix)).path).rstrip("/")
        while todo:
            d = todo.pop()
            status, body = _request("PROPFIND", self._url(d) + "/", self._headers({"Depth": "1"}))
            if status == 404:
                continue
            if status != 207:
                raise ObjError(f"WebDAV list failed: HTTP {status}")
            here = urllib.parse.unquote(urllib.parse.urlsplit(self._url(d)).path).rstrip("/")
            for resp in ET.fromstring(body).findall("{DAV:}response"):
                href = urllib.parse.unquote(urllib.parse.urlsplit(resp.findtext("{DAV:}href") or "").path).rstrip("/")
                if href == here or not href.startswith(root_path + "/"):
                    continue
                rel = href[len(root_path) + 1:]
                if resp.find(".//{DAV:}collection") is not None:
                    todo.append(f"{prefix}/{rel}")
                else:
                    out.append(rel)
        return out


# ----------------------------------------------------------------------------- rclone
_install_lock = threading.Lock()


def rclone_binary():
    """The system rclone, else the pinned release downloaded into the data folder (SHA-256 verified)."""
    found = shutil.which("rclone")
    if found:
        return found
    own = config.DATA_DIR / "bin" / "rclone"
    with _install_lock:
        if own.is_file():
            return str(own)
        arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(
            platform.machine().lower())
        if not arch or platform.system() != "Linux":
            raise ObjError("install rclone on this machine first (https://rclone.org/install/)")
        name = f"rclone-{RCLONE_VERSION}-linux-{arch}.zip"
        own.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=own.parent) as tmp:
            zpath = Path(tmp) / name
            try:
                with urllib.request.urlopen(f"{RCLONE_BASE}/SHA256SUMS", timeout=TIMEOUT) as r:
                    sums = r.read().decode("utf-8", "replace")
                with urllib.request.urlopen(f"{RCLONE_BASE}/{name}", timeout=TIMEOUT) as r, open(zpath, "wb") as f:
                    shutil.copyfileobj(r, f)
            except OSError as e:
                raise ObjError(f"could not download rclone: {e}") from None
            want = next((ln.split()[0] for ln in sums.splitlines() if ln.split()[1:] == [name]), None)
            digest = hashlib.sha256()
            with open(zpath, "rb") as f:
                for buf in iter(lambda: f.read(CHUNK), b""):
                    digest.update(buf)
            if digest.hexdigest() != want:
                raise ObjError("the rclone download failed its checksum")
            with zipfile.ZipFile(zpath) as z, z.open(f"rclone-{RCLONE_VERSION}-linux-{arch}/rclone") as src, \
                    open(Path(tmp) / "rclone", "wb") as out:
                shutil.copyfileobj(src, out)
            os.chmod(Path(tmp) / "rclone", 0o700)
            os.replace(Path(tmp) / "rclone", own)
    return str(own)


def parse_rclone_config(text):
    """Accept the pasted text of an rclone config (or the same, base64 encoded)."""
    text = (text or "").strip()
    if text and "[" not in text:
        try:
            text = base64.b64decode(text, validate=True).decode("utf-8").strip()
        except ValueError:
            raise ObjError("RCONSOLE_RCLONE_CONFIG is neither an rclone config nor base64 of one") from None
    try:
        configparser.ConfigParser(interpolation=None).read_string(text)
    except configparser.Error:
        raise ObjError("RCONSOLE_RCLONE_CONFIG is not a valid rclone config") from None
    return text


class RcloneDriver(_Driver):
    workers = 2

    def __init__(self):
        self.base = config.RCLONE_REMOTE.rstrip("/")
        self.conf = self._write_config()

    @staticmethod
    def _write_config():
        """Kept as a file because rclone writes refreshed sign-in tokens back into it."""
        if not config.RCLONE_CONFIG_TEXT:
            return None
        text = parse_rclone_config(config.RCLONE_CONFIG_TEXT)
        folder = config.ensure_private_dir(config.DATA_DIR / "rclone")
        folder = config.DATA_DIR / "rclone" if folder is None else Path(folder)
        path, mark = folder / "rclone.conf", folder / "source.sha256"
        digest = hashlib.sha256(text.encode()).hexdigest()
        if not (path.is_file() and mark.is_file() and mark.read_text() == digest):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text + "\n")
            mark.write_text(digest)
        return str(path)

    def _path(self, key):
        return self.base + ("" if self.base.endswith(":") else "/") + key

    def _run(self, args, stdout=subprocess.PIPE):
        env = {k: v for k, v in os.environ.items() if k not in config.SECRET_ENV_VARS}
        if self.conf:
            env["RCLONE_CONFIG"] = self.conf
        cmd = [rclone_binary(), *args, "--retries", "3", "--low-level-retries", "3", "--buffer-size", "0",
               "--transfers", "1", "--checkers", "2"]
        try:
            return subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.PIPE,
                                  timeout=900)
        except subprocess.TimeoutExpired:
            raise ObjError("rclone timed out") from None

    @staticmethod
    def _fail(what, r):
        err = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ObjError(f"rclone {what} failed: {(err[-1] if err else r.returncode)}"[:300])

    def put(self, key, path):
        r = self._run(["copyto", str(path), self._path(key)])
        if r.returncode:
            self._fail("upload", r)

    def fetch(self, key, sink):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "o"
            r = self._run(["copyto", self._path(key), str(dst)])
            if r.returncode in (3, 4) or (r.returncode == 0 and not dst.is_file()):
                return False
            if r.returncode:
                self._fail("download", r)
            with open(dst, "rb") as f:
                for buf in iter(lambda: f.read(CHUNK), b""):
                    sink(buf)
        return True

    def delete(self, key):
        r = self._run(["deletefile", self._path(key)])
        if r.returncode not in (0, 3, 4):
            self._fail("delete", r)

    def list(self, prefix):
        r = self._run(["lsjson", "-R", "--files-only", "--no-modtime", "--no-mimetype", self._path(prefix)])
        if r.returncode in (3, 4):
            return []
        if r.returncode:
            self._fail("list", r)
        return [x["Path"] for x in json.loads(r.stdout or b"[]")]


def driver(kind):
    wrong = problems(kind)
    if wrong:
        raise ObjError("; ".join(wrong))
    if kind == "folder":
        return FolderDriver(config.STORE_DIR)
    return {"s3": S3Driver, "webdav": WebDAVDriver, "rclone": RcloneDriver}[kind]()


def full_key(*parts):
    return "/".join(p.strip("/") for p in (config.STORE_PREFIX, *parts) if p and p.strip("/"))


def selftest(kind):
    """Write, read, list and delete one small object. Returns ``(ok, message)``."""
    try:
        d = driver(kind)
        name, data = f".rconsole-test-{os.urandom(4).hex()}", os.urandom(64)
        folder = full_key("selftest")
        d.put_bytes(f"{folder}/{name}", data)
        try:
            if d.get(f"{folder}/{name}") != data:
                return False, "what was read back differs from what was written"
            if name not in d.list(folder):
                return False, "the written object does not show in the listing"
        finally:
            d.delete(f"{folder}/{name}")
        return True, f"{describe(kind)} works: write, read, list and delete all succeeded"
    except (ObjError, OSError, ET.ParseError, ValueError) as e:
        msg = str(e)
        for s in secrets_in_use():
            msg = msg.replace(s, "***")
        return False, msg
