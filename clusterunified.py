"""Unified cluster mode: every instance behaves as one, the head controls everything.

Two cluster modes exist (see cluster.py for the first):

* ``replicated`` (default, v1.6.0): every node keeps a full local copy and any node serves its own copy.
* ``unified`` (v1.6.1): there is exactly one *front door*, the head.

In unified mode

* **One address space.** A member never answers a page, an API call, a terminal or an app request itself.
  It forwards the request to the head (streamed, pooled keep-alive connection, the real client address
  carried in a signed header) and returns the head's answer unchanged. Open any node's URL, get the head's
  console, with the same login, the same files and the same apps. ``/healthz``, static files, ``/_cluster/*``
  and *public* apps that live on this very node are the only things a member answers itself.
* **Configuration comes from the head only.** Accounts, services, exposures and settings are copied one way,
  head -> members; a member's own copy is overwritten whenever it differs. Nothing a member holds can win.
* **The head places the work.** Services default to ``--node auto`` and are put on the node with the most
  free capacity; the head itself keeps a reserve because it also carries every request. ``cluster run auto``
  and ``cluster shell auto`` do the same for one-off commands and terminals. Free RAM and CPUs of all nodes
  add up (``cluster`` shows the total).

The mode is chosen on the head (``cluster init --unified``, ``RCONSOLE_CLUSTER_MODE=unified`` on the founding
node, or ``cluster mode unified`` later) and is adopted by every member through the heartbeat.
"""
import hashlib
import hmac
import time

import requests
from requests.adapters import HTTPAdapter

import cluster
import config

MODES = ("replicated", "unified")
HEADER = "X-RC-Gw"
SKEW = 60
HEAD_RESERVE_MB = 128          # the head keeps this much free: it carries every request
_HOP = {"host", "connection", "keep-alive", "transfer-encoding", "upgrade", "content-length", "te", "trailer",
        "proxy-authorization", "proxy-authenticate", "accept-encoding", "x-rc-gw"}
_RESP_DROP = {"connection", "keep-alive", "transfer-encoding", "upgrade", "te", "trailer", "content-encoding"}

# Endpoints a member always answers itself (health probes, assets, node-to-node traffic).
LOCAL_ENDPOINTS = {"healthz", "static", "cluster_op", "cluster_pty", "cluster_sso", "ws_terminal"}


# ------------------------------------------------------------------ mode
def mode():
    """``"unified"`` or ``"replicated"``; ``replicated`` outside a cluster."""
    if not cluster.enabled():
        return "replicated"
    m = cluster._load().get("mode") or config.CLUSTER_MODE
    return m if m in MODES else "replicated"


def active():
    return mode() == "unified"


def is_gateway():
    """True on a member of a unified cluster: this node only forwards."""
    return active() and cluster.bootstrapped() and not cluster.am_head()


def set_mode(new):
    """Head only. Returns ``(ok, message)``; members adopt it with the next heartbeat."""
    new = (new or "").strip().lower()
    if new not in MODES:
        return False, "mode must be 'replicated' or 'unified'"
    if not cluster.enabled():
        return False, "this node is not in a cluster"
    if not cluster.am_head():
        return False, f"only the head ({cluster.head_name()}) can change the mode"
    cf = cluster._load()
    with cluster._lock:
        cf["mode"] = new
        cf["mode_v"] = int(cf.get("mode_v") or 0) + 1
        cluster._save()
    cluster.event(f"mode is now {new}")
    cluster._backup_soon()
    for p in cluster.peer_list():
        p.wake.set()
    return True, f"cluster mode is now {new}"


def adopt_mode(m):
    """Called with the head's heartbeat: take over its mode (members never choose it)."""
    new, v = m.get("mode"), int(m.get("mode_v") or 0)
    if new not in MODES:
        return
    cf = cluster._load()
    with cluster._lock:
        if cf.get("mode") != new or int(cf.get("mode_v") or 0) != v:
            cf["mode"], cf["mode_v"] = new, v
            cluster._save()
    if cf.get("mode") == new:
        cluster.event(f"mode is {new} (set by the head)")


# ------------------------------------------------------------------ signed hop header
def _mac():
    return cluster.keys()[1]


def _sig(ts, ip, host, scheme, method, target):
    msg = "\n".join(("gw1", ts, ip, host, scheme, method.upper(), target)).encode("utf-8", "replace")
    return hmac.new(_mac(), msg, hashlib.sha256).hexdigest()


