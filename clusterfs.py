"""File replication between the nodes of a cluster.

Scope: the same folders repo storage covers (:func:`gitstore.roots`): the host workspace and, for every
Linux system (VM) that exists on *both* nodes, its ``/home``, ``/srv`` and ``/data``. System files
(``/etc``, ``/usr``, ``/root`` ...), package caches (``node_modules``, ``.cache``, ``__pycache__`` ...),
symbolic links and files above ``RCONSOLE_CLUSTER_FILES_MAX_MB`` are not replicated.

How it works, in one paragraph
------------------------------
Every file or folder has an entry ``key -> (stamp, size, mtime)``, the stamp coming from the same hybrid
logical clock the documents use. A scan (every few seconds, and soon after any file-manager action) compares the
disk with the entries and stamps what changed; the new entries are *announced* to the peers (tiny metadata
only). A peer that finds an announcement newer than what it has **pulls** the content over a sealed stream
(:mod:`clusterio`), writes it to a temporary file next to the target, checks size and SHA-256, and swaps it in
atomically with the sender's modification time. Deletions are tombstones. If two nodes edited the same file at
the same time the newer stamp wins and the other version is kept next to it as ``name.conflict-<node>-<time>``,
so no edit is ever silently lost. A digest in every heartbeat catches anything an announcement missed.

Cost control (free tiers have 0.1 CPU): the scan only ``lstat``s, never hashes; its interval stretches with
how long it took; a file is read only when a peer needs it.
"""
import hashlib
import json
import os
import stat as _stat
import threading
import time
import zlib

import clusterio
import config

EXCLUDE_DIRS = {"node_modules", "__pycache__", ".cache", ".npm", ".pnpm-store", ".gradle", ".venv", ".tox",
                ".mypy_cache", ".pytest_cache", ".ruff_cache", ".rconsole-tmp", "lost+found"}
TMP_PREFIX = ".rcf-"
FS_META = config.DATA_DIR / "cluster" / "fs.json"
MIN_INTERVAL = 6.0
_lock = threading.RLock()
_idx = {}                    # key -> {"s": stamp, "t": "f"|"d", "n": size, "m": mtime_ns, "x": mode, "d": 0|1, "k": sig}
_digest = [0, 0]             # xor of entry hashes, entry count
_want = {}                   # key -> (node, entry list)  (waiting to be fetched)
_stop = threading.Event()
_kick = threading.Event()
_threads = []
_stats = {"scanned": 0, "last_scan_ms": 0, "last_scan": 0, "fetched": 0, "fetched_bytes": 0, "conflicts": 0,
          "skipped_big": 0, "errors": 0, "last_error": ""}
_loaded = False
_dirty = False
_active = False


# ------------------------------------------------------------------ helpers
def enabled():
    import cluster
    return bool(config.CLUSTER_FILES) and cluster.enabled() and config.STORAGE == "host"


def _eh(key, e):
    return int.from_bytes(hashlib.sha1(f"{key}|{e['s']}|{e['d']}".encode()).digest()[:8], "big")


def _set(key, e):
    global _dirty
    with _lock:
        old = _idx.get(key)
        if old is not None:
            _digest[0] ^= _eh(key, old)
            _digest[1] -= 1
        if e is None:
            _idx.pop(key, None)
        else:
            _idx[key] = e
            _digest[0] ^= _eh(key, e)
            _digest[1] += 1
        _dirty = True


def digest():
    """``[xor, count, pending]``: equal on two nodes exactly when they know the same stamps."""
    with _lock:
        return [format(_digest[0], "x"), _digest[1], len(_want)]


def _skip_name(name):
    return name.startswith(TMP_PREFIX) or name in EXCLUDE_DIRS or name == "rconsole.env" or name.endswith((".rconsole-part", ".part"))


def _roots():
    import gitstore
    return gitstore.roots()


def _safe_path(key, create=False):
    """The disk path for ``key`` inside a replicated root, refusing symlinks and escapes (raises ``ValueError``)."""
    import gitstore
    try:
        return gitstore._safe_target(key, create_dirs=create)
    except gitstore.StoreError as e:
        raise ValueError(str(e)) from e


