"""Cluster: join several Rconsole instances (Render accounts, VPSes, ...) into one.

What it is
----------
Every node keeps a **full local copy** of everything a user can see (accounts, services, exposed apps,
settings and, through :mod:`clusterfs`, files) and keeps the copies in step in the background. Opening *any*
node therefore shows the same thing. Nothing a user does waits for another node: reads and writes are local,
replication happens after the fact. That is the whole latency story: **the request path never leaves the
node you are on.** Only things you explicitly aim at another node (``cluster run``, ``cluster shell``, an app
that lives on another node) cost one hop, over a pooled keep-alive connection.

Roles
-----
One node is the **head**: it owns the roster (who is in the cluster), answers ``join`` and decides where
``--node auto`` services go and where they move when a node dies. It is not in any data path. The others are
**members**. If the head disappears and a majority of the roster agrees, the best remaining node (highest
priority, then always-on, then name) promotes itself under a higher *epoch*; ``cluster promote`` does it by
hand (the only way in a two-node cluster, where no majority can exist).

Replication
-----------
Documents (``users``, ``services``, ``exposed``, ``settings``) are maps; each key carries a hybrid-logical-clock
stamp. A change made on one node is pushed to the others within about a second; a periodic digest exchange
(``anti-entropy``) repairs anything a node missed while it was asleep or redeploying. The newest stamp wins
per key, deletions are tombstones. A node that has lost its disk (every Render free redeploy) comes back
*empty*, so it **mirrors** a peer instead of pushing its blank defaults.

Security: everything is sealed with the cluster key (see :mod:`clusterio`). Anyone holding the key is a
full administrator of every node; guard it like a root password.
"""
import copy
import hashlib
import json
import os
import re
import secrets
import socket
import threading
import time

import clusterio
import config
from version import __version__

PROTO = 1
HB_INTERVAL = 5
FAIL_AFTER = 20            # seconds without a heartbeat: the node is "suspect"
DOWN_AFTER = 60            # ... and "down" (failover starts here)
HEAD_GRACE = 30            # extra seconds the head waits after DOWN_AFTER before moving a service
ELECT_GRACE = 10           # extra seconds a member waits after FAIL_AFTER before an election
MAX_NODES = 8
TOMBSTONE_TTL = 30 * 86400
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,23}\Z")

FILE = config.DATA_DIR / "cluster.json"
DIR = config.DATA_DIR / "cluster"
META_FILE = DIR / "meta.json"

_lock = threading.RLock()          # roster, peers, persisted identity
_dlock = threading.RLock()         # document scan / apply (serialises the two)
_cf = {}                           # persisted state (cluster.json)
_loaded = False
_peers = {}                        # name -> Peer
_meta = {"docs": {}}               # doc -> key -> [stamp, hash, deleted]
_sigs = {}
_hlc = [0, 0]
_threads = []
_stop = threading.Event()
_started = False
_dirty = False
_started_at = time.time()
_events = []                       # recent cluster events for `cluster status` / the dashboard
_keys_cache = (None, None)
_DEL = object()
OPS = {}


