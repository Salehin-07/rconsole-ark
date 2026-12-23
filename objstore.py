"""Object-storage drivers used by repo storage (gitstore.py) and backups (backup.py).

Four drivers, standard library only:

* ``s3``     any S3-compatible service (AWS, Cloudflare R2, Backblaze B2, Wasabi, MinIO, DigitalOcean Spaces,
             Google Cloud Storage with HMAC keys, Tigris, Supabase ...), signed with AWS Signature v4;
* ``webdav`` Nextcloud, ownCloud and any other WebDAV server;
* ``cloud``  Google Drive, Dropbox or OneDrive through their own APIs (see cloudconnect.py for the sign-in);
* ``folder`` a local folder or mounted disk.

A driver has ``put(key, path)``, ``put_bytes``, ``fetch(key, sink) -> bool``, ``get(key)``, ``delete`` and ``list``.
"""
import base64
import datetime
import hashlib
import hmac
import http.client
import io
import json
import os
import shutil
import ssl
import tempfile
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

import config

PROVIDERS = ("s3", "webdav", "cloud", "folder")
LABELS = {"s3": "S3-compatible storage", "webdav": "WebDAV", "cloud": "cloud account", "folder": "folder"}
CHUNK = 1024 * 1024
TIMEOUT = 120
TRIES = 3


class ObjError(Exception):
    pass


def secrets_in_use():
    return [s for s in (config.S3_SECRET_KEY, config.WEBDAV_PASSWORD, config.CLOUD_ACCOUNT, config.GOOGLE_CLIENT_SECRET) if len(s) >= 4]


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
    elif kind == "cloud":
        try:
            parse_account(config.CLOUD_ACCOUNT)
        except ObjError as e:
            out.append(str(e))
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
    if kind == "cloud":
        try:
            return CLOUDS[parse_account(config.CLOUD_ACCOUNT)["service"]]
        except ObjError:
            return "cloud account (not connected)"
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


def _request(method, url, headers, body_path=None, sink=None, data=None, response_headers=None):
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
                conn.request(method, target, body=data, headers=hdrs)
                r = conn.getresponse()
            if response_headers is not None:
                response_headers.update({k.lower(): v for k, v in r.getheaders()})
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


# ----------------------------------------------------------------------------- Google Drive, Dropbox, OneDrive
CLOUDS = {"gdrive": "Google Drive", "dropbox": "Dropbox", "onedrive": "OneDrive"}
TOKEN_URLS = {"gdrive": "https://oauth2.googleapis.com/token", "dropbox": "https://api.dropboxapi.com/oauth2/token",
              "onedrive": "https://login.microsoftonline.com/common/oauth2/v2.0/token"}
_tokens = {}                             # account digest -> (access token, expires at)
_token_lock = threading.Lock()


def parse_account(text):
    """The connected account (RCONSOLE_CLOUD_ACCOUNT): base64 JSON written by the dashboard's Connect button."""
    try:
        data = json.loads(base64.b64decode((text or "").strip(), validate=True))
        if data["service"] in CLOUDS and data["client_id"] and data["refresh_token"]:
            return data
    except (ValueError, KeyError, TypeError):
        pass
    raise ObjError("no cloud account is connected")


def pack_account(data):
    return base64.b64encode(json.dumps(data, separators=(",", ":")).encode()).decode()


