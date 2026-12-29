"""What a VM's system looked like when it was installed, so only the difference has to be stored.

A root filesystem is hundreds of megabytes, nearly all of it identical to the distro image that can be
downloaded again. At install time :func:`record` writes a small **baseline** (path, size, time, mode of every
entry). Repo storage (gitstore.py) then keeps only what is new or changed, plus a note of what was deleted.
A restore downloads the image again and lays those differences on top, with no package manager involved.

Stdlib only.
"""
import gzip
import json
import os
import posixpath
import stat
import tarfile

FILE = "baseline.json.gz"
# Top-level folders that are not part of the system layer: kernel mounts and scratch space, the bind-mounted
# /root, and /home, /srv, /data (stored as ordinary folders).
SKIP_TOP = {"proc", "sys", "dev", "run", "tmp", "lost+found", "root", "home", "srv", "data"}
SKIP_PATHS = {"var/tmp", "etc/resolv.conf"}
# Folders whose sub-folders are kept (programs expect them) but whose files are logs or downloadable caches.
SCRATCH = ("var/log", "var/cache/apt", "var/cache/apk", "var/cache/pacman", "var/lib/apt/lists",
           "var/lib/pacman/sync")
SKIP_NAMES = {"__pycache__", ".cache"}


def skipped(rel, is_dir=False):
    parts = rel.split("/")
    if parts[0] in SKIP_TOP or rel in SKIP_PATHS or (is_dir and parts[-1] in SKIP_NAMES):
        return True
    return not is_dir and any(rel.startswith(s + "/") for s in SCRATCH)


def signature(st, path):
    """The comparable form of one entry, or ``None`` for sockets, devices and unreadable links."""
    mode = stat.S_IMODE(st.st_mode)
    if stat.S_ISLNK(st.st_mode):
        try:
            return ["l", os.readlink(path)]
        except OSError:
            return None
    if stat.S_ISDIR(st.st_mode):
        return ["d", mode]
    if stat.S_ISREG(st.st_mode):
        return ["f", st.st_size, int(st.st_mtime), mode]
    return None


def walk(rootfs):
    """Yield ``(relative_path, stat, absolute_path)`` for everything in the system layer (links not followed)."""
    stack = [(str(rootfs), "")]
    while stack:
        folder, rel_dir = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            rel = rel_dir + e.name
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            is_dir = stat.S_ISDIR(st.st_mode)
            if skipped(rel, is_dir):
                continue
            yield rel, st, e.path
            if is_dir:
                stack.append((e.path, rel + "/"))


def _write(base, entries):
    tmp = os.path.join(str(base), FILE + ".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=1) as f:
        json.dump(entries, f, separators=(",", ":"))
    os.replace(tmp, os.path.join(str(base), FILE))


def record(base, rootfs):
    """Write the baseline of a freshly installed system into ``base``."""
    out = {}
    for rel, st, path in walk(rootfs):
        sig = signature(st, path)
        if sig:
            out[rel] = sig
    _write(base, out)


def load(base):
    try:
        with gzip.open(os.path.join(str(base), FILE), "rt", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, EOFError):
        return None


def forget(base):
    try:
        os.unlink(os.path.join(str(base), FILE))
    except OSError:
        pass


def from_tarball(base, tarball, member_filter):
    """Build the baseline of a system installed before baselines existed, from its distro image."""
    found = []
    with tarfile.open(tarball) as tf:
        for m in tf:
            name = posixpath.normpath(m.name).lstrip("/")
            if name in (".", "") or name.startswith(".."):
                continue
            try:
                m = member_filter(m, "/nonexistent-rootfs")
            except tarfile.TarError:
                continue
            if m is None:
                continue
            found.append((name, m))
    tops = {n.split("/")[0] for n, _ in found}
    strip = ""
    if len(tops) == 1 and "etc" not in tops:            # some images wrap everything in one folder
        strip = tops.pop() + "/"
    out = {}
    for name, m in found:
        if strip:
            if not name.startswith(strip):
                continue
            name = name[len(strip):]
        parts = name.split("/")
        if skipped(name, m.isdir()) or any(p in SKIP_NAMES for p in parts[:-1]):
            continue
        mode = (m.mode if m.mode is not None else 0o755) & 0o7777
        if m.issym():
            out[name] = ["l", m.linkname]
        elif m.isdir():
            out[name] = ["d", mode]
        elif m.isfile():
            out[name] = ["f", m.size, int(m.mtime), mode]
        elif m.islnk():
            target = out.get(posixpath.normpath(m.linkname)[len(strip):])
            if target:
                out[name] = list(target)
    _write(base, out)
