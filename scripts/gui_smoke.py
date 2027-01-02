"""Real-Alpine smoke test of the desktop (needs network and proot; CI only): install, start, speak VNC, resize, stop."""
import os
import struct
import sys
import tempfile
import time
import traceback
from pathlib import Path

os.environ["RCONSOLE_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import devsetup  # noqa: E402
import gui  # noqa: E402
import sandbox  # noqa: E402

SID, VM = "ci", "alpine"


def report(kind, exc, tb):
    """Put the failure in a GitHub annotation, with the end of the desktop's log, so it is readable via the API."""
    text = "".join(traceback.format_exception(kind, exc, tb))[-1500:]
    try:
        text += "\n--- gui.log ---\n" + gui.log_path(SID, VM).read_text(errors="replace")[-2000:]
    except OSError:
        pass
    print("::error::" + text.replace("%", "%25").replace("\r", "").replace("\n", "%0A"))
    sys.__excepthook__(kind, exc, tb)


sys.excepthook = report


def recv(s, n):
    data = b""
    while len(data) < n:
        part = s.recv(n - len(data))
        assert part, "the VNC server closed the connection"
        data += part
    return data


sandbox.install(SID, "alpine", wait=True)
assert VM in sandbox.installed_vms(SID), sandbox.install_state(SID, VM)
script = sandbox.rootfs_path(SID, VM) / "tmp" / "setup-gui.sh"
script.write_text(devsetup.script("gui", "alpine"))
spec = sandbox.spec(SID, "@vm:alpine sh /tmp/setup-gui.sh", "/root")
import subprocess  # noqa: E402

setup = subprocess.run(spec.argv, cwd=spec.cwd, env=spec.env, timeout=600, capture_output=True, text=True)
print(setup.stdout[-4000:], setup.stderr[-2000:])
assert setup.returncode == 0, f"vm setup gui failed: {(setup.stdout + setup.stderr)[-1200:]}"
assert gui.installed(SID, VM), "a desktop program is missing after `vm setup gui`"
gui.start(SID, VM)
try:
    for _ in range(120):
        if gui.status(SID, VM)["ready"]:
            break
        time.sleep(0.5)
    assert gui.status(SID, VM)["ready"], gui.log_path(SID, VM).read_text(errors="replace")
    time.sleep(3)
    s = gui.connect(SID, VM)
    s.settimeout(30)
    version = recv(s, 12)
    assert version.startswith(b"RFB 003."), version
    s.sendall(version)
    recv(s, recv(s, 1)[0])                    # security types
    s.sendall(b"\x01")                        # None
    assert recv(s, 4) == b"\0\0\0\0"
    s.sendall(b"\x01")                        # shared
    width, height = struct.unpack(">HH", recv(s, 4))
    recv(s, 16)
    recv(s, struct.unpack(">I", recv(s, 4))[0])
    assert (width, height) == (1280, 720), (width, height)
    log = gui.log_path(SID, VM).read_text(errors="replace")
    print(log[-3000:])
    for name in ("openbox", "tint2", "pcmanfm"):
        assert any(name in Path(f"/proc/{p}/cmdline").read_bytes().decode(errors="replace")
                   for p in os.listdir("/proc") if p.isdigit()), f"{name} is not running"
    s.close()
    root = sandbox.rootfs_path(SID, VM) / "root"
    assert "Rconsole" in (root / ".config/openbox/rc.xml").read_text(), "the theme was not applied"
    assert (root / "Desktop/terminal.desktop").exists()
    print("desktop OK")
finally:
    gui.stop_all()
