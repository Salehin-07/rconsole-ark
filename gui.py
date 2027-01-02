"""Experimental graphical desktop for Alpine VMs.

Xvnc (X server and VNC server in one), Openbox, tint2, rofi and PCManFM run inside the VM; the browser talks to it with
noVNC through ``/ws/gui``. Nothing listens on a network port: TCP and abstract X sockets are off and the VNC
stream is a Unix socket inside the VM's own filesystem, so one VM can never reach another VM's screen.
Off means off: no process exists until someone turns the desktop on, and Xvnc exits by itself after
``RCONSOLE_GUI_IDLE_MIN`` minutes without a viewer.
"""
import atexit
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import threading
import time
from pathlib import Path

from flask import has_request_context, request

import config
import sandbox

PROFILE = "gui"
SOCK_DIR = ("tmp", ".rconsole-gui")        # inside the VM
SOCK_NAME = "rfb.sock"
DISPLAY = ":71"
MAX_VIEWERS = 3                            # per desktop; every viewer holds a server thread
MODES = ("phone", "pc")
_BASE = ("usr/bin/Xvnc", "usr/bin/openbox", "usr/bin/tint2", "usr/bin/rofi")
NEEDED = {"phone": _BASE + ("usr/bin/xterm", "usr/bin/xdotool", "usr/bin/nnn"),
          "pc": _BASE + ("usr/bin/pcmanfm", "usr/bin/lxterminal")}

ASSETS = Path(__file__).resolve().parent / "vmtools" / "gui"
SHARE = "/usr/local/share/rconsole-gui"     # where the VM sees its copy of the assets
SESSION = (ASSETS / "session.sh").read_text(encoding="utf-8")


class GuiError(Exception):
    pass


_lock = threading.RLock()
_desktops = {}          # (sid, vm) -> {"proc", "started", "viewers"}


def enabled():
    return bool(config.GUI) and os.name == "posix"


def installed(sid, vm, mode=None):
    """Is ``mode`` (or, without one, any desktop) installed in ``vm``?"""
    root = sandbox.rootfs_path(sid, vm)
    for m in ((mode,) if mode else MODES):
        try:
            if all(sandbox.resolve_in_root(root, "/" + p)[0].exists() for p in NEEDED[m]):
                return True
        except OSError:
            pass
    return False


_PHONE_UA = re.compile(r"iPhone|iPod|Android.*Mobile|Windows Phone|Mobile Safari|Opera Mini", re.I)


def client_kind():
    """``phone`` or ``pc``, from the screen of whoever is asking (``pc`` when nobody is, e.g. an agent)."""
    if not has_request_context():
        return "pc"
    seen = request.cookies.get("rc_screen")          # set by the pages from the real screen size
    if seen in MODES:
        return seen
    return "phone" if _PHONE_UA.search(request.headers.get("User-Agent", "")) else "pc"


def check(sid, vm):
    """Raise :class:`GuiError` unless ``sid`` may use a desktop in ``vm``."""
    if not enabled():
        raise GuiError("the desktop is switched off on this server (RCONSOLE_GUI)")
    if vm not in sandbox.installed_vms(sid):
        raise GuiError(f"'{vm}' is not installed (see `vm`)")
    try:
        sandbox.resolve(sid, f"vm:{vm}")               # authorizes and refuses a locked VM
    except (sandbox.SandboxError, sandbox.NeedVmChoice) as e:
        raise GuiError(str(e)) from None
    if sandbox.family(sid, vm) != "alpine":
        raise GuiError("the experimental desktop is only available in Alpine VMs")


def _alive(rec):
    return bool(rec and rec["proc"].poll() is None)


def status(sid, vm):
    with _lock:
        rec = _desktops.get((sid, vm))
        running = _alive(rec)
    ready = False
    if running:
        try:
            fd = _socket_fd(sid, vm)
            os.close(fd)
            ready = True
        except OSError:
            pass
    return {"vm": vm, "installed": installed(sid, vm), "modes": [m for m in MODES if installed(sid, vm, m)],
            "mode": rec["mode"] if running else None, "running": running, "ready": ready,
            "viewers": rec["viewers"] if running else 0}


def alpine_vms(sid):
    return [v for v in sandbox.installed_vms(sid) if sandbox.family(sid, v) == "alpine"]


def log_path(sid, vm):
    return sandbox.vm_dir(sid, vm) / "gui.log"


def _share_assets(sid, vm):
    """A fresh per-VM copy of the theme files. The VM can write to it, so never the server's own folder."""
    dest = sandbox.vm_dir(sid, vm) / "gui-share"
    if dest.is_symlink():
        dest.unlink()
    shutil.rmtree(dest, ignore_errors=True)          # never follows links the VM may have left inside
    shutil.copytree(ASSETS, dest)
    return dest


