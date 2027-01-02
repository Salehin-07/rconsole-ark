"""Experimental graphical desktop for Alpine VMs.

Xvnc (X server and VNC server in one), IceWM and PCManFM run inside the VM; the browser talks to it with
noVNC through ``/ws/gui``. Nothing listens on a network port: TCP and abstract X sockets are off and the VNC
stream is a Unix socket inside the VM's own filesystem, so one VM can never reach another VM's screen.
Off means off: no process exists until someone turns the desktop on, and Xvnc exits by itself after
``RCONSOLE_GUI_IDLE_MIN`` minutes without a viewer.
"""
import atexit
import os
import shutil
import signal
import socket
import stat
import subprocess
import threading
import time

import config
import sandbox

PROFILE = "gui"
SOCK_DIR = ("tmp", ".rconsole-gui")        # inside the VM
SOCK_NAME = "rfb.sock"
DISPLAY = ":71"
MAX_VIEWERS = 3                            # per desktop; every viewer holds a server thread
NEEDED = ("usr/bin/Xvnc", "usr/bin/icewm")

# Runs inside the VM. $1 = seconds without a viewer before the desktop closes (0 = never).
SESSION = r"""
d=/tmp/.rconsole-gui
rm -rf "$d"; mkdir -p "$d" /tmp/.X11-unix || exit 1
chmod 700 "$d"; rm -f /tmp/.X71-lock /tmp/.X11-unix/X71
export DISPLAY=:71 XDG_RUNTIME_DIR="$d"
mkdir -p /root/.icewm /root/Desktop
[ -f /root/.icewm/menu ] || cat > /root/.icewm/menu <<'M'
prog "Terminal" utilities-terminal xterm -fa Monospace -fs 11
prog "Files" system-file-manager pcmanfm
prog "Text editor" accessories-text-editor mousepad
M
[ -f /root/.icewm/toolbar ] || cp /root/.icewm/menu /root/.icewm/toolbar
for a in Terminal:xterm:utilities-terminal Files:pcmanfm:system-file-manager Editor:mousepad:accessories-text-editor; do
  n=${a%%:*}; r=${a#*:}
  [ -e "/root/Desktop/$n.desktop" ] || [ -e /root/.icewm/.rc-icons ] || printf '[Desktop Entry]\nType=Application\nName=%s\nExec=%s\nIcon=%s\n' "$n" "${r%:*}" "${r#*:}" > "/root/Desktop/$n.desktop"
done
: > /root/.icewm/.rc-icons
Xvnc :71 -rfbunixpath "$d/rfb.sock" -rfbport -1 -SecurityTypes None -nolisten tcp -nolisten local \
     -geometry 1280x720 -depth 24 -AcceptSetDesktopSize -AlwaysShared -MaxDisconnectionTime "$1" &
x=$!
trap 'kill $x 2>/dev/null' TERM INT
i=0
while [ ! -S "$d/rfb.sock" ]; do
  kill -0 $x 2>/dev/null || exit 1
  i=$((i+1)); [ $i -gt 120 ] && { kill $x; exit 1; }
  sleep 0.25 2>/dev/null || sleep 1
done
icewm & w=$!
pcmanfm --desktop >/dev/null 2>&1 & f=$!
wait $x
kill $w $f 2>/dev/null
rm -rf "$d"
"""


class GuiError(Exception):
    pass


_lock = threading.RLock()
_desktops = {}          # (sid, vm) -> {"proc", "started", "viewers"}


def enabled():
    return bool(config.GUI) and os.name == "posix"


def installed(sid, vm):
    root = sandbox.rootfs_path(sid, vm)
    try:
        return all(sandbox.resolve_in_root(root, "/" + p)[0].exists() for p in NEEDED)
    except OSError:
        return False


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
    return {"vm": vm, "installed": installed(sid, vm), "running": running, "ready": ready,
            "viewers": rec["viewers"] if running else 0}


def alpine_vms(sid):
    return [v for v in sandbox.installed_vms(sid) if sandbox.family(sid, v) == "alpine"]


def log_path(sid, vm):
    return sandbox.vm_dir(sid, vm) / "gui.log"


def start(sid, vm):
    """Turn the desktop of ``vm`` on (a no-op when it already runs). Returns quickly."""
    check(sid, vm)
    if not installed(sid, vm):
        raise GuiError(f"the desktop is not installed in {vm}: run `vm setup gui {vm}`")
    with _lock:
        if _alive(_desktops.get((sid, vm))):
            return
        if sum(_alive(r) for r in _desktops.values()) >= config.GUI_MAX:
            raise GuiError(f"{config.GUI_MAX} desktop(s) are already running on this server; turn one off first")
        idle = str(config.GUI_IDLE_MIN * 60)
        spec = sandbox.argv_spec(sid, ["/bin/sh", "-c", SESSION, "gui-session", idle], "/root", forced=f"vm:{vm}")
        nice = shutil.which("nice")
        argv = ([nice, "-n", "5"] if nice else []) + list(spec.argv)      # the server and terminals go first
        with open(log_path(sid, vm), "wb") as log:
            proc = subprocess.Popen(argv, cwd=spec.cwd, env=spec.env, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        _desktops[(sid, vm)] = {"proc": proc, "started": time.time(), "viewers": 0}
    threading.Thread(target=proc.wait, daemon=True).start()              # reap it when it closes itself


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