def sign(request_like, ip, host, scheme, method, target):
    ts = str(int(time.time()))
    return f"{ts}|{ip}|{host}|{scheme}|{_sig(ts, ip, host, scheme, method, target)}"


def accept(environ, method, target, value):
    """Head side: verify a forwarded request and make it look like it came straight from the client.
    Returns True when the header was valid (the request then must never be forwarded again)."""
    if not cluster.enabled():
        return False
    try:
        ts, ip, host, scheme, sig = value.split("|", 4)
        if abs(time.time() - int(ts)) > SKEW or scheme not in ("http", "https"):
            return False
        if not hmac.compare_digest(sig, _sig(ts, ip, host, scheme, method, target)):
            return False
    except (ValueError, TypeError):
        return False
    environ["REMOTE_ADDR"] = ip[:64]
    environ["HTTP_HOST"] = host[:255]
    environ["wsgi.url_scheme"] = scheme
    environ["rconsole.gateway"] = True
    return True


# ------------------------------------------------------------------ forwarding (member side)
_sessions = {}


def _session(url):
    s = _sessions.get(url)
    if s is None:
        s = requests.Session()
        ad = HTTPAdapter(pool_connections=2, pool_maxsize=16, max_retries=0)
        s.mount("http://", ad)
        s.mount("https://", ad)
        _sessions[url] = s
    return s


def head_url():
    hp = cluster.get_peer(cluster.head_name())
    return (hp.url if hp else "") or (cluster.roster().get(cluster.head_name()) or {}).get("url", "")


class _Body:
    """File-like with a length, so ``requests`` sends a fixed Content-Length (no chunked upload)."""

    def __init__(self, stream, n):
        self.s, self.n = stream, n

    def __len__(self):
        return self.n

    def read(self, k=-1):
        if self.n <= 0:
            return b""
        k = self.n if k is None or k < 0 else min(k, self.n)
        b = self.s.read(k)
        self.n -= len(b)
        return b


def exempt(request):
    """Does this member answer ``request`` itself?"""
    if request.endpoint in LOCAL_ENDPOINTS:
        return True
    if request.headers.get(HEADER):
        return True                      # already forwarded once: never loop
    try:
        import exposure
        va = request.view_args or {}
        if request.endpoint in ("proxy_named_bare", "proxy_named", "proxy_named_rest"):
            e = exposure.get(va.get("name") or "")
            if e and e.get("public") and (e.get("node") or "") == cluster.my_name():
                return True              # a public app that lives right here: no detour through the head
    except Exception:
        pass
    return False


def _unavailable(why):
    body = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<meta http-equiv=refresh content=5><title>Rconsole</title>"
            "<body style='font:16px system-ui;margin:3rem auto;max-width:30rem;padding:0 1rem'>"
            f"<h2>Rconsole is waking up</h2><p>{why}</p><p>This page retries by itself.</p>")
    return body.encode(), 503, [("Content-Type", "text/html; charset=utf-8"), ("Retry-After", "5"),
                                ("Cache-Control", "no-store")]


def forward(request):
    """Carry ``request`` to the head and return ``(body_iter, status, headers)``."""
    base = head_url()
    hp = cluster.get_peer(cluster.head_name())
    if not base or hp is None or hp.state() == "down":
        return _unavailable("The head node is not reachable right now; a new head is chosen automatically "
                            "if it stays away.")
    target = request.full_path.rstrip("?") if request.query_string else request.path
    scheme = request.headers.get("X-Forwarded-Proto", request.scheme).split(",")[0].strip() or "http"
    scheme = scheme if scheme in ("http", "https") else "http"
    ip = request.remote_addr or ""
    host = request.host
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP}
    headers["Accept-Encoding"] = "identity"
    headers[HEADER] = sign(None, ip, host, scheme, request.method, target)
    clen = request.content_length
    data = _Body(request.stream, clen) if clen else None
    try:
        r = _session(base).request(request.method, base + target, headers=headers, data=data,
                                   allow_redirects=False, stream=True, timeout=(5, 300))
    except requests.RequestException as e:
        return _unavailable(f"Could not reach the head ({type(e).__name__}).")
    heads = []
    hd = r.raw.headers
    seen = set()
    for name in hd.keys():
        low = name.lower()
        if low in seen or low in _RESP_DROP:
            continue
        seen.add(low)
        vals = hd.getlist(name) if hasattr(hd, "getlist") else [hd[name]]
        heads.extend((name, v) for v in vals)
    heads.append(("X-Rconsole-Via", cluster.my_name()))

    def body():
        try:
            for chunk in r.raw.stream(65536, decode_content=False):
                if chunk:
                    yield chunk
        finally:
            r.close()

    return body(), r.status_code, heads