def _stamp():
    import cluster
    return cluster._tick()


_zero_first = False          # first scan of a node that joined (not founded): its files lose to the cluster's


def _load_meta():
    global _loaded, _zero_first
    if _loaded:
        return
    _loaded = True
    try:
        import cluster
        _zero_first = not FS_META.exists() and not cluster._load().get("origin")
    except Exception:
        _zero_first = False
    try:
        raw = json.loads(FS_META.read_text(encoding="utf-8"))
        for k, e in (raw.get("idx") or {}).items():
            _set(k, e)
    except (OSError, ValueError):
        pass


def save_meta(force=False):
    global _dirty
    if not (_dirty or force):
        return
    with _lock:
        _dirty = False
        blob = json.dumps({"idx": _idx}, separators=(",", ":"))
    try:
        config.ensure_private_dir(FS_META.parent)
        tmp = FS_META.with_name(f".fs.{os.getpid()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(blob)
        os.replace(tmp, FS_META)
    except OSError:
        pass


def reset():
    global _loaded
    with _lock:
        _idx.clear()
        _want.clear()
        _digest[:] = [0, 0]
        _loaded = False
    try:
        FS_META.unlink()
    except OSError:
        pass


def kick():
    """Something may have changed on disk: scan soon (called after file-manager actions)."""
    if _active:
        _kick.set()


# ------------------------------------------------------------------ scanning
def _walk(prefix, base, limit_bytes):
    """Yield ``(key, kind, size, mtime_ns, mode)`` for everything replicable under one root."""
    stack = [(str(base), prefix)]
    while stack:
        d, k = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for de in it:
                name = de.name
                if _skip_name(name):
                    continue
                try:
                    st = de.stat(follow_symlinks=False)
                except OSError:
                    continue
                key = f"{k}/{name}"
                if _stat.S_ISDIR(st.st_mode):
                    yield key, "d", 0, st.st_mtime_ns, st.st_mode & 0o777
                    stack.append((de.path, key))
                elif _stat.S_ISREG(st.st_mode):
                    if st.st_size > limit_bytes:
                        _stats["skipped_big"] += 1
                        continue
                    yield key, "f", st.st_size, st.st_mtime_ns, st.st_mode & 0o777


def scan():
    """Compare the disk with the entries; return the announcements for what changed."""
    global _zero_first
    _load_meta()
    t0 = time.monotonic()
    limit = max(1, config.CLUSTER_FILES_MAX_MB) * 1024 * 1024
    seen = set()
    out = []
    _stats["skipped_big"] = 0
    for prefix, base in _roots():
        if not os.path.isdir(base):
            continue
        # the root itself is a folder entry so an empty workspace still replicates its existence
        seen.add(prefix)
        for key, kind, size, m, mode in _walk(prefix, base, limit):
            seen.add(key)
            e = _idx.get(key)
            sig = f"{size}:{m}" if kind == "f" else "d"
            if e is None or e["d"] or e["t"] != kind or e["k"] != sig:
                ne = {"s": [0, 0, "-"] if (_zero_first and e is None) else _stamp(),
                      "t": kind, "n": size, "m": m, "x": mode, "d": 0, "k": sig}
                _set(key, ne)
                out.append([key, ne["s"], kind, 0, size, m, mode])
    # deletions: entries we hold that are gone from the disk (only under roots that exist here)
    live_prefixes = [p for p, b in _roots() if os.path.isdir(b)]
    for key, e in list(_idx.items()):
        if e["d"] or key in seen:
            continue
        if not any(key == p or key.startswith(p + "/") for p in live_prefixes):
            continue                                  # its root (a VM) is not on this disk: not a deletion
        if key in _want:
            continue
        ne = {**e, "s": _stamp(), "d": 1}
        _set(key, ne)
        out.append([key, ne["s"], e["t"], 1, 0, 0, 0])
    _zero_first = False
    dt = time.monotonic() - t0
    _stats.update(scanned=len(seen), last_scan_ms=int(dt * 1000), last_scan=int(time.time()))
    # forget old tombstones
    now_ms = time.time() * 1000
    for key, e in list(_idx.items()):
        if e["d"] and now_ms - e["s"][0] > 30 * 86400 * 1000:
            _set(key, None)
    return out, dt


# ------------------------------------------------------------------ applying announcements
def on_entries(node, entries):
    """Announcements from ``node``: apply folders and deletions now, queue content for fetching."""
    import cluster
    if not enabled():
        return 0
    _load_meta()
    n = 0
    for ent in entries:
        try:
            key, st, kind, dele, size, m, mode = ent
            if not (isinstance(key, str) and isinstance(st, list) and len(st) == 3 and kind in ("f", "d")):
                continue
        except (TypeError, ValueError):
            continue
        cluster._observe(st)
        cur = _idx.get(key)
        if cur is not None and not cluster._newer(st, cur["s"]):
            continue
        if _excluded_key(key):
            continue
        try:
            _safe_path(key)                 # refuse anything outside the replicated roots before queueing it
        except ValueError:
            continue
        if dele:
            if _apply_delete(key, st, kind, cur):
                n += 1
        elif kind == "d":
            if _apply_dir(key, st, mode):
                n += 1
        else:
            if size > max(1, config.CLUSTER_FILES_MAX_MB) * 1024 * 1024:
                continue
            with _lock:
                _want[key] = (node, ent)
            n += 1
    if _want:
        _wake_fetcher.set()
    return n


def _excluded_key(key):
    return any(part in EXCLUDE_DIRS or part.startswith(TMP_PREFIX) for part in key.split("/"))


def _unsynced(path, cur):
    """Was the local file edited since we last recorded it?"""
    if cur is None or cur["d"]:
        return os.path.lexists(path)
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if cur["t"] == "d":
        return False
    return f"{st.st_size}:{st.st_mtime_ns}" != cur["k"]


def _apply_dir(key, st, mode):
    try:
        path = _safe_path(key, create=True)
        if not os.path.isdir(path):
            os.mkdir(path)
        try:
            os.chmod(path, (mode & 0o777) | 0o700)
        except OSError:
            pass
    except (ValueError, OSError):
        return False
    _set(key, {"s": st, "t": "d", "n": 0, "m": 0, "x": mode, "d": 0, "k": "d"})
    return True


def _apply_delete(key, st, kind, cur):
    try:
        path = _safe_path(key)
    except ValueError:
        return False
    if cur is None or cur["d"]:
        _set(key, {"s": st, "t": kind, "n": 0, "m": 0, "x": 0, "d": 1, "k": ""})
        return True                       # nothing of ours is tracked here: only remember the deletion
    if cur["t"] == "f" and _unsynced(path, cur):
        return False                      # a local edit beats a remote delete: the next scan re-announces it
    try:
        if os.path.islink(path):
            return False
        if kind == "d" or os.path.isdir(path):
            try:
                os.rmdir(path)
            except OSError:
                pass                      # not empty yet (its children are deleted by their own entries)
        elif os.path.lexists(path):
            os.unlink(path)
    except OSError:
        return False
    _set(key, {"s": st, "t": kind, "n": 0, "m": 0, "x": 0, "d": 1, "k": ""})
    return True


# ------------------------------------------------------------------ fetching content
_wake_fetcher = threading.Event()


def _fetch_one(key, node, ent):
    import cluster
    p = cluster.get_peer(node)
    if p is None or p.state() == "down":
        raise clusterio.PeerError(f"{node} is not available")
    _, st, kind, dele, size, m, mode = ent
    path = _safe_path(key, create=True)
    cur = _idx.get(key)
    if os.path.isdir(path) and not os.path.islink(path):
        raise ValueError("a folder is in the way")
    r = clusterio.call(cluster.keys(), cluster.my_name(), p.url, "file", {"key": key}, timeout=(5, 60))
    if r.meta.get("missing"):
        r.close()
        return False
    tmp = path.with_name(f"{TMP_PREFIX}{os.getpid()}-{threading.get_ident()}-{path.name}"[:200])
    sha = hashlib.sha256()
    got = 0
    trailer = None
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            for chunk in r.body():
                tag, data = chunk[:1], chunk[1:]
                if tag == b"D":
                    sha.update(data)
                    f.write(data)
                    got += len(data)
                elif tag == b"T":
                    trailer = json.loads(data)
            f.flush()
        if trailer is None or trailer.get("sha") != sha.hexdigest() or trailer.get("size") != got:
            raise ValueError("received file failed its checksum")
        mtime = int(r.meta.get("m") or m)
        mode_ = int(r.meta.get("x") if r.meta.get("x") is not None else mode)
        os.chmod(tmp, (mode_ & 0o777) | 0o600)
        os.utime(tmp, ns=(mtime, mtime))
        if _unsynced(path, cur) and os.path.isfile(path):
            conflict = path.with_name(f"{path.name}.conflict-{cluster.my_name()}-{time.strftime('%Y%m%d-%H%M%S')}")
            os.replace(path, conflict)
            _stats["conflicts"] += 1
            cluster.event(f"conflict on {key}: your version was kept as {conflict.name}")
        os.replace(tmp, path)
        sst = os.lstat(path)
        _set(key, {"s": st, "t": "f", "n": sst.st_size, "m": sst.st_mtime_ns, "x": mode_, "d": 0,
                   "k": f"{sst.st_size}:{sst.st_mtime_ns}"})
        _stats["fetched"] += 1
        _stats["fetched_bytes"] += got
        return True
    finally:
        r.close()
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _fetcher():
    import cluster
    backoff = {}
    while not _stop.is_set():
        _wake_fetcher.wait(2.0)
        _wake_fetcher.clear()
        if not _want:
            continue
        # shallow paths first: parents exist before their children
        for key in sorted(list(_want), key=lambda k: k.count("/")):
            if _stop.is_set():
                break
            with _lock:
                item = _want.get(key)
            if item is None:
                continue
            if backoff.get(key, 0) > time.time():
                continue
            node, ent = item
            cur = _idx.get(key)
            if cur is not None and not cluster._newer(ent[1], cur["s"]):
                with _lock:
                    _want.pop(key, None)
                continue
            try:
                _fetch_one(key, node, ent)
                with _lock:
                    if _want.get(key) is item:
                        del _want[key]
                backoff.pop(key, None)
            except Exception as e:
                _stats["errors"] += 1
                _stats["last_error"] = f"{key}: {type(e).__name__}: {e}"[:200]
                backoff[key] = time.time() + 15
                if isinstance(e, ValueError):
                    with _lock:
                        if _want.get(key) is item:
                            del _want[key]
        time.sleep(0.05)


# ------------------------------------------------------------------ serving content (peer reads our files)
def serve_file(meta, body, node):
    """``file`` op: stream one file to a peer."""
    if not enabled():
        return {"missing": True}, None
    key = str(meta.get("key") or "")
    try:
        path = _safe_path(key)
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except (ValueError, OSError):
        return {"missing": True}, None
    try:
        st = os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_size > max(1, config.CLUSTER_FILES_MAX_MB) * 1024 * 1024:
            os.close(fd)
            return {"missing": True}, None
    except OSError:
        os.close(fd)
        return {"missing": True}, None

    def gen():
        sha = hashlib.sha256()
        n = 0
        with os.fdopen(fd, "rb") as f:
            while True:
                b = f.read(clusterio.FRAME - 1)
                if not b:
                    break
                sha.update(b)
                n += len(b)
                yield b"D" + b
        yield b"T" + json.dumps({"sha": sha.hexdigest(), "size": n}).encode()
    return {"m": st.st_mtime_ns, "x": st.st_mode & 0o777, "n": st.st_size}, gen()


def serve_index(meta, body, node):
    """``fsindex`` op: compare indexes. Returns what we have newer and what the caller has newer."""
    import cluster
    theirs = {}
    raw = b"".join(body)
    if raw:
        try:
            theirs = json.loads(zlib.decompress(raw))
        except (zlib.error, ValueError):
            theirs = {}
    newer, want = [], []
    with _lock:
        for key, e in _idx.items():
            t = theirs.get(key)
            if t is None or cluster._newer(e["s"], t):
                newer.append([key, e["s"], e["t"], e["d"], e["n"], e["m"], e["x"]])
        for key, st in theirs.items():
            e = _idx.get(key)
            if e is None or cluster._newer(st, e["s"]):
                want.append(key)
    blob = zlib.compress(json.dumps({"newer": newer, "want": want}, separators=(",", ":")).encode(), 3)
    return {"n": len(newer), "w": len(want)}, clusterio.chunked(blob)


def after_heartbeat(p, m):
    """Called by the peer worker after every heartbeat: exchange indexes when the digests differ."""
    import cluster
    if not enabled() or not m.get("fsd"):
        return
    mine = digest()
    theirs = m["fsd"]
    if theirs[:2] == mine[:2] or theirs[2] or mine[2]:
        return
    now = time.monotonic()
    if now - getattr(p, "last_fs_sync", 0) < 20:
        return
    p.last_fs_sync = now
    with _lock:
        idx = {k: e["s"] for k, e in _idx.items()}
    blob = zlib.compress(json.dumps(idx, separators=(",", ":")).encode(), 3)
    r = clusterio.call(cluster.keys(), cluster.my_name(), p.url, "fsindex", {}, clusterio.chunked(blob),
                       timeout=(3.05, 60))
    data = json.loads(zlib.decompress(r.read_all()))
    on_entries(p.name, data.get("newer") or [])
    want = data.get("want") or []
    if want:
        out = []
        with _lock:
            for k in want:
                e = _idx.get(k)
                if e:
                    out.append([k, e["s"], e["t"], e["d"], e["n"], e["m"], e["x"]])
        with cluster._lock:
            for ent in out:
                p.out_fs[ent[0]] = ent
        p.wake.set()


# ------------------------------------------------------------------ thread
def _scan_loop():
    import cluster
    last_save = 0.0
    wait = MIN_INTERVAL
    last_end, gap = 0.0, 2.0
    while not _stop.is_set():
        _kick.wait(wait)
        kicked = _kick.is_set()
        _kick.clear()
        if _stop.is_set():
            break
        if not enabled() or not cluster.bootstrapped():
            continue
        try:
            if kicked:
                # every console command kicks us: let a burst of file operations finish, and never rescan the whole
                # tree more often than its cost allows (a big workspace on a small CPU costs real latency)
                _stop.wait(max(0.4, last_end + gap - time.monotonic()))
            out, dt = scan()
            if out:
                cluster._queue([], out)
            last_end, gap = time.monotonic(), max(2.0, dt * 10)
            wait = max(MIN_INTERVAL, dt * 40)           # a slow disk is scanned less often
            if time.time() - last_save > 20:
                last_save = time.time()
                save_meta()
        except Exception as e:
            _stats["errors"] += 1
            _stats["last_error"] = f"scan: {type(e).__name__}: {e}"[:200]


def start():
    global _active
    if _active:
        return True
    if not enabled():
        return False
    _stop.clear()
    _active = True
    _load_meta()
    for fn, name in ((_scan_loop, "cluster-fs-scan"), (_fetcher, "cluster-fs-fetch")):
        t = threading.Thread(target=fn, name=name, daemon=True)
        t.start()
        _threads.append(t)
    return True


def stop():
    global _active
    _stop.set()
    _kick.set()
    _wake_fetcher.set()
    _active = False
    try:
        save_meta(True)
    except Exception:
        pass


def status():
    d = digest()
    return {"enabled": enabled(), "files": d[1], "pending": d[2], **_stats,
            "max_mb": config.CLUSTER_FILES_MAX_MB, "active": _active}