class _CloudDriver(_Driver):
    workers = 3

    def __init__(self, account):
        self.account = account
        self.digest = hashlib.sha256(json.dumps(account, sort_keys=True).encode()).hexdigest()

    def _rotated(self):
        """Some providers replace the refresh token as it is used; the newest one is kept beside the data."""
        return config.DATA_DIR / "cloud" / self.digest

    def token(self):
        with _token_lock:
            access, until = _tokens.get(self.digest, ("", 0))
            if until > time.time() + 60:
                return access
            refresh = self.account["refresh_token"]
            if self._rotated().is_file():
                refresh = self._rotated().read_text().strip() or refresh
            form = {"grant_type": "refresh_token", "refresh_token": refresh, "client_id": self.account["client_id"]}
            if self.account.get("client_secret"):
                form["client_secret"] = self.account["client_secret"]
            status, body = _request("POST", TOKEN_URLS[self.account["service"]],
                                    {"Content-Type": "application/x-www-form-urlencoded"},
                                    data=urllib.parse.urlencode(form).encode())
            try:
                got = json.loads(body)
                access = got["access_token"]
            except (ValueError, KeyError):
                raise ObjError("the cloud sign-in is no longer valid; connect the account again") from None
            if got.get("refresh_token") and got["refresh_token"] != refresh:
                self._rotated().parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(self._rotated(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(got["refresh_token"])
            _tokens[self.digest] = (access, time.time() + int(got.get("expires_in") or 3600))
            return access

    def call(self, method, url, what, ok=(200,), headers=None, missing=(), **kw):
        status, body = _request(method, url, lambda: {"Authorization": "Bearer " + self.token(), **(headers or {})}, **kw)
        if status in ok or status in missing:
            return status, body
        raise ObjError(f"{CLOUDS[self.account['service']]} {what} failed: HTTP {status}")


class GDriveDriver(_CloudDriver):
    """One flat folder; each object is a file named after its key (only files Rconsole made are visible to it)."""
    API = "https://www.googleapis.com/drive/v3/files"
    UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
    _ids = {}                            # account digest -> (folder id, {name: file id})

    def _search(self, query):
        out, page = [], ""
        while True:
            q = {"q": query + " and trashed=false", "fields": "nextPageToken,files(id,name)", "pageSize": "1000"}
            if page:
                q["pageToken"] = page
            data = json.loads(self.call("GET", self.API + "?" + urllib.parse.urlencode(q), "listing")[1])
            out += data.get("files", [])
            page = data.get("nextPageToken")
            if not page:
                return out

    def _post_json(self, url, meta, what, **kw):
        return self.call("POST", url, what, headers={"Content-Type": "application/json; charset=UTF-8"},
                         data=json.dumps(meta).encode(), **kw)

    def _folder(self):
        entry = self._ids.get(self.digest)
        if not entry:
            found = self._search("name='Rconsole' and mimeType='application/vnd.google-apps.folder'")
            fid = found[0]["id"] if found else json.loads(self._post_json(
                self.API, {"name": "Rconsole", "mimeType": "application/vnd.google-apps.folder"}, "setup")[1])["id"]
            entry = self._ids[self.digest] = (fid, {})
        return entry

    def _id(self, key, fresh=False):
        folder, names = self._folder()
        if fresh or key not in names:
            safe = key.replace("\\", "\\\\").replace("'", "\\'")
            found = self._search(f"name='{safe}' and '{folder}' in parents")
            if not found:
                names.pop(key, None)
                return None
            names[key] = found[0]["id"]
        return names[key]

    def put(self, key, path):
        folder, names = self._folder()
        fid = self._id(key)
        url = f"{self.UPLOAD}/{fid}?uploadType=resumable" if fid else f"{self.UPLOAD}?uploadType=resumable"
        meta = {} if fid else {"name": key, "parents": [folder]}
        got = {}
        self.call("PATCH" if fid else "POST", url, "upload", headers={"Content-Type": "application/json"},
                  data=json.dumps(meta).encode(), response_headers=got)
        if not got.get("location"):
            raise ObjError("Google Drive gave no upload address")
        _, body = self.call("PUT", got["location"], "upload", ok=(200, 201), body_path=path)
        names[key] = json.loads(body)["id"]

    def fetch(self, key, sink):
        for fresh in (False, True):
            fid = self._id(key, fresh)
            if not fid:
                return False
            status, _ = self.call("GET", f"{self.API}/{fid}?alt=media", "download", missing=(404,), sink=sink)
            if status == 200:
                return True
        return False

    def delete(self, key):
        fid = self._id(key)
        if fid:
            self.call("DELETE", f"{self.API}/{fid}", "delete", ok=(200, 204), missing=(404,))
            self._folder()[1].pop(key, None)

    def list(self, prefix):
        folder, names = self._folder()
        out = []
        for f in self._search(f"'{folder}' in parents"):
            names[f["name"]] = f["id"]
            if f["name"].startswith(prefix + "/"):
                out.append(f["name"][len(prefix) + 1:])
        return out


class DropboxDriver(_CloudDriver):
    API = "https://api.dropboxapi.com/2/files/"
    CONTENT = "https://content.dropboxapi.com/2/files/"

    def _rpc(self, name, arg, what, **kw):
        return self.call("POST", self.API + name, what, headers={"Content-Type": "application/json"},
                         data=json.dumps(arg).encode(), **kw)

    def _content(self, name, arg, what, **kw):
        return self.call("POST", self.CONTENT + name, what,
                         headers={"Dropbox-API-Arg": json.dumps(arg), "Content-Type": "application/octet-stream"}, **kw)

    def put(self, key, path):
        self._content("upload", {"path": "/" + key, "mode": "overwrite", "mute": True}, "upload", body_path=path)

    def fetch(self, key, sink):
        status, body = self._content("download", {"path": "/" + key}, "download", missing=(409,), sink=sink)
        if status == 409 and b"not_found" not in body:
            raise ObjError("Dropbox download failed")
        return status == 200

    def delete(self, key):
        self._rpc("delete_v2", {"path": "/" + key}, "delete", missing=(409,))

    def list(self, prefix):
        status, body = self._rpc("list_folder", {"path": "/" + prefix, "recursive": True}, "listing", missing=(409,))
        out = []
        while status == 200:
            data = json.loads(body)
            out += [e["path_display"][len(prefix) + 2:] for e in data["entries"] if e[".tag"] == "file"]
            if not data.get("has_more"):
                break
            status, body = self._rpc("list_folder/continue", {"cursor": data["cursor"]}, "listing")
        return out


class OneDriveDriver(_CloudDriver):
    ROOT = "https://graph.microsoft.com/v1.0/me/drive/root:/"

    def _url(self, key, tail=""):
        return self.ROOT + urllib.parse.quote(key) + tail

    def put(self, key, path):
        self.call("PUT", self._url(key, ":/content"), "upload", ok=(200, 201),
                  headers={"Content-Type": "application/octet-stream"}, body_path=path)

    def fetch(self, key, sink):
        status, body = self.call("GET", self._url(key), "download", missing=(404,))
        if status == 404:
            return False
        link = json.loads(body).get("@microsoft.graph.downloadUrl")
        if not link or _request("GET", link, {}, sink=sink)[0] != 200:     # pre-signed: no token
            raise ObjError("OneDrive download failed")
        return True

    def delete(self, key):
        self.call("DELETE", self._url(key), "delete", ok=(204,), missing=(404,))

    def list(self, prefix):
        out, todo = [], [(prefix, "")]
        while todo:
            folder, rel = todo.pop()
            url = self._url(folder, ":/children")
            while url:
                status, body = self.call("GET", url, "listing", missing=(404,))
                if status == 404:
                    break
                data = json.loads(body)
                for item in data.get("value", []):
                    if "folder" in item:
                        todo.append((f"{folder}/{item['name']}", f"{rel}{item['name']}/"))
                    else:
                        out.append(rel + item["name"])
                url = data.get("@odata.nextLink")
        return out


def cloud_driver():
    account = parse_account(config.CLOUD_ACCOUNT)
    return {"gdrive": GDriveDriver, "dropbox": DropboxDriver, "onedrive": OneDriveDriver}[account["service"]](account)


def driver(kind):
    wrong = problems(kind)
    if wrong:
        raise ObjError("; ".join(wrong))
    if kind == "folder":
        return FolderDriver(config.STORE_DIR)
    return {"s3": S3Driver, "webdav": WebDAVDriver, "cloud": cloud_driver}[kind]()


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
