"""Cluster transport: how Rconsole nodes talk to each other.

Every node-to-node message is **sealed**: encrypted and authenticated with AES-256-GCM under keys derived
(HKDF-SHA256) from the one shared cluster key, whatever the transport underneath. A node reached over plain
``http://`` (a VPS without a domain) therefore leaks nothing but metadata, and a request signed for one path
cannot be replayed on another.

Wire format
-----------
A request is ``POST /_cluster/<op>`` with these headers::

    X-RC-Node   sender's node name
    X-RC-Ts     unix seconds (must be within ``SKEW_MAX`` of the receiver's clock)
    X-RC-N      24 hex chars: the request's nonce base (also its unique id; each is accepted once)
    X-RC-Sig    HMAC-SHA256 over method, path, node, ts and nonce (lets the receiver drop strangers
                before it reads a single body byte)

The body is a sequence of **frames**: ``4-byte length`` + ``AES-GCM(flag + data)``. The nonce of frame *i*
is the request nonce XOR *i*; the associated data binds direction, path, sender, timestamp and nonce; the
flag byte marks the last frame, so a truncated stream is detected. The first frame is always a JSON object
(the *meta*), the others carry the raw body (file contents, a proxied HTTP body, ...) in pieces of at most
``FRAME`` bytes. A reply uses the same format with its own nonce and ``X-RC-N`` response header.

Nothing here knows about users, files or services; :mod:`cluster` builds those on top.
"""
import base64
import hashlib
import hmac
import json
import os
import struct
import threading
import time

import requests
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from requests.adapters import HTTPAdapter

FRAME = 256 * 1024
SKEW_MAX = 90                 # seconds of clock difference tolerated between nodes
MIN_KEY_LEN = 24
_SALT = b"rconsole-cluster-v1"


class ClusterAuthError(Exception):
    """The peer could not prove it holds the cluster key (or the message was damaged / replayed)."""


class PeerError(Exception):
    """A peer could not be reached or answered with an error."""

    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


# ------------------------------------------------------------------ keys
def check_key(key):
    key = (key or "").strip()
    if len(key) < MIN_KEY_LEN:
        return f"the cluster key must be at least {MIN_KEY_LEN} characters (use `cluster init` to make one)"
    return None


def derive(key):
    """``(enc_key, mac_key, sso_key)`` from the cluster key string."""
    raw = key.strip().encode("utf-8")

    def one(info):
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=_SALT, info=info).derive(raw)
    return one(b"enc"), one(b"mac"), one(b"sso")


def fingerprint(key):
    """A short public identifier of a key (safe to show: it cannot be reversed)."""
    return hashlib.sha256(b"fp|" + derive(key)[1]).hexdigest()[:10]


# ------------------------------------------------------------------ frames
def _nonce(base, i):
    return (int.from_bytes(base, "big") ^ i).to_bytes(12, "big")


def _aad_req(path, node, ts, nonce_hex):
    return f"RQ|{path}|{node}|{ts}|{nonce_hex}".encode()


def _aad_resp(req_nonce_hex, resp_nonce_hex):
    return f"RS|{req_nonce_hex}|{resp_nonce_hex}".encode()


def seal_frames(enc, base, aad, chunks):
    """Yield the sealed frames for ``chunks`` (an iterable of ``bytes``; the first is the meta JSON)."""
    aes = AESGCM(enc)
    i = 0
    prev = None
    for ch in chunks:
        if prev is not None:
            yield _frame(aes, base, aad, i, prev, False)
            i += 1
        prev = ch
    yield _frame(aes, base, aad, i, prev if prev is not None else b"", True)


def _frame(aes, base, aad, i, data, final):
    ct = aes.encrypt(_nonce(base, i), (b"\x01" if final else b"\x00") + data, aad)
    return struct.pack(">I", len(ct)) + ct


def _read_exact(read, n):
    buf = bytearray()
    while len(buf) < n:
        part = read(n - len(buf))
        if not part:
            raise ClusterAuthError("stream ended early")
        buf += part
    return bytes(buf)