class OpError(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def event(text):
    with _lock:
        _events.append((int(time.time()), text))
        del _events[:-60]


# ------------------------------------------------------------------ persisted identity
def _load():
    global _loaded, _cf
    with _lock:
        if _loaded:
            return _cf
        try:
            _cf = json.loads(FILE.read_text(encoding="utf-8"))
            if not isinstance(_cf, dict):
                _cf = {}
        except (OSError, ValueError):
            _cf = {}
        try:
            m = json.loads(META_FILE.read_text(encoding="utf-8"))
            if isinstance(m, dict) and isinstance(m.get("docs"), dict):
                _meta.update(m)
        except (OSError, ValueError):
            pass
        _loaded = True
        return _cf


def reload():
    """Forget what was read from disk (tests, and after the files were replaced)."""
    global _loaded
    with _lock:
        _loaded = False
        _cf.clear()
        _meta["docs"].clear()
    return _load()


def _save():
    with _lock:
        config.ensure_private_dir(config.DATA_DIR)
        tmp = FILE.with_name(f".cluster.{secrets.token_hex(4)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(_cf, f, indent=1)
        os.replace(tmp, FILE)


def _save_meta(force=False):
    global _dirty
    if not (_dirty or force):
        return
    with _lock:
        _dirty = False
        config.ensure_private_dir(DIR)
        tmp = META_FILE.with_name(f".meta.{secrets.token_hex(4)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(_meta, f, separators=(",", ":"))
        os.replace(tmp, META_FILE)


def key():
    """The cluster key. The environment / dashboard setting wins over the file ``cluster init`` wrote, except for
    a key typed into ``cluster join`` / ``cluster init``: that one is pinned for as long as the environment still
    holds the value it held then (change the environment and the environment wins again)."""
    cf = _load()
    if cf.get("key_pin") and cf.get("key") and (config.CLUSTER_KEY or "") == cf.get("pin_env", ""):
        return cf["key"].strip()
    return (config.CLUSTER_KEY or cf.get("key") or "").strip()


def _pin_key(cf, k):
    """Remember that ``k`` was given explicitly (call under ``_lock``)."""
    cf["key"] = k.strip()
    if config.CLUSTER_KEY and config.CLUSTER_KEY.strip() != k.strip():
        cf["key_pin"], cf["pin_env"] = True, config.CLUSTER_KEY
    else:
        cf.pop("key_pin", None)
        cf.pop("pin_env", None)


def enabled():
    """In a cluster? (A key is set and this node has not left or been removed: ``cluster join`` / ``init`` re-enable it.)"""
    return bool(key()) and clusterio.check_key(key()) is None and not _load().get("left")


def keys():
    global _keys_cache
    k = key()
    if _keys_cache[0] != k:
        _keys_cache = (k, clusterio.derive(k))
    return _keys_cache[1]


def _sanitize(name):
    n = re.sub(r"[^a-z0-9-]+", "-", (name or "").lower()).strip("-")[:24].strip("-")
    return n if NAME_RE.match(n or "") else ""


def my_name():
    cf = _load()
    name = _sanitize(config.CLUSTER_NAME) or _sanitize(cf.get("name"))
    if not name:
        env = os.environ
        name = (_sanitize(env.get("RENDER_SERVICE_NAME")) or _sanitize(env.get("FLY_APP_NAME"))
                or _sanitize(socket.gethostname()) or "node-" + secrets.token_hex(2))
        with _lock:
            cf["name"] = name
            _save()
    return name


def my_id():
    cf = _load()
    with _lock:
        if not cf.get("id"):
            cf["id"] = secrets.token_hex(6)
            _save()
    return cf["id"]


def my_url():
    return (config.CLUSTER_URL or config.PUBLIC_URL or "").strip().rstrip("/")


def my_tags():
    """What this node is, as tags services can ask for with ``--need``. Auto-detected, adjustable with
    ``RCONSOLE_CLUSTER_TAGS`` (``name`` adds, ``-name`` removes)."""
    plat = config.PLATFORM
    if plat == "render":
        tags = {"render", "ephemeral", "sleeps"}
    elif plat:
        tags = {plat, "ephemeral"}
    else:
        tags = {"vps", "persistent", "always-on"}
    for t in (config.CLUSTER_TAGS or "").split(","):
        t = t.strip().lower()
        if t.startswith("-"):
            tags.discard(t[1:])
        elif re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,23}", t):
            tags.add(t)
    return sorted(tags)


def my_priority():
    if config.CLUSTER_PRIORITY is not None:
        return config.CLUSTER_PRIORITY
    return 100 if "always-on" in my_tags() else 50


def me():
    return {"name": my_name(), "id": my_id(), "url": my_url(), "tags": my_tags(), "priority": my_priority(),
            "version": __version__, "proto": PROTO, "platform": config.PLATFORM or "self-hosted"}


# ------------------------------------------------------------------ clocks and stamps
def _tick():
    now = int(time.time() * 1000)
    with _lock:
        if now > _hlc[0]:
            _hlc[0], _hlc[1] = now, 0
        else:
            _hlc[1] += 1
        return [_hlc[0], _hlc[1], my_name()]


def _observe(stamp):
    try:
        w, c = int(stamp[0]), int(stamp[1])
    except (TypeError, ValueError, IndexError):
        return
    with _lock:
        if (w, c) > (_hlc[0], _hlc[1]) and w < int(time.time() * 1000) + 86400_000:
            _hlc[0], _hlc[1] = w, c


def _newer(a, b):
    """Is stamp ``a`` strictly newer than ``b``?"""
    return list(a) > list(b)


def _h(value):
    return hashlib.sha1(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


# ------------------------------------------------------------------ replicated documents
NODE_LOCAL_SETTINGS = frozenset({
    "PORT", "RCONSOLE_THREADS", "RCONSOLE_LOG_LEVEL", "RCONSOLE_TRUST_PROXY", "RCONSOLE_COOKIE_SECURE",
    "RCONSOLE_ALLOWED_ORIGINS", "RCONSOLE_PUBLIC_URL", "RCONSOLE_HOST_HOME", "RCONSOLE_KEEPALIVE",
    "RCONSOLE_KEEPALIVE_INTERVAL", "RCONSOLE_KEEPALIVE_EXTRA", "RCONSOLE_METRICS_INTERVAL", "RCONSOLE_VM_PROOT",
    "RCONSOLE_VM_ROOTFS_URL", "RCONSOLE_VM_ROOTFS_SHA256", "RCONSOLE_BACKUP_DIR", "RCONSOLE_STORAGE",
    "RCONSOLE_UPDATE_API",
})


def _settings_replicable(env):
    return env not in NODE_LOCAL_SETTINGS and not env.startswith("RCONSOLE_CLUSTER_")


class _UsersDoc:
    name = "users"

    def sig(self):
        import auth
        return auth._sig()

    def read(self):
        import auth
        with auth._USERS_LOCK:
            try:
                return copy.deepcopy(auth._read_cached())
            except auth.UserStoreError:
                return {}

    def write(self, changes):
        import auth
        with auth._USERS_LOCK:
            users = auth._load()
            _apply_changes(users, changes)
            auth._save(users)

    def valid(self, key_, value):
        return isinstance(value, dict) and isinstance(value.get("password"), str) and auth_name_ok(key_)


def auth_name_ok(name):
    import auth
    return auth._valid_username(name)


class _FileDoc:
    """A JSON-object file owned by a module with ``_lock``, ``_read()`` and ``_save()`` (services, exposures)."""

    def __init__(self, name, module):
        self.name, self._module = name, module

    def _m(self):
        import importlib
        return importlib.import_module(self._module)

    def sig(self):
        return self._m()._sig()

    def read(self):
        m = self._m()
        with m._lock:
            return copy.deepcopy(m._read())

    def write(self, changes):
        m = self._m()
        with m._lock:
            data = copy.deepcopy(m._read())
            _apply_changes(data, changes)
            m._save(data)
            rt = getattr(m, "_rt", None)
            if isinstance(rt, dict):
                for k in changes:
                    rt.pop(k, None)

    def valid(self, key_, value):
        return isinstance(value, dict) and isinstance(key_, str) and len(key_) <= 64


class _SettingsDoc:
    name = "settings"

    def sig(self):
        import settingsfile
        try:
            st = os.stat(settingsfile.path(config.DATA_DIR))
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def read(self):
        import settingsfile
        return {k: v for k, v in settingsfile.load(config.DATA_DIR).items() if _settings_replicable(k)}

    def write(self, changes):
        import settings
        for k, v in changes.items():
            if k in settings.BY_ENV:
                settings.set_values({k: None if v is _DEL else v}, actor="cluster")

    def valid(self, key_, value):
        import settings
        return isinstance(value, str) and key_ in settings.BY_ENV and _settings_replicable(key_)


def _apply_changes(data, changes):
    for k, v in changes.items():
        if v is _DEL:
            data.pop(k, None)
        else:
            data[k] = v


DOCS = {d.name: d for d in (_UsersDoc(), _FileDoc("services", "services"), _FileDoc("exposed", "exposure"),
                            _SettingsDoc())}


def _doc_meta(name):
    return _meta["docs"].setdefault(name, {})


def digests():
    out = {}
    with _lock:
        for name in DOCS:
            m = _meta["docs"].get(name, {})
            items = sorted((k, e[0], e[2]) for k, e in m.items())
            out[name] = hashlib.sha1(json.dumps(items).encode()).hexdigest()[:12]
    return out


def baseline(origin_now=False):
    """Record the current contents of every document as already known (stamped ``0``, or *now* for the
    node that founds a cluster) so existing data is not mistaken for a fresh edit."""
    with _dlock:
        for name, d in DOCS.items():
            cur = d.read()
            m = _doc_meta(name)
            for k, v in cur.items():
                if k not in m:
                    m[k] = [_tick() if origin_now else [0, 0, my_name()], _h(v), 0]
            _sigs[name] = d.sig()
    global _dirty
    _dirty = True


def scan_docs():
    """Find local edits since the last look and return them as push entries (also stamps them)."""
    global _dirty
    out = []
    with _dlock:
        for name, d in DOCS.items():
            sig = d.sig()
            if sig == _sigs.get(name) and sig is not None:
                continue
            cur = d.read()
            m = _doc_meta(name)
            for k, v in cur.items():
                e = m.get(k)
                h = _h(v)
                if e is None or e[1] != h or e[2]:
                    st = _tick()
                    m[k] = [st, h, 0]
                    out.append([name, k, st, 0, v])
            for k, e in list(m.items()):
                if not e[2] and k not in cur:
                    st = _tick()
                    m[k] = [st, e[1], 1]
                    out.append([name, k, st, 1, None])
            now_ms = time.time() * 1000
            for k, e in list(m.items()):
                if e[2] and now_ms - e[0][0] > TOMBSTONE_TTL * 1000:
                    del m[k]
            _sigs[name] = d.sig()
    if out:
        _dirty = True
    return out


def apply_docs(entries):
    """Apply entries from a peer. Returns how many changed this node."""
    global _dirty
    n = 0
    by = {}
    for e in entries or []:
        try:
            name, k, st, dele, val = e
        except (TypeError, ValueError):
            continue
        if name in DOCS and isinstance(st, list) and len(st) == 3:
            by.setdefault(name, []).append((k, st, dele, val))
    with _dlock:
        for name, ents in by.items():
            d, m = DOCS[name], _doc_meta(name)
            changes = {}
            for k, st, dele, val in ents:
                _observe(st)
                cur = m.get(k)
                if cur is not None and not _newer(st, cur[0]):
                    continue
                if dele:
                    m[k] = [st, cur[1] if cur else "", 1]
                    changes[k] = _DEL
                elif d.valid(k, val):
                    m[k] = [st, _h(val), 0]
                    changes[k] = val
            if changes:
                try:
                    d.write(changes)
                except Exception as e:           # a refused write must not poison the stream
                    event(f"could not apply {name}: {type(e).__name__}: {e}")
                    for k in changes:
                        m.pop(k, None)
                    continue
                n += len(changes)
                _sigs[name] = d.sig()
        if n:
            _dirty = True
    return n


def mirror(snap):
    """Make the local documents equal to a peer's snapshot (used by a node that is new or lost its disk)."""
    global _dirty
    with _dlock:
        for name, d in DOCS.items():
            sd = (snap.get("docs") or {}).get(name)
            if not sd:
                continue
            values, meta = sd.get("values") or {}, sd.get("meta") or {}
            cur = d.read()
            changes = {k: _DEL for k in cur if k not in values}
            for k, v in values.items():
                if d.valid(k, v) and cur.get(k) != v:
                    changes[k] = v
            if changes:
                d.write(changes)
            _meta["docs"][name] = {k: e for k, e in meta.items() if isinstance(e, list) and len(e) == 3}
            for e in _meta["docs"][name].values():
                _observe(e[0])
            _sigs[name] = d.sig()
        _dirty = True


def snapshot():
    docs = {}
    with _dlock:
        for name, d in DOCS.items():
            cur = d.read()
            m = _doc_meta(name)
            docs[name] = {"values": cur, "meta": {k: e for k, e in m.items()}}
    import auth
    return {"docs": docs, "pepper": auth.PEPPER}


def adopt_pepper(pepper):
    """Password hashes are peppered; every node must use the same pepper or replicated accounts cannot log in."""
    import auth
    if not pepper or pepper == auth.PEPPER:
        return None
    if os.environ.get("RCONSOLE_PEPPER"):
        return ("RCONSOLE_PEPPER is set on this node and differs from the cluster's: unset it, or give every "
                "node the same value")
    config.ensure_private_dir(config.DATA_DIR)
    p = config.DATA_DIR / "pepper.key"
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(pepper)
    auth.PEPPER = pepper
    return None


# ------------------------------------------------------------------ peers
class Peer:
    def __init__(self, name, info):
        self.name, self.info = name, dict(info)
        self.last_seen = 0.0            # monotonic
        self.last_wall = 0
        self.rtt = None
        self.skew = None
        self.metrics = {}
        self.head_ok = None
        self.fails = 0
        self.err = ""
        self.dig = {}
        self.fsd = None
        self.out_docs = {}
        self.out_fs = {}
        self.wake = threading.Event()
        self.stop = False
        self.thread = None
        self.last_sync = 0.0
        self.version = info.get("version", "")
        self.fresh = False

    @property
    def url(self):
        return self.info.get("url", "")

    def age(self):
        return time.monotonic() - self.last_seen if self.last_seen else 1e9

    def state(self):
        a = self.age()
        return "up" if a < FAIL_AFTER else ("suspect" if a < DOWN_AFTER else "down")


def roster():
    with _lock:
        return copy.deepcopy(_load().get("roster") or {})


def head_name():
    return _load().get("head") or ""


def am_head():
    return head_name() == my_name()


def epoch():
    return int(_load().get("epoch") or 0)


def peer_list():
    with _lock:
        return list(_peers.values())


def get_peer(name):
    with _lock:
        return _peers.get(name)


def _sync_peers():
    """Make the live peer objects match the roster (start workers for new nodes, stop removed ones)."""
    r = roster()
    mine = my_name()
    with _lock:
        for name, info in r.items():
            if name == mine:
                continue
            p = _peers.get(name)
            if p is None or (p.info.get("id") != info.get("id")):
                if p:
                    p.stop = True
                    p.wake.set()
                p = _peers[name] = Peer(name, info)
                if _started:
                    _start_worker(p)
            else:
                p.info.update(info)
        for name in list(_peers):
            if name not in r:
                _peers[name].stop = True
                _peers[name].wake.set()
                del _peers[name]


def _start_worker(p):
    t = threading.Thread(target=_worker, args=(p,), name=f"cluster-peer-{p.name}", daemon=True)
    p.thread = t
    t.start()


def _queue(entries, fs_entries=None):
    with _lock:
        for p in _peers.values():
            for e in entries:
                p.out_docs[(e[0], e[1])] = e
            for e in fs_entries or ():
                p.out_fs[e[0]] = e
            if entries or fs_entries:
                p.wake.set()


def metrics():
    try:
        import dashboard
        s = dashboard.latest()
        cpus = dashboard._cgroup_cpus()
    except Exception:
        s, cpus = {}, float(os.cpu_count() or 1)
    try:
        import services
        svc = sum(1 for x in services.list_all() if _svc_node(x) == my_name())
    except Exception:
        svc = 0
    return {"cpu": s.get("cpu"), "mem": s.get("mem"), "mem_total": s.get("mem_total"), "disk": s.get("disk"),
            "disk_total": s.get("disk_total"), "load": s.get("load"), "cpus": round(cpus, 2),
            "procs": s.get("procs"), "svc": svc, "terms": s.get("terms"), "up": int(time.time() - _started_at)}


def _svc_node(svc):
    return svc.get("node") or my_name()


def _hb_meta():
    head_age = None
    if not am_head():
        hp = get_peer(head_name())
        head_age = hp.age() if hp else 1e9
    fsd = None
    try:
        import clusterfs
        fsd = clusterfs.digest()
    except Exception:
        pass
    meta = {"me": me(), "epoch": epoch(), "head": head_name(), "dig": digests(), "fsd": fsd, "m": metrics(),
            "t": time.time(), "head_ok": head_age is None or head_age < FAIL_AFTER + ELECT_GRACE,
            "rv": int(_load().get("roster_v") or 0), "fresh": not bootstrapped()}
    if am_head():
        meta["roster"] = roster()
        meta["mode"] = _load().get("mode") or config.CLUSTER_MODE
        meta["mode_v"] = int(_load().get("mode_v") or 0)
        meta["bkh"] = _backup_hash()
    return meta


def bootstrapped():
    return bool(_load().get("bootstrapped"))


def _send_hb(p):
    t0 = time.monotonic()
    r = clusterio.call(keys(), my_name(), p.url, "hb", _hb_meta(), timeout=(3.05, 25))
    r.read_all()
    rtt = (time.monotonic() - t0) * 1000
    m = r.meta
    p.rtt = rtt if p.rtt is None else p.rtt * 0.7 + rtt * 0.3
    _note_peer(p, m, rtt)
    return m


def _note_peer(p, m, rtt=None):
    p.last_seen = time.monotonic()
    p.last_wall = int(time.time())
    p.fails, p.err = 0, ""
    p.metrics = m.get("m") or {}
    p.head_ok = m.get("head_ok")
    p.dig = m.get("dig") or {}
    p.fsd = m.get("fsd")
    p.fresh = bool(m.get("fresh"))
    info = m.get("me") or {}
    if info:
        p.info.update({k: info[k] for k in ("url", "tags", "priority", "version") if k in info})
        p.version = info.get("version", p.version)
    if m.get("t"):
        p.skew = round(float(m["t"]) - time.time() + ((rtt or 0) / 2000), 2)
    _merge_head(m)
    if p.name == head_name() and m.get("mode") and not am_head():
        import clusterunified
        clusterunified.adopt_mode(m)


def _merge_head(m):
    """Adopt a higher epoch (a newer head) and, from the head, a newer roster."""
    cf = _load()
    try:
        ep, hd = int(m.get("epoch") or 0), m.get("head") or ""
    except (TypeError, ValueError):
        return
    changed = False
    with _lock:
        mine, mh = int(cf.get("epoch") or 0), cf.get("head") or ""
        if ep > mine or (ep == mine and hd and mh and hd < mh):
            if hd and hd != mh:
                event(f"head is now {hd} (epoch {ep})")
            cf["epoch"], cf["head"] = ep, hd
            changed = True
        if m.get("roster") and (m.get("head") == cf.get("head")) and int(m.get("rv") or 0) > int(cf.get("roster_v") or 0):
            cf["roster"] = m["roster"]
            cf["roster_v"] = int(m["rv"])
            changed = True
        if changed:
            _save()
    if changed:
        _sync_peers()


def _send_push(p):
    with _lock:
        docs = list(p.out_docs.values())[:100]
        fs = list(p.out_fs.values())[:400]
    if not docs and not fs:
        return
    r = clusterio.call(keys(), my_name(), p.url, "push", {"docs": docs, "fs": fs}, timeout=(3.05, 25))
    r.read_all()
    with _lock:
        for e in docs:
            if p.out_docs.get((e[0], e[1])) is e:
                del p.out_docs[(e[0], e[1])]
        for e in fs:
            if p.out_fs.get(e[0]) is e:
                del p.out_fs[e[0]]
    if r.meta.get("fresh"):
        p.fresh = True


def _uni_head():
    import clusterunified
    return clusterunified.active() and am_head()


def _uni_gateway():
    import clusterunified
    return clusterunified.is_gateway()


def _sync_docs(p):
    """Digest mismatch: swap ``key -> stamp`` indexes, take what the peer has newer, send what we have newer.
    (Unified mode: the head never takes documents from a member.)"""
    idx = {}
    with _lock:
        for name in DOCS:
            idx[name] = {k: e[0] for k, e in _meta["docs"].get(name, {}).items()}
    r = clusterio.call(keys(), my_name(), p.url, "sync", {"idx": idx}, timeout=(3.05, 30))
    r.read_all()
    if not _uni_head():
        apply_docs(r.meta.get("newer"))
    want = r.meta.get("want") or []
    if want:
        out = []
        with _lock:
            for name, k in want:
                e = _meta["docs"].get(name, {}).get(k)
                if e is None:
                    continue
                val = None
                if not e[2]:
                    cur = DOCS[name].read()
                    if k not in cur:
                        continue
                    val = cur[k]
                out.append([name, k, e[0], e[2], val])
        for i in range(0, len(out), 80):
            r2 = clusterio.call(keys(), my_name(), p.url, "push", {"docs": out[i:i + 80], "fs": []})
            r2.read_all()


def _worker(p):
    nxt = 0.0
    while not p.stop and not _stop.is_set():
        p.wake.wait(1.0)
        p.wake.clear()
        if p.stop or _stop.is_set():
            break
        if not bootstrapped() or not p.url:
            continue
        now = time.monotonic()
        try:
            if _uni_gateway():
                p.out_docs.clear()
            if (p.out_docs or p.out_fs) and not getattr(p, "fresh", False):
                _send_push(p)
            if now >= nxt:
                nxt = now + (HB_INTERVAL if p.fails == 0 else min(30, HB_INTERVAL * (1 + p.fails)))
                m = _send_hb(p)
                if (p.name == head_name() and not am_head() and not _own_backup()
                        and m.get("bkh", "") != (_load().get("bk_hash") or "")):
                    _pull_backup(p)
                if bootstrapped() and not getattr(p, "fresh", False):
                    mine = digests()
                    if any(m.get("dig", {}).get(n) != mine.get(n) for n in DOCS) and now - p.last_sync > 4:
                        p.last_sync = now
                        if _uni_gateway():
                            if p.name == head_name():
                                import clusterunified
                                clusterunified.pull(force=True)
                        else:
                            _sync_docs(p)
                    try:
                        import clusterfs
                        clusterfs.after_heartbeat(p, m)
                    except Exception as e:
                        event(f"file sync with {p.name}: {type(e).__name__}: {e}")
        except clusterio.ClusterAuthError as e:
            p.fails += 1
            p.err = f"auth: {e}"
        except clusterio.PeerError as e:
            p.fails += 1
            p.err = str(e)[:160]
            if p.fails == 3 and p.state() != "up":
                event(f"{p.name} is not answering ({p.err})")
            st = getattr(e, "status", None)
            if p.name == head_name() and not am_head() and st in (403, 404) and now - getattr(p, "last_recover", 0) > 15:
                p.last_recover = now
                if st == 404:
                    p.err = "the head has no cluster (redeployed without its key?): give it RCONSOLE_CLUSTER_KEY or a backup repo"
                else:
                    try:
                        _recover_head(p)
                    except (clusterio.PeerError, clusterio.ClusterAuthError) as e2:
                        p.err = f"recovering the head failed: {e2}"[:160]
        except Exception as e:                     # a worker must never die
            p.fails += 1
            p.err = f"{type(e).__name__}: {e}"[:160]


# ------------------------------------------------------------------ election and head duties
def best_candidate(exclude=()):
    """The node that should be head if the current one is gone: priority, then always-on, then name."""
    cands = [(-my_priority(), 0 if "always-on" in my_tags() else 1, my_name())]
    for p in peer_list():
        if p.name in exclude or p.state() != "up":
            continue
        cands.append((-int(p.info.get("priority") or 0), 0 if "always-on" in (p.info.get("tags") or []) else 1, p.name))
    return min(cands)[2]


def promote(self_only=True):
    """Become head under a new epoch (``cluster promote``; also the automatic failover)."""
    cf = _load()
    with _lock:
        cf["epoch"] = int(cf.get("epoch") or 0) + 1
        cf["head"] = my_name()
        cf["roster_v"] = int(cf.get("roster_v") or 0) + 1
        r = cf.setdefault("roster", {})
        r[my_name()] = _roster_entry()
        _save()
    event(f"this node is now head (epoch {cf['epoch']})")
    _sync_peers()
    _backup_soon()
    for p in peer_list():
        p.wake.set()
    return True


def _roster_entry():
    i = me()
    return {"url": i["url"], "id": i["id"], "tags": i["tags"], "priority": i["priority"], "version": i["version"],
            "joined": int(time.time())}


def _election_tick():
    if am_head() or not bootstrapped() or config.CLUSTER_FAILOVER != "auto":
        return
    hp = get_peer(head_name())
    if hp is not None and hp.age() < FAIL_AFTER + ELECT_GRACE:
        return
    r = roster()
    total = len(r)
    if total < 3:
        return                              # two nodes can never form a majority: use `cluster promote`
    agree = 1
    for p in peer_list():
        if p.name != head_name() and p.state() == "up" and p.head_ok is False:
            agree += 1
    if agree * 2 > total and best_candidate(exclude=(head_name(),)) == my_name():
        event(f"head {head_name()} is unreachable and {agree}/{total} nodes agree: taking over")
        promote()


def _head_tick():
    """Head duty: services whose node is down (and that may move) are placed elsewhere."""
    if not am_head() or not bootstrapped():
        return
    try:
        import services
        for svc in services.list_all():
            node = svc.get("node")
            if not node or not svc.get("failover") or not svc.get("enabled", True):
                continue
            p = get_peer(node)
            if node == my_name() or p is None or p.state() != "down" or p.age() < DOWN_AFTER + HEAD_GRACE:
                continue
            target = pick_node(svc.get("need") or (), exclude=(node,), prefer=None)
            if target and target != node:
                ok, msg = services.reassign(svc["name"], target)
                if ok:
                    event(f"service {svc['name']} moved from {node} to {target} (node down)")
    except Exception as e:
        event(f"head duty: {type(e).__name__}: {e}")


def node_state(name):
    if name == my_name():
        return "up"
    p = get_peer(name)
    return p.state() if p else "gone"


def usable_nodes():
    """Names of nodes that can run something right now, this one first."""
    out = [my_name()]
    out += [p.name for p in peer_list() if p.state() == "up" and not getattr(p, "fresh", False)]
    return out


def free_mem(name):
    m = metrics() if name == my_name() else (get_peer(name).metrics if get_peer(name) else {})
    if not m or not m.get("mem_total"):
        return None
    return (m["mem_total"] - (m.get("mem") or 0)) / (1024 * 1024)


def pick_node(need=(), exclude=(), prefer="local"):
    """Where should a new service run? The node that satisfies ``need`` (tags), is up, and has the most free
    memory. ``prefer="local"`` keeps work on this node (no extra hop) unless it is short of memory.
    In unified mode the work goes to the node with the most free capacity (see clusterunified.best)."""
    import clusterunified
    if clusterunified.active():
        return clusterunified.best(need, exclude)
    need = {t.strip().lower() for t in need if t.strip()}
    cands = []
    for name in usable_nodes():
        if name in exclude:
            continue
        tags = set(my_tags() if name == my_name() else (get_peer(name).info.get("tags") or []))
        if not need <= tags:
            continue
        cands.append(name)
    if not cands:
        return None
    if prefer == "local" and my_name() in cands:
        fm = free_mem(my_name())
        if fm is None or fm > 96:
            return my_name()
    return max(cands, key=lambda n: (free_mem(n) if free_mem(n) is not None else 0, n == my_name()))


# ------------------------------------------------------------------ service handlers (server side)
def op(name):
    def deco(fn):
        OPS[name] = fn
        return fn
    return deco


@op("hb")
def _op_hb(meta, body, node):
    p = get_peer(node)
    info = meta.get("me") or {}
    if p is None:
        if am_head() and info.get("name") == node and node not in roster():
            raise OpError("not in this cluster: join first", 403)
        if node not in roster():
            raise OpError("unknown node", 403)
    if p is not None:
        _note_peer(p, meta)
    else:
        _merge_head(meta)
    out = _hb_meta()
    return out, None


@op("push")
def _op_push(meta, body, node):
    if not bootstrapped():
        return {"fresh": True}, None
    n = 0 if _uni_head() else apply_docs(meta.get("docs"))
    try:
        import clusterfs
        clusterfs.on_entries(node, meta.get("fs") or [])
    except Exception as e:
        event(f"file entries from {node}: {type(e).__name__}: {e}")
    return {"applied": n}, None


@op("sync")
def _op_sync(meta, body, node):
    if not bootstrapped():
        return {"fresh": True, "newer": [], "want": []}, None
    idx = meta.get("idx") or {}
    newer, want = [], []
    with _dlock:
        for name, d in DOCS.items():
            theirs = idx.get(name) or {}
            m = _doc_meta(name)
            cur = None
            for k, e in m.items():
                t = theirs.get(k)
                if t is None or _newer(e[0], t):
                    if cur is None:
                        cur = d.read()
                    if e[2]:
                        newer.append([name, k, e[0], 1, None])
                    elif k in cur:
                        newer.append([name, k, e[0], 0, cur[k]])
            for k, st in theirs.items():
                e = m.get(k)
                if e is None or _newer(st, e[0]):
                    want.append([name, k])
    return {"newer": newer[:300], "want": want[:300]}, None


@op("snapshot")
def _op_snapshot(meta, body, node):
    if node not in roster():
        raise OpError("not in this cluster", 403)
    if not bootstrapped():
        raise OpError("this node has not synced yet", 503)
    snap = snapshot()
    snap.update(epoch=epoch(), head=head_name(), roster=roster(), rv=int(_load().get("roster_v") or 0),
                mode=_load().get("mode") or config.CLUSTER_MODE, mode_v=int(_load().get("mode_v") or 0),
                bk=_backup_share(), bkh=_backup_hash())
    return snap, None


@op("join")
def _op_join(meta, body, node):
    if not am_head():
        hp = roster().get(head_name()) or {}
        return {"redirect": hp.get("url", ""), "head": head_name()}, None
    info = meta.get("me") or {}
    name = _sanitize(info.get("name"))
    if not name or name != info.get("name"):
        raise OpError("invalid node name (a-z, 0-9, '-', up to 24 characters)")
    if int(info.get("proto") or 0) != PROTO:
        raise OpError(f"protocol mismatch: this cluster speaks {PROTO}, the node speaks {info.get('proto')}")
    if not info.get("url", "").startswith(("http://", "https://")):
        raise OpError("the joining node has no public URL: set RCONSOLE_CLUSTER_URL (or RCONSOLE_PUBLIC_URL) there")
    cf = _load()
    with _lock:
        r = cf.setdefault("roster", {})
        if info.get("id") in (cf.get("banned") or []):
            raise OpError("this node was removed from the cluster", 403)
        old = r.get(name)
        if old and old.get("id") != info.get("id"):
            p = get_peer(name)
            if p is not None and p.state() == "up" and p.url != info.get("url") and name != my_name():
                raise OpError(f"the name '{name}' is already used by another node", 409)
        elif name not in r and len(r) >= MAX_NODES:
            raise OpError(f"a cluster has at most {MAX_NODES} nodes")
        r[name] = {"url": info["url"].rstrip("/"), "id": info["id"], "tags": info.get("tags") or [],
                   "priority": int(info.get("priority") or 0), "version": info.get("version", ""),
                   "joined": int(time.time())}
        cf["roster_v"] = int(cf.get("roster_v") or 0) + 1
        _save()
    event(f"{name} joined")
    _sync_peers()
    _backup_soon()
    return {"epoch": epoch(), "head": head_name(), "roster": roster(), "rv": int(cf["roster_v"])}, None


@op("reseed")
def _op_reseed(meta, body, node):
    """A member that remembers the cluster tells a head that forgot it (redeployed on a blank disk) who is who.
    Accepted only by the head the member names, only while that head knows nobody else, and only with the key."""
    if not am_head() or meta.get("head") != my_name():
        raise OpError("this node is not the head the sender expects", 409)
    if len(roster()) > 1 or (bootstrapped() and node in roster()):
        raise OpError("this head already has a roster: rejoin instead", 409)
    snap = meta.get("snap") or {}
    err = adopt_pepper(snap.get("pepper"))
    if err:
        raise OpError(err, 409)
    cf = _load()
    with _lock:
        ros = {n: v for n, v in (meta.get("roster") or {}).items() if isinstance(v, dict)}
        ros[my_name()] = _roster_entry()
        cf.update(roster=ros, head=my_name(), bootstrapped=True, origin=True,
                  epoch=max(int(meta.get("epoch") or 1), epoch()) + 1,
                  roster_v=max(int(meta.get("rv") or 0), int(cf.get("roster_v") or 0)) + 1)
        if meta.get("mode") in ("replicated", "unified"):
            cf["mode"], cf["mode_v"] = meta["mode"], int(meta.get("mode_v") or 0) + 1
        _save()
    mirror(snap)
    _save_meta(True)
    event(f"restored the cluster from {node} after this node lost its state ({len(roster())} nodes)")
    _sync_peers()
    for p in peer_list():
        p.wake.set()
    _backup_soon()
    return {"ok": True}, None


def _recover_head(p):
    """The head answered 403 (unknown node / not in this cluster): it forgot us. Re-seed it from what we know;
    if it has a roster of its own (restored from an older backup) just ask to be added again."""
    try:
        r = clusterio.call(keys(), my_name(), p.url, "reseed",
                           {"head": head_name(), "epoch": epoch(), "rv": int(_load().get("roster_v") or 0),
                            "roster": roster(), "snap": snapshot(), "mode": _load().get("mode"),
                            "mode_v": int(_load().get("mode_v") or 0)}, timeout=(5, 60))
        r.read_all()
        event(f"{p.name} had forgotten the cluster: re-seeded it")
    except clusterio.PeerError as e:
        if getattr(e, "status", None) != 409:
            raise
        r = clusterio.call(keys(), my_name(), p.url, "join", {"me": me()}, timeout=(5, 30))
        r.read_all()
        event(f"{p.name} did not know this node: asked to be added again")
    p.fails, p.err = 0, ""
    p.wake.set()


_bk_timer = None


def _backup_soon(delay=15):
    """Push a backup shortly after the cluster's own state changed, so a redeploy right after cannot lose it."""
    global _bk_timer
    try:
        import backup
        if not backup.configured():
            return
    except Exception:
        return
    with _lock:
        if _bk_timer is not None:
            return

        def go():
            global _bk_timer
            try:
                backup.backup_now(force=True, reason="cluster")
            finally:
                with _lock:
                    _bk_timer = None
        _bk_timer = threading.Timer(delay, go)
        _bk_timer.daemon = True
        _bk_timer.start()


def _backup_share():
    """What the head hands to members so the whole cluster backs up to the head's repository (each node writes
    its own branch). Only an encrypted git repo with a token is ever shared."""
    if not (config.BACKUP_URL and config.BACKUP_TOKEN and config.BACKUP_ENCRYPT and config.BACKUP_PASSPHRASE):
        return None
    return {"url": config.BACKUP_URL, "token": config.BACKUP_TOKEN, "user": config.BACKUP_USER,
            "passphrase": config.BACKUP_PASSPHRASE, "branch": config.BACKUP_BRANCH}


def _backup_hash():
    b = _backup_share()
    return hashlib.sha256(json.dumps(b, sort_keys=True).encode()).hexdigest()[:12] if b else ""


def _own_backup():
    """Does this node have a backup destination of its own (environment)? Then the head's is not adopted."""
    return bool(os.environ.get("RCONSOLE_BACKUP_URL") or os.environ.get("RCONSOLE_BACKUP_DIR"))


def adopt_backup(bk, h=""):
    """Member: use the head's backup repository (unless this node has its own). Returns True if applied."""
    if am_head() or _own_backup():
        return False
    cf = _load()
    if not bk:
        if cf.get("bk"):
            with _lock:
                cf.pop("bk", None)
                cf.pop("bk_hash", None)
                _save()
            config.BACKUP_URL = config.BACKUP_TOKEN = config.BACKUP_PASSPHRASE = ""
        return False
    if not all(isinstance(bk.get(x), str) for x in ("url", "token", "passphrase")):
        return False
    with _lock:
        cf["bk"], cf["bk_hash"] = bk, h or ""
        _save()
    _apply_backup(bk)
    return True


def _apply_backup(bk):
    config.BACKUP_URL, config.BACKUP_TOKEN = bk["url"], bk["token"]
    config.BACKUP_USER, config.BACKUP_PASSPHRASE = bk.get("user") or "x-access-token", bk["passphrase"]
    config.BACKUP_ENCRYPT = True
    config.BACKUP_BRANCH = bk.get("branch") or "rconsole-backup"
    try:
        import backup
        backup.start_background()
        event("using the head's backup repository (this node writes its own branch)")
        _backup_soon(30)
    except Exception:
        pass


def _pull_backup(p):
    r = clusterio.call(keys(), my_name(), p.url, "bkcfg", {}, timeout=(5, 20))
    r.read_all()
    adopt_backup(r.meta.get("bk"), r.meta.get("bkh", ""))


@op("bkcfg")
def _op_bkcfg(meta, body, node):
    if node not in roster():
        raise OpError("not in this cluster", 403)
    return {"bk": _backup_share(), "bkh": _backup_hash()}, None


@op("leave")
def _op_leave(meta, body, node):
    if not am_head():
        raise OpError("only the head removes nodes", 409)
    _remove_node(node, ban=False)
    return {"ok": True}, None


@op("evict")
def _op_evict(meta, body, node):
    if node != head_name():
        raise OpError("only the head may evict", 403)
    event("this node was removed from the cluster")
    threading.Thread(target=_leave_local, name="cluster-evicted", daemon=True).start()
    return {"ok": True}, None


@op("promote")
def _op_promote(meta, body, node):
    return {"ok": True}, None


def _remove_node(name, ban):
    cf = _load()
    with _lock:
        r = cf.get("roster") or {}
        info = r.pop(name, None)
        if info is None:
            return False
        if ban and info.get("id"):
            cf.setdefault("banned", []).append(info["id"])
        cf["roster_v"] = int(cf.get("roster_v") or 0) + 1
        _save()
    _sync_peers()
    event(f"{name} was removed")
    return True


# ------------------------------------------------------------------ user-facing control
def _must_url():
    if not my_url().startswith(("http://", "https://")):
        return ("this node needs an address the others can reach: set RCONSOLE_CLUSTER_URL "
                "(Render sets RCONSOLE_PUBLIC_URL for you)")
    return None


def init(new_key=None, mode=None):
    """Found a cluster on this node (``cluster init``). Returns ``(ok, message_or_key)``."""
    if enabled() and bootstrapped():
        return False, "this node is already in a cluster (`cluster leave` first)"
    err = _must_url()
    if err:
        return False, err
    k = new_key or secrets.token_urlsafe(32)
    err = clusterio.check_key(k)
    if err:
        return False, err
    cf = _load()
    with _lock:
        ident = (my_name(), my_id())
        cf.clear()
        cf.update(name=ident[0], id=ident[1], epoch=1, head=my_name(), roster_v=1, origin=True,
                  bootstrapped=True, roster={my_name(): _roster_entry()},
                  mode=mode if mode in ("replicated", "unified") else config.CLUSTER_MODE, mode_v=1)
        _pin_key(cf, k)
        _save()
    _adopt_orphans()
    baseline(origin_now=True)
    _save_meta(True)
    start()
    event("cluster created")
    _backup_soon()
    return True, k


def _found():
    """Become the first node of a cluster whose key is already configured (role ``head``, nobody else reachable)."""
    cf = _load()
    with _lock:
        cf.update(epoch=int(cf.get("epoch") or 1), head=my_name(), roster_v=1, origin=True, bootstrapped=True,
                  roster={my_name(): _roster_entry()}, mode=config.CLUSTER_MODE, mode_v=1)
        _save()
    _adopt_orphans()
    baseline(origin_now=True)
    _save_meta(True)
    _sync_peers()


def _adopt_orphans():
    """Founding a cluster on an instance that already runs services/apps: they belong to this node."""
    import exposure
    import services
    me_ = my_name()
    for s in services.list_all():
        if not s.get("node"):
            services.reassign(s["name"], me_)
    for e in exposure.list_all():
        if not e.get("node"):
            exposure.set_node(e["name"], me_)


def join(seed_url, k=None, wait=40):
    """Join the cluster at ``seed_url`` with key ``k``. Returns ``(ok, message)``."""
    seed_url = (seed_url or "").strip().rstrip("/")
    if not seed_url.startswith(("http://", "https://")):
        return False, "give the address of a node, e.g. https://my-head.onrender.com"
    err = clusterio.check_key(k or key())
    if err:
        return False, err
    err = _must_url()
    if err:
        return False, err
    cf = _load()
    with _lock:
        cf.pop("left", None)
        if k:
            _pin_key(cf, k)
        _save()
    ok, msg = _join_once(seed_url)
    if ok:
        start()
    return ok, msg


def _join_once(seed_url):
    """One attempt: ask ``seed_url`` (following one redirect to the head), then mirror its documents."""
    cf = _load()
    url = seed_url.rstrip("/")
    try:
        for _ in range(3):
            r = clusterio.call(keys(), my_name(), url, "join", {"me": me()}, timeout=(5, 30))
            r.read_all()
            m = r.meta
            if m.get("redirect"):
                if m["redirect"].rstrip("/") == url:
                    return False, "the head redirected to itself"
                url = m["redirect"].rstrip("/")
                continue
            break
        else:
            return False, "too many redirects"
        with _lock:
            cf.update(epoch=int(m["epoch"]), head=m["head"], roster=m["roster"], roster_v=int(m["rv"]))
            _save()
        head_url = m["roster"].get(m["head"], {}).get("url") or url
        r = clusterio.call(keys(), my_name(), head_url, "snapshot", {}, timeout=(5, 60))
        r.read_all()
        snap = r.meta
        err = adopt_pepper(snap.get("pepper"))
        if err:
            return False, err
        mirror(snap)
        import clusterunified
        clusterunified.adopt_mode(snap)
        adopt_backup(snap.get("bk"), snap.get("bkh", ""))
        with _lock:
            cf.update(bootstrapped=True, origin=False)
            _save()
        _backup_soon()
        _save_meta(True)
        _sync_peers()
        event(f"joined the cluster (head {m['head']})")
        return True, f"joined: head is {m['head']}, {len(m['roster'])} node(s)"
    except clusterio.ClusterAuthError as e:
        return False, f"could not authenticate: {e}"
    except clusterio.PeerError as e:
        if getattr(e, "status", None) == 401:
            return False, (f"{url} refused the key ({e}). Your key's fingerprint is {clusterio.fingerprint(key())}; "
                           "they must match. Copy the key again from `cluster init` on the head "
                           "(or its RCONSOLE_CLUSTER_KEY), without spaces or quotes.")
        if getattr(e, "status", None) == 404:
            return False, (f"{url} is up but has no cluster: it was probably redeployed without its cluster key. "
                           "Give it RCONSOLE_CLUSTER_KEY (the same key) or a backup repository, then try again.")
        return False, f"could not reach {url}: {e}"
    except (KeyError, ValueError, TypeError) as e:
        return False, f"unexpected answer from {url}: {e}"


def _leave_local():
    """Forget the cluster. The node keeps its identity and a ``left`` mark, so a key still present in the
    environment cannot silently pull it back in (or found a second cluster) at the next restart."""
    stop()
    with _lock:
        for p in _peers.values():
            p.stop = True
        _peers.clear()
        try:
            META_FILE.unlink()
        except OSError:
            pass
        ident = {k: _cf.get(k) for k in ("id", "name") if _cf.get(k)}
        _cf.clear()
        _cf.update(ident, left=True)
        _meta["docs"].clear()
        _save()
    try:
        import clusterfs
        clusterfs.reset()
    except Exception:
        pass


def leave():
    """Tell the head, then forget the cluster. This node keeps its data as a standalone copy."""
    if not enabled():
        return False, "this node is not in a cluster"
    if am_head() and len(roster()) > 1:
        return False, "this node is the head: `cluster promote` another node first (or `cluster kick` the others)"
    if not am_head():
        hp = roster().get(head_name()) or {}
        try:
            clusterio.call(keys(), my_name(), hp.get("url", ""), "leave", {}, timeout=(3, 10)).read_all()
        except Exception:
            pass
    _leave_local()
    return True, "left the cluster; this node continues on its own with the data it has"


def kick(name):
    if not am_head():
        return False, f"only the head ({head_name()}) can remove nodes"
    if name == my_name():
        return False, "that is this node"
    p = get_peer(name)
    if p is None:
        return False, f"no node called '{name}'"
    try:
        clusterio.call(keys(), my_name(), p.url, "evict", {}, timeout=(3, 8)).read_all()
    except Exception:
        pass
    _remove_node(name, ban=True)
    return True, f"{name} removed and banned (to cut it off for good, change the cluster key on the others)"


def candidate_names():
    """Names this node may have had in a cluster, without writing anything (used to find its backup branch on a
    blank disk, before ``cluster.json`` is restored)."""
    env = os.environ
    out = []
    for n in (config.CLUSTER_NAME, (_load().get("name") if _loaded else ""), env.get("RENDER_SERVICE_NAME"),
              env.get("FLY_APP_NAME"), socket.gethostname()):
        n = _sanitize(n)
        if n and n not in out:
            out.append(n)
    return out


def restore_branches(branch):
    """Branches to look at, best first, when restoring on a blank disk: this node's cluster branch under each name
    it may have had, then the plain one (a backup made before it joined a cluster)."""
    out = [f"{branch}-{n}"[:100] for n in candidate_names()]
    out.append(branch)
    return list(dict.fromkeys(out))


def node_branch(branch):
    """``rconsole-backup`` -> ``rconsole-backup-<node>`` inside a cluster (each node has its own snapshot)."""
    if not enabled():
        return branch
    return f"{branch}-{my_name()}"[:100]


@op("file")
def _op_file(meta, body, node):
    import clusterfs
    return clusterfs.serve_file(meta, body, node)


@op("fsindex")
def _op_fsindex(meta, body, node):
    import clusterfs
    return clusterfs.serve_index(meta, body, node)


# ------------------------------------------------------------------ status
def aggregate():
    nodes = [("self", metrics(), "up")]
    for p in peer_list():
        nodes.append((p.name, p.metrics, p.state()))
    t = {"nodes": 0, "up": 0, "ram": 0, "ram_used": 0, "cpus": 0.0, "disk": 0, "disk_used": 0, "svc": 0}
    for _, m, st in nodes:
        t["nodes"] += 1
        if st != "up" or not m:
            continue
        t["up"] += 1
        t["ram"] += m.get("mem_total") or 0
        t["ram_used"] += m.get("mem") or 0
        t["cpus"] += m.get("cpus") or 0
        t["disk"] += m.get("disk_total") or 0
        t["disk_used"] += m.get("disk") or 0
        t["svc"] += m.get("svc") or 0
    t["cpus"] = round(t["cpus"], 2)
    return t


def status():
    """Everything ``cluster status`` and the dashboard show."""
    if not enabled():
        return {"enabled": False, "name": my_name(), "url": my_url(), "tags": my_tags()}
    warn = []
    if _must_url():
        warn.append(_must_url())
    mine = me()
    nodes = [{"name": mine["name"], "self": True, "head": am_head(), "url": mine["url"], "tags": mine["tags"],
              "priority": mine["priority"], "version": mine["version"], "state": "up", "rtt": 0,
              "metrics": metrics(), "platform": mine["platform"], "skew": 0, "err": ""}]
    for p in sorted(peer_list(), key=lambda x: x.name):
        nodes.append({"name": p.name, "self": False, "head": p.name == head_name(), "url": p.url,
                      "tags": p.info.get("tags") or [], "priority": p.info.get("priority"), "version": p.version,
                      "state": p.state(), "rtt": round(p.rtt) if p.rtt is not None else None,
                      "metrics": p.metrics, "skew": p.skew, "err": p.err, "age": int(p.age()) if p.last_seen else None,
                      "platform": "", "synced": digests() == p.dig, "fresh": bool(getattr(p, "fresh", False))})
        if p.skew is not None and abs(p.skew) > clusterio.SKEW_MAX / 3:
            warn.append(f"clock on {p.name} differs by {p.skew:+.0f}s (nodes must stay within {clusterio.SKEW_MAX}s)")
        if p.version and p.version != __version__:
            warn.append(f"{p.name} runs Rconsole {p.version}, this node {__version__}")
        if p.url.startswith("http://") and not re.match(r"http://(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|100\.)", p.url):
            warn.append(f"{p.name} is reached over plain http: traffic is encrypted with the cluster key, "
                        "but put it behind HTTPS if you can")
    if len(roster()) == 2:
        warn.append("two nodes cannot elect a head by majority: if the head dies, run `cluster promote` on the other")
    if config.STORAGE == "github":
        warn.append("file sync between nodes is paused while repo storage (RCONSOLE_STORAGE=github) is on")
    fs = {}
    try:
        import clusterfs
        fs = clusterfs.status()
    except Exception:
        pass
    import clusterunified
    return {"enabled": True, "name": my_name(), "head": head_name(), "epoch": epoch(), "is_head": am_head(),
            "mode": clusterunified.mode(), "key_fp": clusterio.fingerprint(key()),
            "backup": ("own" if _own_backup() else "head's repo" if _load().get("bk") else
                       "head's repo (set up)" if config.BACKUP_URL and am_head() else "none"),
            "fingerprint": clusterio.fingerprint(key()), "nodes": nodes, "totals": aggregate(), "warnings": warn,
            "events": [{"t": t, "text": x} for t, x in reversed(_events[-15:])], "bootstrapped": bootstrapped(),
            "files": fs, "synced": all(n.get("synced", True) for n in nodes if not n["self"]),
            "fingerprint_key": clusterio.fingerprint(key())}


def waiting_for_mirror():
    """True while this node is configured to join a cluster but has not copied its data yet (so it must not
    create default accounts that would be mistaken for the cluster's)."""
    return enabled() and not bootstrapped() and bool(config.CLUSTER_JOIN)


# ------------------------------------------------------------------ main loop / lifecycle
def _seeds():
    urls = [u for u in config.CLUSTER_JOIN]
    for info in roster().values():
        if info.get("url") and info["url"] not in urls and info.get("id") != my_id():
            urls.append(info["url"])
    return urls


def _main_loop():
    t_start = time.time()
    last_save = last_head = last_elect = last_pull = 0.0
    seeded_fallback = False
    while not _stop.is_set():
        try:
            if not bootstrapped():
                for u in _seeds():
                    ok, msg = _join_once(u)
                    if ok:
                        break
                    event(f"join {u}: {msg}")
                else:
                    if (config.CLUSTER_ROLE == "head" and not _load().get("bootstrapped")
                            and time.time() - t_start > 45):
                        event("role is head and no node answered for 45 s: founding the cluster here")
                        _found()
                        continue
                    if not seeded_fallback and time.time() - t_start > 120:
                        seeded_fallback = True
                        import auth
                        auth.seed_defaults()
                        event("no node reachable for 2 minutes: created the default account locally")
                if not bootstrapped():
                    _stop.wait(10)
                    continue
            if _uni_gateway():
                import clusterunified
                if time.time() - last_pull > 3:
                    last_pull = time.time()
                    if clusterunified.pull_due():
                        clusterunified.pull()
            else:
                new = scan_docs()
                if new:
                    _queue(new)
            now = time.time()
            if now - last_elect > 3:
                last_elect = now
                _election_tick()
            if now - last_head > 10:
                last_head = now
                _head_tick()
            if now - last_save > 5:
                last_save = now
                _save_meta()
        except Exception as e:
            event(f"loop: {type(e).__name__}: {e}")
        _stop.wait(1.0)


def start():
    """Start the cluster threads (no-op when clustering is off or already running)."""
    global _started
    if not enabled():
        return False
    with _lock:
        if _started:
            return True
    cf = _load()
    if cf.get("bk") and not _own_backup() and not config.BACKUP_URL and not am_head():
        _apply_backup(cf["bk"])
    mine = my_name()
    founded = False
    with _lock:
        if not cf.get("roster"):
            # No JOIN list: this is the first node, so it founds the cluster. With a JOIN list it joins one
            # (role `head` founds a new one only if nobody in the list answers, see _main_loop).
            if not config.CLUSTER_JOIN and config.CLUSTER_ROLE != "member" and not cf.get("bootstrapped"):
                cf.update(epoch=int(cf.get("epoch") or 1), head=mine, roster_v=1, origin=True, bootstrapped=True,
                          roster={mine: _roster_entry()})
                founded = True
            else:
                cf["roster"] = {}
        elif mine in cf["roster"]:
            cf["roster"][mine] = {**cf["roster"][mine], **_roster_entry(), "joined": cf["roster"][mine].get("joined")}
        _save()
    if founded:
        baseline(origin_now=True)
    elif cf.get("bootstrapped"):
        baseline(origin_now=False)
    with _lock:
        _stop.clear()
        _started = True
    _sync_peers()
    t = threading.Thread(target=_main_loop, name="cluster-main", daemon=True)
    t.start()
    _threads.append(t)
    try:
        import clusterfs
        clusterfs.start()
    except Exception as e:
        event(f"file sync not started: {type(e).__name__}: {e}")
    event("cluster started")
    return True


def stop():
    global _started
    _stop.set()
    with _lock:
        _started = False
        for p in _peers.values():
            p.stop = True
            p.wake.set()
    try:
        import clusterfs
        clusterfs.stop()
    except Exception:
        pass
    try:
        _save_meta(True)
    except Exception:
        pass


def start_background():
    """Called once at server start. Returns True if a cluster was started."""
    if not enabled():
        return False
    return start()


def final(timeout=5):
    """Shutdown hook: persist the replication bookkeeping and say goodbye quickly."""
    try:
        _save_meta(True)
    except Exception:
        pass


# ------------------------------------------------------------------ request entry point (used by app.py)
def handle(opname, method, path, headers, read):
    """Authenticate and run one ``/_cluster/<op>`` request.

    Returns ``(status, response_headers, body_iterator)``. Never raises."""
    import json as _json
    if not enabled():
        return 404, {}, iter([b""])
    try:
        node, nh, ts = clusterio.verify_request(keys(), method, path, headers)
    except clusterio.ClusterAuthError as e:
        return 401, {"Content-Type": "application/json"}, iter(
            [_json.dumps({"error": str(e), "fp": clusterio.fingerprint(key())}).encode()])
    fn = OPS.get(opname)
    if fn is None:
        return 404, {"Content-Type": "application/json"}, iter([b'{"error":"unknown operation"}'])
    try:
        frames = clusterio.open_request(keys(), path, node, nh, ts, read)
        meta = _json.loads(next(frames))
        out_meta, out_body = fn(meta, frames, node)
        if not isinstance(out_meta, dict):
            out_meta = {}
        # an op that did not consume its body must still drain it (keeps the connection reusable)
        rn, gen = clusterio.seal_reply(keys(), nh, out_meta, out_body)
        return 200, {"X-RC-N": rn, "Content-Type": "application/octet-stream", "Cache-Control": "no-store"}, gen
    except OpError as e:
        return e.status, {"Content-Type": "application/json"}, iter([_json.dumps({"error": str(e)}).encode()])
    except clusterio.ClusterAuthError as e:
        return 401, {"Content-Type": "application/json"}, iter([_json.dumps({"error": str(e)}).encode()])
    except Exception as e:
        return 500, {"Content-Type": "application/json"}, iter(
            [_json.dumps({"error": f"{type(e).__name__}: {e}"[:200]}).encode()])