def relay_ws(ws, request):
    """Member side of ``/ws``: connect the browser's websocket to the head's and pass frames both ways."""
    import threading
    from urllib.parse import urlsplit

    import simple_websocket
    base = head_url()
    if not base:
        ws.send("\r\n\x1b[31m[rconsole] the head is not reachable\x1b[0m\r\n")
        return
    u = urlsplit(base)
    target = "/ws" + ("?" + request.query_string.decode("latin-1") if request.query_string else "")
    scheme = request.headers.get("X-Forwarded-Proto", request.scheme).split(",")[0].strip()
    scheme = scheme if scheme in ("http", "https") else "http"
    hdrs = {"Cookie": request.headers.get("Cookie", ""),
            HEADER: sign(None, request.remote_addr or "", request.host, scheme, "GET", target)}
    origin = f"{'https' if u.scheme == 'https' else 'http'}://{request.host}"
    hdrs["Origin"] = origin
    try:
        peer = simple_websocket.Client(f"{'wss' if u.scheme == 'https' else 'ws'}://{u.netloc}{target}", headers=hdrs)
    except Exception as e:
        ws.send(f"\r\n\x1b[31m[rconsole] cannot reach the head: {e}\x1b[0m\r\n")
        return
    done = threading.Event()

    def up():
        try:
            while not done.is_set():
                msg = ws.receive(timeout=0.5)
                if msg is not None:
                    peer.send(msg)
        except Exception:
            pass
        finally:
            done.set()

    threading.Thread(target=up, daemon=True).start()
    try:
        while not done.is_set():
            data = peer.receive(timeout=0.5)
            if data is not None:
                ws.send(data)
    except Exception:
        pass
    finally:
        done.set()
        try:
            peer.close()
        except Exception:
            pass


# ------------------------------------------------------------------ one-way configuration
def pull_due():
    """Member: does the head's copy of any document differ from ours? (digests come with the heartbeat)"""
    hp = cluster.get_peer(cluster.head_name())
    if hp is None or hp.state() != "up" or not hp.dig:
        return False
    return hp.dig != cluster.digests()


def pull(force=False):
    """Member: overwrite local documents with the head's. Returns True when something was replaced."""
    import clusterio
    hp = cluster.get_peer(cluster.head_name())
    if hp is None or hp.state() != "up":
        return False
    if not force and not pull_due():
        return False
    try:
        r = clusterio.call(cluster.keys(), cluster.my_name(), hp.url, "snapshot", {}, timeout=(5, 60))
        r.read_all()
    except (clusterio.PeerError, clusterio.ClusterAuthError) as e:
        cluster.event(f"config pull from {hp.name}: {e}")
        return False
    cluster.mirror(r.meta)
    return True


# ------------------------------------------------------------------ placement
def score(name):
    """Free capacity of a node in MB, scaled by its CPU share; the head pays its reserve."""
    fm = cluster.free_mem(name)
    if fm is None:
        return 0.0
    m = cluster.metrics() if name == cluster.my_name() else (cluster.get_peer(name).metrics or {})
    cpus = float(m.get("cpus") or 1)
    busy = float(m.get("cpu") or 0) / 100.0
    if name == cluster.head_name():
        fm -= HEAD_RESERVE_MB
    return max(fm, 0.0) * (0.5 + min(cpus, 4.0)) * (1.0 - min(busy, 0.9))


def best(need=(), exclude=()):
    """The node a new piece of work should go to (``None`` when no node is up that satisfies ``need``)."""
    need = {t.strip().lower() for t in need if t.strip()}
    cands = []
    for name in cluster.usable_nodes():
        if name in exclude:
            continue
        tags = set(cluster.my_tags() if name == cluster.my_name() else (cluster.get_peer(name).info.get("tags") or []))
        if need <= tags:
            cands.append(name)
    return max(cands, key=lambda n: (score(n), n != cluster.head_name(), n)) if cands else None