def open_frames(enc, base, aad, read):
    """Yield the plaintext of every frame read through ``read(n)``; raises on damage or truncation."""
    aes = AESGCM(enc)
    i = 0
    while True:
        hdr = read(4)
        if not hdr:
            raise ClusterAuthError("stream ended before its last frame")
        if len(hdr) < 4:
            hdr += _read_exact(read, 4 - len(hdr))
        (n,) = struct.unpack(">I", hdr)
        if n < 17 or n > FRAME + 4096:
            raise ClusterAuthError("bad frame size")
        ct = _read_exact(read, n)
        try:
            pt = aes.decrypt(_nonce(base, i), ct, aad)
        except InvalidTag as e:
            raise ClusterAuthError("message failed authentication") from e
        i += 1
        yield pt[1:]
        if pt[0] == 1:
            return


def chunked(data, size=FRAME):
    for i in range(0, len(data), size):
        yield data[i:i + size]


# ------------------------------------------------------------------ headers / replay guard
def sign(mac, method, path, node, ts, nonce_hex):
    return hmac.new(mac, f"{method}\n{path}\n{node}\n{ts}\n{nonce_hex}".encode(), hashlib.sha256).hexdigest()


class ReplayGuard:
    """Remembers request nonces for as long as their timestamp would still be accepted."""

    def __init__(self):
        self._seen = {}
        self._lock = threading.Lock()

    def check(self, nonce_hex, ts):
        now = time.time()
        with self._lock:
            if len(self._seen) > 4096:
                self._seen = {k: v for k, v in self._seen.items() if v > now}
            if nonce_hex in self._seen:
                return False
            self._seen[nonce_hex] = now + SKEW_MAX * 2 + 5
        return True


GUARD = ReplayGuard()


def verify_request(keys, method, path, headers):
    """Check the headers of an incoming request. Returns ``(node, nonce_hex, ts)`` or raises."""
    node = headers.get("X-RC-Node", "")
    ts = headers.get("X-RC-Ts", "")
    nh = headers.get("X-RC-N", "")
    sig = headers.get("X-RC-Sig", "")
    if not (node and ts and nh and sig) or len(nh) != 24:
        raise ClusterAuthError("missing authentication headers")
    try:
        tsv = int(ts)
        bytes.fromhex(nh)
    except ValueError as e:
        raise ClusterAuthError("malformed headers") from e
    if abs(time.time() - tsv) > SKEW_MAX:
        raise ClusterAuthError("clock difference too large (check NTP on both machines)")
    if not hmac.compare_digest(sig, sign(keys[1], method, path, node, ts, nh)):
        raise ClusterAuthError("bad signature (is the cluster key the same on both nodes?)")
    if not GUARD.check(nh, tsv):
        raise ClusterAuthError("replayed request")
    return node, nh, tsv


# ------------------------------------------------------------------ client
_sessions = {}
_slock = threading.Lock()


def session(url):
    """One pooled keep-alive session per peer (connection reuse is what keeps node-to-node latency low)."""
    with _slock:
        s = _sessions.get(url)
        if s is None:
            s = requests.Session()
            ad = HTTPAdapter(pool_connections=2, pool_maxsize=8, max_retries=0)
            s.mount("http://", ad)
            s.mount("https://", ad)
            s.headers["User-Agent"] = "rconsole-cluster"
            _sessions[url] = s
        return s


def drop_session(url):
    with _slock:
        s = _sessions.pop(url, None)
    if s:
        try:
            s.close()
        except Exception:
            pass


class Reply:
    """A peer's answer: ``meta`` (dict) and ``body()`` (iterator of ``bytes``; consume it or ``close()``)."""

    def __init__(self, meta, frames, resp):
        self.meta, self._frames, self._resp = meta, frames, resp

    def body(self):
        try:
            yield from self._frames
        finally:
            self.close()

    def read_all(self):
        return b"".join(self.body())

    def close(self):
        try:
            self._resp.close()
        except Exception:
            pass