def start(sid, vm, mode=None):
    """Turn the desktop of ``vm`` on. Returns the mode (``phone``/``pc``) that is starting.

    Without ``mode`` the caller's screen decides, falling back to whatever is installed. Asking for the
    other mode of a running desktop restarts it.
    """
    check(sid, vm)
    have = [m for m in MODES if installed(sid, vm, m)]
    if mode is None:
        kind = client_kind()
        mode = kind if kind in have or not have else have[0]
    if mode not in MODES:
        raise GuiError("choose phone or pc")
    if mode not in have:
        raise GuiError(f"the {mode} desktop is not installed in {vm}: run `vm setup gui {mode} {vm}`")
    with _lock:
        rec = _desktops.get((sid, vm))
        if _alive(rec):
            if rec["mode"] == mode:
                return mode
            stop(sid, vm)
        if sum(_alive(r) for r in _desktops.values()) >= config.GUI_MAX:
            raise GuiError(f"{config.GUI_MAX} desktop(s) are already running on this server; turn one off first")
        idle = str(config.GUI_IDLE_MIN * 60)
        spec = sandbox.argv_spec(sid, ["/bin/sh", "-c", SESSION, "gui-session", idle, mode], "/root", forced=f"vm:{vm}",
                                 extra_binds=[(str(_share_assets(sid, vm)), SHARE)])
        with open(log_path(sid, vm), "wb") as log:
            proc = subprocess.Popen(spec.argv, cwd=spec.cwd, env=spec.env, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        _desktops[(sid, vm)] = {"proc": proc, "started": time.time(), "viewers": 0, "mode": mode}
    threading.Thread(target=proc.wait, daemon=True).start()              # reap it when it closes itself
    return mode


def _kill(proc):
    for sig, wait in ((signal.SIGTERM, 3), (signal.SIGKILL, 2)):
        try:
            os.killpg(proc.pid, sig)
        except (OSError, AttributeError):
            pass
        try:
            proc.wait(wait)
        except subprocess.TimeoutExpired:
            continue
        if sig == signal.SIGKILL:
            break


def stop(sid, vm=None):
    """Turn off the desktop of ``vm`` (or all of this user's). Returns how many were running."""
    with _lock:
        keys = [k for k in _desktops if k[0] == sid and (vm is None or k[1] == vm)]
        recs = [_desktops.pop(k) for k in keys]
    n = 0
    for rec in recs:
        n += _alive(rec)
        _kill(rec["proc"])           # also when the leader already exited: children may remain
    return n


def stop_all():
    with _lock:
        sids = {k[0] for k in _desktops}
    for sid in sids:
        stop(sid)


atexit.register(stop_all)


def _socket_fd(sid, vm):
    """An ``O_PATH`` descriptor of the VM's VNC socket, opened without following any link.

    The VM controls everything below its root filesystem: a link planted there must never lead the server
    to another VM's socket (or any other socket on the host).
    """
    o_path = getattr(os, "O_PATH", 0)
    fd = os.open(sandbox.rootfs_path(sid, vm), o_path | os.O_DIRECTORY)
    try:
        for part in (*SOCK_DIR, SOCK_NAME):
            nxt = os.open(part, o_path | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        if not stat.S_ISSOCK(os.fstat(fd).st_mode):
            raise OSError("not a socket")
    except OSError:
        os.close(fd)
        raise
    return fd


def connect(sid, vm):
    fd = _socket_fd(sid, vm)
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(f"/proc/self/fd/{fd}")
        except OSError:
            s.close()
            raise
        return s
    finally:
        os.close(fd)


def bridge(ws, sid, vm):
    """Pump bytes between the browser's websocket and the VM's VNC socket until either side closes."""
    check(sid, vm)
    with _lock:
        rec = _desktops.get((sid, vm))
        if not _alive(rec):
            raise GuiError("the desktop is off")
        if rec["viewers"] >= MAX_VIEWERS:
            raise GuiError("too many viewers are connected to this desktop")
        rec["viewers"] += 1
    sock = None
    try:
        sock = connect(sid, vm)

        # Keystrokes and small screen updates must leave at once, not wait to fill a packet.
        try:
            ws.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except (AttributeError, OSError):
            pass

        def down():
            try:
                while data := sock.recv(65536):
                    ws.send(data)
            except Exception:
                pass
            finally:
                try:
                    ws.close()
                except Exception:
                    pass

        threading.Thread(target=down, daemon=True).start()
        while True:
            msg = ws.receive()
            if msg is None:
                break
            sock.sendall(msg if isinstance(msg, bytes) else msg.encode("latin-1"))
    finally:
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
        with _lock:
            rec["viewers"] -= 1
