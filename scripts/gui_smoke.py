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
script.write_text(devsetup.script("gui-all", "alpine"))
spec = sandbox.spec(SID, "@vm:alpine sh /tmp/setup-gui.sh", "/root")
import subprocess  # noqa: E402

setup = subprocess.run(spec.argv, cwd=spec.cwd, env=spec.env, timeout=600, capture_output=True, text=True)
print(setup.stdout[-4000:], setup.stderr[-2000:])
assert setup.returncode == 0, f"vm setup gui failed: {(setup.stdout + setup.stderr)[-1200:]}"
for mode in gui.MODES:
    assert gui.installed(SID, VM, mode), f"a program of the {mode} desktop is missing after `vm setup gui all`"


def run(mode, programs):
    assert gui.start(SID, VM, mode) == mode
    for _ in range(120):
        if gui.status(SID, VM)["ready"]:
            break
        time.sleep(0.5)
    assert gui.status(SID, VM)["ready"], f"{mode}: the desktop did not come up"
    time.sleep(4)
    s = gui.connect(SID, VM)
    s.settimeout(30)
    version = recv(s, 12)
    assert version.startswith(b"RFB 003."), version
    s.sendall(version)
    recv(s, recv(s, 1)[0])                    # security types
    s.sendall(b"\x01")                        # None
    assert recv(s, 4) == b"\0\0\0\0"
    s.sendall(b"\x01")                        # shared
    assert struct.unpack(">HH", recv(s, 4)) == (1280, 720)
    pixel_format = recv(s, 16)
    assert pixel_format[1] == (16 if mode == "phone" else 24), f"{mode}: colour depth {pixel_format[1]}"
    recv(s, struct.unpack(">I", recv(s, 4))[0])
    s.close()
    running = ""
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                running += Path(f"/proc/{p}/cmdline").read_bytes().decode(errors="replace") + "\n"
            except OSError:
                pass
    for name in programs:
        assert name in running, f"{mode}: {name} is not running"
    if mode == "phone":
        rc = (sandbox.rootfs_path(SID, VM) / "tmp/.rconsole-gui/openbox.xml").read_text()
        assert "<maximized>yes</maximized>" in rc and 'key="W-q"' in rc, "the phone window rules were not applied"
    else:
        home = sandbox.home_path(SID, VM)                      # /root of the VM is mounted from here
        assert "Rconsole" in (home / ".config/openbox/rc.xml").read_text(), "the theme was not applied"
        assert (home / "Desktop/terminal.desktop").exists()
    print(gui.log_path(SID, VM).read_text(errors="replace")[-1500:])
    print(f"{mode} desktop OK")


try:
    run("phone", ("openbox", "tint2"))
    run("pc", ("openbox", "tint2", "pcmanfm"))             # switching modes restarts the desktop
finally:
    gui.stop_all()