def call(keys, me, url, op, meta=None, body=None, timeout=(3.05, 20)):
    """Send one sealed request to ``url`` and return a :class:`Reply`.

    ``body`` is an iterable of ``bytes`` (streamed with chunked transfer) or ``None``.
    Raises :class:`PeerError` for anything that goes wrong, :class:`ClusterAuthError` for a bad reply."""
    path = f"/_cluster/{op}"
    ts = str(int(time.time()))
    base = os.urandom(12)
    nh = base.hex()
    first = json.dumps(meta or {}, separators=(",", ":")).encode()
    frames = seal_frames(keys[0], base, _aad_req(path, me, ts, nh), [first] if body is None else _chain(first, body))
    data = b"".join(frames) if body is None else frames
    headers = {"X-RC-Node": me, "X-RC-Ts": ts, "X-RC-N": nh, "X-RC-Sig": sign(keys[1], "POST", path, me, ts, nh),
               "Content-Type": "application/octet-stream"}
    try:
        r = session(url).post(url + path, data=data, headers=headers, timeout=timeout, stream=True)
    except requests.RequestException as e:
        raise PeerError(f"{url}: {type(e).__name__}: {str(e)[:120]}") from e
    if r.status_code != 200:
        msg = ""
        try:
            j = r.json() or {}
            msg = j.get("error", "")
            if j.get("fp"):
                msg += f" [key fingerprint of that cluster: {j['fp']}]"
        except ValueError:
            pass
        r.close()
        raise PeerError(f"{url}: HTTP {r.status_code} {msg}".strip(), r.status_code)
    rn = r.headers.get("X-RC-N", "")
    if len(rn) != 24:
        r.close()
        raise PeerError(f"{url}: not a cluster node (is this the right address?)")
    gen = open_frames(keys[0], bytes.fromhex(rn), _aad_resp(nh, rn), r.raw.read)
    try:
        meta_out = json.loads(next(gen))
    except (StopIteration, ValueError) as e:
        r.close()
        raise ClusterAuthError("empty reply") from e
    except ClusterAuthError:
        r.close()
        raise
    return Reply(meta_out, gen, r)


def _chain(first, rest):
    yield first
    yield from rest


# ------------------------------------------------------------------ server side
def seal_reply(keys, req_nonce_hex, meta, body=None):
    """``(response_nonce_hex, frame_generator)`` for a reply to the request ``req_nonce_hex``."""
    base = os.urandom(12)
    rn = base.hex()
    first = json.dumps(meta, separators=(",", ":")).encode()
    gen = seal_frames(keys[0], base, _aad_resp(req_nonce_hex, rn), [first] if body is None else _chain(first, body))
    return rn, gen


def open_request(keys, path, node, nonce_hex, ts, read):
    """Generator over a request's frames: the first item is the meta (parsed), the rest raw body chunks."""
    frames = open_frames(keys[0], bytes.fromhex(nonce_hex), _aad_req(path, node, str(ts), nonce_hex), read)
    return frames


# ------------------------------------------------------------------ SSO / one-time tokens
def make_token(keys, payload, ttl=60):
    """A short-lived sealed token (used to hop between nodes without logging in again)."""
    body = json.dumps({**payload, "exp": int(time.time()) + ttl}).encode()
    nonce = os.urandom(12)
    ct = AESGCM(keys[2]).encrypt(nonce, body, b"sso")
    return base64.urlsafe_b64encode(nonce + ct).decode().rstrip("=")


_used_tokens = ReplayGuard()


def read_token(keys, token):
    """The payload of a token made by :func:`make_token`, or ``None`` (bad, expired or already used)."""
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        body = AESGCM(keys[2]).decrypt(raw[:12], raw[12:], b"sso")
        data = json.loads(body)
    except Exception:
        return None
    if data.get("exp", 0) < time.time():
        return None
    if not _used_tokens.check(raw[:12].hex(), int(time.time())):
        return None
    return data
