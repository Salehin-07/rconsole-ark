"""Execution targets for rconsole: the real host, or one of the user's VMs.

Every place that runs a command (line passthrough, background jobs, PTY
sessions, hosted apps, the AI agent) and every place that touches files (file
APIs, editor, file manager) goes through this module. It is the **single
choke point for authorization**, so a client can never reach the host by
bypassing the command interpreter (e.g. by opening the terminal websocket with
an arbitrary command).

Targets
-------
``host``      The machine rconsole runs on, with the privileges of the server
              process. Admin-only (``RCONSOLE_ALLOW_USER_HOST=1`` relaxes it).
``vm:<id>``   One of the user's **Linux environments** (PRoot, not true virtual machines) — a Linux root filesystem
              (alpine, debian, ubuntu, kali, ...) run under
              `proot <https://proot-me.github.io/>`_. Inside it the user is
              ``root`` and may install any package — no host privileges
              needed, so it works on locked-down platforms such as Render.

A user can have **several VMs at once** (one per system). Each has its own root
filesystem, its own ``/root`` home and its own packages; they share nothing.
Layout::

    <data>/vm/<user>/<id>/{rootfs/, home/, distro.json, .ready}

Which VM plain commands use is the user's *active* VM. With exactly one VM it is
chosen automatically; with several, the user picks (:class:`NeedVmChoice` makes
the client show a picker) and the choice is remembered.

The VM is a user-space compatibility layer, **not a hard security boundary**: guest
processes run as the server's uid. Each VM gets its own PID namespace (see
:mod:`pidns`) where the host allows it, so processes of different VMs and users cannot
see or signal each other; where it does not, they share the server's PID space and
``/proc`` is limited to harmless system files. Only create accounts for people you
trust; use one container per tenant for hostile multi-tenancy.

Command prefix
--------------
A command string may start with ``@host``, ``@vm`` (the active VM) or
``@vm:<id>`` (a specific VM) to force a target (used by ``vm shell``); the prefix
is authorized exactly like the mode itself.
"""
import functools
import hashlib
import json
import os
import platform
import posixpath
import re
import shutil
import sys
import tarfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

import auth
import config
import distros
import guestshims
import pidns
import procview
import state
import vmlayer

HOST = "host"
VM = "vm"

ROOTFS_DIRNAME = "rootfs"
HOME_DIRNAME = "home"
APPS_DIRNAME = "apps"               # <vm>/apps is mounted at /home/apps inside the VM
VM_APPS = "/home/apps"
READY_MARKER = ".ready"
VM_HOME = "/root"                  # the VM user's $HOME (what `cd ~` goes to)
VM_START = "/home"                 # where a VM terminal/command starts when no directory is given

# Static proot build published by the proot project (x86_64 only). On x86-64 we
# always prefer this exact, tested build over whatever a distro packages: older
# distro proots (e.g. Ubuntu's 5.1.0) lack flags and handle new glibc poorly.
PROOT_URL = "https://github.com/proot-me/proot/releases/download/v5.5.0/proot"
PROOT_SHA256 = "db185300a9daabbce86aca7632d8c7fdc4249f6f153171954013b70c5f491ec0"

MAX_DOWNLOAD = 400 * 1024 * 1024
DISTRO_FILE = "distro.json"
# Where `curl ... | sh` installers put things (uv, pipx -> ~/.local/bin, rustup ->
# ~/.cargo/bin, bun, go, npm -g, deno). They tell you to `source` an env file or
# restart your shell; line-mode commands never read shell rc files, so these
# directories are simply always on PATH.
USER_BIN_DIRS = ("/root/.local/bin", "/root/.cargo/bin", "/root/.bun/bin", "/root/go/bin",
                 "/root/.npm-global/bin", "/root/.deno/bin")
SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/games:/usr/local/games"
# Debian-family /etc/profile resets root's PATH without the games dirs (`sl`, `cowsay`, `fortune`
# install there), so login shells append them again.
# The same folders for interactive windows and login shells: /etc/profile (Alpine, Debian) *replaces*
# PATH there, so bun, uv, cargo ... were "not found" although line-mode commands saw them.
USER_PATH_SNIPPET = ('for _d in %s; do case ":$PATH:" in *":$_d:"*) ;; *) PATH="$_d:$PATH" ;; esac; done; '
                     'unset _d; export PATH\n' % " ".join(reversed(USER_BIN_DIRS)))
GAMES_PATH_SNIPPET = ('case ":$PATH:" in *:/usr/games:*) ;; *) PATH="$PATH:/usr/games:/usr/local/games"; export PATH ;; esac\n')
ENV_FILE = ".rconsole_env"
# systemd's postinst runs `journalctl --update-catalog`. Inside a VM there is no real /proc mount and
# the catalog files are not usable, so it prints "/proc/ is not mounted ... Failed to update catalog".
# There is no journal in a VM anyway, so that one call is skipped; everything else runs the real binary.
JOURNALCTL_SHIM_TEXT = """#!/bin/sh
# Managed by rconsole: no journal exists in a VM, so rebuilding its message catalog is a no-op.
for _a; do
  [ "$_a" = "--update-catalog" ] && exit 0
done
for _j in /usr/bin/journalctl /bin/journalctl; do
  [ -x "$_j" ] && exec "$_j" "$@"
done
echo "journalctl: command not found" >&2
exit 127
"""
# Arch's pacman refuses to install anything until its signing keyring exists, and a fresh image has
# none. This wrapper (first in PATH, the real one stays at /usr/bin/pacman) sets the keys up once,
# the first time a command that downloads or installs packages is run.
PACMAN_SHIM_TEXT = """#!/bin/sh
# Managed by rconsole: sets up pacman's signing keys on first use, then runs the real pacman.
case "$1" in
  -S*|-U*|--sync|--upgrade)
    if [ ! -d /etc/pacman.d/gnupg/private-keys-v1.d ] || [ ! -s /etc/pacman.d/gnupg/trustdb.gpg ]; then
      if [ ! -e /dev/fd/0 ]; then
        echo "pacman: the signing keys are not set up yet and this VM cannot create them itself." >&2
        echo "Ask an admin to run:  vm update arch   (it creates them), then retry." >&2
        exit 1
      fi
      echo "==> First use: creating pacman's signing keys (one time, up to a minute)" >&2
      /usr/bin/pacman-key --init >&2 || exit 1
      _k=$(ls /usr/share/pacman/keyrings/*.gpg 2>/dev/null | sed 's#.*/##; s#[.]gpg$##')
      /usr/bin/pacman-key --populate $_k >&2 || exit 1
    fi ;;
esac
exec /usr/bin/pacman "$@"
"""
# Hooks that talk to systemd/udev (message catalog, hardware database, daemon reload) cannot work in
# a VM (no PID 1, no real /proc, no udev). Same-named files in /etc/pacman.d/hooks replace the
# system ones, so each is turned into a no-op.
PACMAN_NOOP_HOOKS = {
    "30-systemd-catalog.hook": "usr/lib/systemd/catalog/*",
    "30-systemd-hwdb.hook": "usr/lib/udev/hwdb.d/*",
    "30-systemd-udev-reload.hook": "usr/lib/udev/rules.d/*",
    "30-systemd-daemon-reload-system.hook": "usr/lib/systemd/system/*",
    "30-systemd-daemon-reload-user.hook": "usr/lib/systemd/user/*",
}
PACMAN_NOOP_HOOK_TEXT = """# Managed by rconsole: this hook cannot work inside a VM, so it does nothing.
[Trigger]
Operation = Install
Operation = Upgrade
Operation = Remove
Type = Path
Target = {target}

[Action]
Description = Skipped inside an rconsole VM
When = PostTransaction
Exec = /usr/bin/true
"""
# /dev is the host's (read-only for us) inside a VM, and it already has fd/stdin/stdout/stderr. Login
# scripts (Kali's) that try to re-create those links would print "Permission denied" on every command.
# udev's install script rebuilds the hardware database (`systemd-hwdb update`); writing it fails with
# "Function not implemented" under proot, and a VM has no hardware to describe, so that call is skipped.
HWDB_SHIM_TEXT = """#!/bin/sh
# Managed by rconsole: no hardware database is needed (or writable) in a VM, so `update` is a no-op.
for _a; do
  case "$_a" in update|--update|-u) exit 0 ;; esac
done
for _j in /usr/bin/systemd-hwdb /bin/systemd-hwdb /usr/lib/systemd/systemd-hwdb; do
  [ -x "$_j" ] && exec "$_j" "$@"
done
echo "systemd-hwdb: command not found" >&2
exit 127
"""
UDEVADM_SHIM_TEXT = """#!/bin/sh
# Managed by rconsole: `udevadm hwdb --update` is a no-op in a VM; everything else is the real udevadm.
if [ "$1" = "hwdb" ]; then
  for _a; do
    case "$_a" in --update|-u) exit 0 ;; esac
  done
fi
for _j in /usr/bin/udevadm /bin/udevadm; do
  [ -x "$_j" ] && exec "$_j" "$@"
done
echo "udevadm: command not found" >&2
exit 127
"""
PS_SHIM_TEXT = """#!/bin/sh
# rconsole: busybox ps (Alpine) refuses to run without /proc/self ("do this: mount -t proc proc /proc"), which a
# VM without its own PID namespace cannot have. There, list this VM's processes from its own /proc view.
if [ -e /proc/self ]; then
  for p in /bin/ps /usr/bin/ps; do [ -x "$p" ] && exec "$p" "$@"; done
fi
u=$(id -u 2>/dev/null); [ "$u" = 0 ] && u=root
printf '%5s %-8s %5s  %s\\n' PID USER TIME COMMAND
for d in /proc/[0-9]*; do
  [ -r "$d/stat" ] || continue
  pid=${d#/proc/}
  st=$(cat "$d/stat" 2>/dev/null) || continue
  rest=${st##*) }
  set -- $rest
  t=$(( (${12:-0} + ${13:-0}) / 100 ))
  cmd=$(tr '\\0' ' ' < "$d/cmdline" 2>/dev/null)
  if [ -z "$cmd" ]; then c=${st#*(}; cmd="[${c%%)*}]"; fi
  printf '%5s %-8s %2d:%02d  %s\\n' "$pid" "$u" $((t / 60)) $((t % 60)) "$cmd"
done
"""

TOP_SHIM_TEXT = """#!/bin/sh
# rconsole: busybox top (Alpine) refuses to run without /proc/self. Without it, show this VM's own processes
# from its built /proc. Options: -n COUNT (number of refreshes), -d SECONDS (delay), -b (no screen clearing).
if [ -e /proc/self ]; then
  for p in /bin/top /usr/bin/top; do [ -x "$p" ] && exec "$p" "$@"; done
fi
n=0; delay=3; batch=0
while [ $# -gt 0 ]; do
  case "$1" in
    -n) n=$2; shift;; -d) delay=$2; shift;; -b) batch=1;;
    -n[0-9]*) n=${1#-n};; -d[0-9]*) delay=${1#-d};;
  esac
  shift
done
i=0
while :; do
  [ "$batch" = 1 ] || printf '\\033[H\\033[2J'
  read -r up _ < /proc/uptime 2>/dev/null
  read -r l1 l2 l3 _ < /proc/loadavg 2>/dev/null
  printf 'up %ss  load average: %s %s %s\\n' "${up%%.*}" "$l1" "$l2" "$l3"
  awk '/^MemTotal/{t=$2} /^MemAvailable/{a=$2} END{printf "Mem: %d kB total, %d kB available\\n", t, a}' /proc/meminfo 2>/dev/null
  echo
  /usr/local/bin/ps
  i=$((i + 1))
  [ "$n" -gt 0 ] && [ "$i" -ge "$n" ] && break
  sleep "$delay"
done
"""

LN_SHIM_TEXT = """#!/bin/sh
# Managed by rconsole: skip re-creating the standard /dev links that already exist.
for _last; do :; done
case "$_last" in
  /dev/fd|/dev/stdin|/dev/stdout|/dev/stderr)
    if [ -e "$_last" ] || [ -L "$_last" ]; then exit 0; fi ;;
esac
exec /bin/ln "$@"
"""
# Read by every non-interactive bash (BASH_ENV): makes `vm run`, plain commands and
# scripts see what a login shell would — e.g. PATH lines installers append to
# ~/.profile — once per process tree.
ENV_FILE_TEXT = """# Managed by rconsole: lets non-interactive commands see your login profile.
# Put PATH/exports in ~/.profile (or ~/.bash_profile) and they apply everywhere.
if [ -z "$RCONSOLE_PROFILE_LOADED" ]; then
  export RCONSOLE_PROFILE_LOADED=1
  for _rc_f in "$HOME/.bash_profile" "$HOME/.bash_login" "$HOME/.profile"; do
    if [ -r "$_rc_f" ]; then . "$_rc_f" >/dev/null 2>&1; break; fi
  done
  unset _rc_f
fi
""" + USER_PATH_SNIPPET + GAMES_PATH_SNIPPET
SAFE_PROC_FILES = procview.SAFE_ENTRIES   # harmless /proc entries every VM gets (Kali's login scripts read random/uuid)
CACHE_KEEP = 4                      # downloaded rootfs tarballs kept for reuse
TOOLS_SRC = config.HERE / "vmtools" / "rfetch.sh"
# VMs without a PID namespace have no /proc/self, which Bun (and tools built with it) cannot do without.
# This small library answers those calls; see vmtools/procfd.c.
PROCFD_GUEST = "/usr/local/lib/rconsole/procfd.so"
_VM_ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,31}\Z")


class SandboxError(Exception):
    """A command or path could not be mapped onto a target."""


class PermissionDenied(SandboxError):
    """The user is not allowed to use the requested target."""


class NeedVmChoice(Exception):
    """The user must choose which system to use (or install one) first.

    Deliberately *not* a :class:`SandboxError`: commands that swallow
    SandboxError to print a message let this one through, and the interpreter
    turns it into a picker (dropdown) in the browser instead of a dead-end error.
    """

    def __init__(self, vms=(), empty=False):
        self.vms = list(vms)
        self.empty = empty
        super().__init__("no VM installed yet" if empty else
                         "several systems are installed — choose one")


@dataclass
class Spec:
    """How to launch a process: argv + working directory + environment."""
    argv: list
    cwd: str
    env: dict
    mode: str = HOST
    vm: str = ""                          # which VM when mode == VM
    note: str = field(default="", repr=False)


@dataclass(frozen=True)
class Target:
    mode: str
    vm: str = ""


# --------------------------------------------------------------------- helpers
def _safe(sid):
    """Filesystem-safe directory name for a username."""
    s = re.sub(r"[^A-Za-z0-9._-]", "_", str(sid))
    return "_" + s if s.startswith(".") or not s else s


def user_dir(sid):
    """Directory holding all of one user's VMs."""
    return config.VM_DIR / _safe(sid)


def _valid_vm_id(vm):
    return bool(vm and _VM_ID_RE.match(vm))


def vm_dir(sid, vm):
    if not _valid_vm_id(vm):
        raise SandboxError(f"bad VM name '{vm}'")
    return user_dir(sid) / vm


def rootfs_path(sid, vm=None):
    return vm_dir(sid, vm or _any_vm(sid)) / ROOTFS_DIRNAME


def home_path(sid, vm=None):
    return vm_dir(sid, vm or _any_vm(sid)) / HOME_DIRNAME


def mount_point(sid, vm):
    """Make sure the guest has a ``/home/apps`` folder for the VM's apps to appear in."""
    spot = resolve_in_root(rootfs_path(sid, vm), VM_APPS)[0]
    spot.mkdir(parents=True, exist_ok=True)


def supported():
    """The VM needs Linux (proot uses ptrace)."""
    return config.VM_ENABLED and sys.platform.startswith("linux")


def is_admin(sid):
    return auth.is_admin(sid)


# ----------------------------------------------------------- which VMs exist
_migrated = set()
_migrate_lock = threading.Lock()


def _migrate_legacy(sid):
    """Move a pre-multi-VM install (``<user>/rootfs``) into ``<user>/<id>/``."""
    with _migrate_lock:
        if sid in _migrated:
            return
        _migrated.add(sid)
        base = user_dir(sid)
        if not (base / ROOTFS_DIRNAME).is_dir():
            return
        try:
            meta = json.loads((base / DISTRO_FILE).read_text())
            vm = meta.get("id") or "alpine"
        except (OSError, ValueError):
            vm = "alpine"
        if not _valid_vm_id(vm):
            vm = "alpine"
        dest = base / vm
        if dest.exists():
            return
        dest.mkdir(parents=True)
        for name in (ROOTFS_DIRNAME, HOME_DIRNAME, DISTRO_FILE, READY_MARKER):
            if (base / name).exists() or (base / name).is_symlink():
                os.replace(base / name, dest / name)


def installed_vms(sid):
    """Ids of the user's installed VMs, oldest first."""
    _migrate_legacy(sid)
    base = user_dir(sid)
    found = []
    try:
        entries = list(base.iterdir())
    except OSError:
        return []
    for d in entries:
        if d.is_dir() and _valid_vm_id(d.name) and (d / READY_MARKER).exists() \
                and (d / ROOTFS_DIRNAME).is_dir():
            try:
                stamp = json.loads((d / DISTRO_FILE).read_text()).get("installed_at", 0)
            except (OSError, ValueError):
                stamp = int((d / READY_MARKER).stat().st_mtime)
            found.append((stamp, d.name))
    return [name for _, name in sorted(found)]


def installed(sid, vm=None):
    """Is ``vm`` installed (or, with no argument, is *any* VM installed)?"""
    vms = installed_vms(sid)
    return (vm in vms) if vm else bool(vms)


def _any_vm(sid):
    """A VM to use when the caller did not name one: active, else the first."""
    vm = active_vm(sid) or (installed_vms(sid) or [None])[0]
    if not vm:
        raise SandboxError("no VM installed yet")
    return vm


def active_vm(sid):
    """The VM plain commands use, or ``None`` if the user has to choose."""
    vms = installed_vms(sid)
    pref = state.get_vm(sid)
    if pref in vms:
        return pref
    return vms[0] if len(vms) == 1 else None


# ----------------------------------------------------------------------- modes
def host_allowed(sid):
    return is_admin(sid) or config.ALLOW_USER_HOST


def effective_mode(sid):
    """Return the target kind (``host``/``vm``) commands for ``sid`` will use."""
    if not host_allowed(sid):
        return VM
    pref = state.get_mode(sid)
    if pref in (HOST, VM):
        return pref
    return config.DEFAULT_ADMIN_MODE if is_admin(sid) else VM


def current_target(sid):
    """``"host"``, ``"vm:<id>"``, or ``None`` when a choice is pending."""
    if effective_mode(sid) == HOST:
        return HOST
    vm = active_vm(sid)
    return f"vm:{vm}" if vm else None


def set_mode(sid, mode, vm=None):
    """Persist the preferred target. Returns ``(ok, message)``."""
    mode = (mode or "").lower()
    if mode not in (HOST, VM):
        return False, "mode must be 'host' or 'vm'"
    if mode == HOST and not host_allowed(sid):
        return False, "host access is restricted to admins"
    if mode == VM:
        if not supported():
            return False, "the VM is unavailable (needs Linux and RCONSOLE_VM=1)"
        vms = installed_vms(sid)
        if vm:
            if vm not in vms:
                have = ", ".join(vms) or "none"
                return False, f"'{vm}' is not installed (installed: {have}). Try `vm list`."
            state.set_vm(sid, vm)
        elif len(vms) > 1 and state.get_vm(sid) not in vms:
            return False, ("several systems are installed: choose one, e.g. "
                           f"`vm mode vm {vms[0]}` (installed: {', '.join(vms)}).")
    state.set_mode(sid, mode)
    return True, None


def set_target(sid, target):
    """Switch to ``"host"`` or ``"vm:<id>"`` (used by the browser dropdown)."""
    if target == HOST:
        return set_mode(sid, HOST)
    if target and target.startswith("vm:"):
        return set_mode(sid, VM, target[3:])
    return False, "target must be 'host' or 'vm:<name>'"


def target_label(sid):
    """Short name shown in the prompt: ``rconsole`` for the host, else the VM."""
    cur = current_target(sid)
    if cur is None:
        return "choose-vm"
    return "rconsole" if cur == HOST else cur[3:]


def default_cwd(sid, mode=None):
    mode = mode or effective_mode(sid)
    return VM_START if mode == VM else state.default_cwd()


def reset_cwds(sid):
    """After a target switch, put every tab back in a valid directory."""
    sess = state.get_session(sid)
    if not sess:
        return
    cwd = default_cwd(sid)
    with state.STATE_LOCK:
        for tab in sess["tabs"].values():
            tab["cwd"] = cwd
    state.save_now(sid)


# --------------------------------------------------------------- authorization
_TARGET_RE = re.compile(r"^@(host|vm(?::[A-Za-z0-9._-]{1,32})?)(?:\s+(.*))?$", re.S)


def parse_target(cmd):
    """Split a leading ``@host`` / ``@vm`` / ``@vm:<id>`` marker.

    Returns ``(forced, rest)``; ``forced`` is ``None``, ``"host"``, ``"vm"`` or
    ``"vm:<id>"``.
    """
    cmd = cmd or ""
    m = _TARGET_RE.match(cmd)
    if not m:
        return None, cmd
    return m.group(1), (m.group(2) or "").lstrip()


def resolve(sid, forced=None):
    """Decide the :class:`Target` for a launch and enforce authorization.

    Raises :class:`PermissionDenied`, :class:`SandboxError`, or
    :class:`NeedVmChoice` (the user must pick a system first).
    """
    vm = None
    if forced and forced.startswith("vm:"):
        mode, vm = VM, forced[3:]
    else:
        mode = forced or effective_mode(sid)
    if mode == HOST:
        if not host_allowed(sid):
            raise PermissionDenied(
                "host access is restricted to admins. "
                "Use your VM instead: `vm install`, then `vm shell`.")
        return Target(HOST)
    _require_supported()
    vms = installed_vms(sid)
    if vm is None:
        vm = active_vm(sid)
        if vm is None:
            if not vms and installing(sid):
                raise SandboxError("your VM is still installing; check `vm status`.")
            raise NeedVmChoice(vms, empty=not vms)
    elif vm not in vms:
        have = ", ".join(vms) or "none"
        raise SandboxError(f"VM '{vm}' is not installed (installed: {have}). See `vm list`.")
    reason = busy_reason(sid, vm)
    if reason:
        raise SandboxError(reason)
    _ensure_pinned_proot()
    if not find_proot():
        raise SandboxError("proot is missing. Run `vm install` to fetch it.")
    sync_guest_tools(sid, vm)
    return Target(VM, vm)


def resolve_target(sid, forced=None):
    """Like :func:`resolve` but returns just the kind (``host``/``vm``)."""
    return resolve(sid, forced).mode


def _ensure_pinned_proot():
    """Existing deployments may only have a distro proot, which is too old for
    newer systems (Ubuntu 26.04's Rust coreutils fail under it). Fetch the pinned
    build once; fall back to whatever proot exists if the download fails."""
    if distros.machine() in ("x86_64", "amd64") and not os.environ.get("RCONSOLE_VM_PROOT") \
            and not _pinned_proot().is_file():
        try:
            ensure_proot()
        except SandboxError:
            pass


def _require_supported():
    if not supported():
        raise SandboxError("the VM is unavailable on this server "
                           "(needs Linux and RCONSOLE_VM=1).")


# ----------------------------------------------------------------- proot setup
_proot_lock = threading.Lock()
_no_seccomp = False
_NO_SECCOMP_MARKER = config.VM_DIR / ".no-seccomp"


def _seccomp_off():
    """proot's seccomp acceleration is disabled (probe found it unsupported).

    Remembered on disk, so a restart keeps using the setting that worked."""
    return _no_seccomp or bool(os.environ.get("PROOT_NO_SECCOMP")) \
        or _NO_SECCOMP_MARKER.exists()


def _pinned_proot():
    return config.VM_DIR / "bin" / "proot"


def find_proot():
    """The proot to run: explicit override, then our pinned build, then the system's."""
    cands = [os.environ.get("RCONSOLE_VM_PROOT"), str(_pinned_proot())]
    if distros.machine() not in ("x86_64", "amd64"):
        cands.append(shutil.which("proot"))
    else:
        cands.append(shutil.which("proot"))   # last resort until the pinned one is fetched
    for cand in cands:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


@functools.lru_cache(maxsize=4)
def proot_version(proot):
    """Best-effort version string of a proot binary (for `vm doctor`)."""
    import subprocess
    try:
        p = subprocess.run([proot, "--version"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    text = (p.stdout or "") + (p.stderr or "")
    m = re.search(r"\bv?(\d+\.\d+(?:\.\d+)?)", text)
    return m.group(1) if m else "unknown"


@functools.lru_cache(maxsize=8)
def proot_supports(proot, flag):
    """Does this proot build know ``flag``? (Distro packages can be old: Ubuntu
    24.04 ships 5.1.0, which lacks ``--kill-on-exit``.)"""
    import subprocess
    try:
        p = subprocess.run([proot, "--help"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return flag in (p.stdout or "") + (p.stderr or "")


def _download(url, dest, sha256=None, progress=None):
    """Stream ``url`` to ``dest`` (atomically), verifying ``sha256`` if given."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + f".part{os.getpid()}")
    h = hashlib.sha256()
    try:
        with requests.get(url, stream=True, timeout=(10, 60)) as r:
            r.raise_for_status()
            total = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    total += len(chunk)
                    if total > MAX_DOWNLOAD:
                        raise SandboxError("download too large; aborting")
                    h.update(chunk)
                    f.write(chunk)
                    if progress:
                        progress(total)
        if sha256 and h.hexdigest() != sha256.lower():
            raise SandboxError(
                f"checksum mismatch for {url} (expected {sha256[:12]}…, "
                f"got {h.hexdigest()[:12]}…)")
        os.replace(tmp, dest)
    except requests.RequestException as e:
        raise SandboxError(f"download failed: {e}") from e
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return dest


def ensure_proot():
    """Return a usable proot path, downloading the pinned static build if needed.

    On x86-64 the pinned, tested build is preferred over a distro package; on
    other CPUs a system ``proot`` (``apt/apk install proot``) must be present.
    """
    with _proot_lock:
        override = os.environ.get("RCONSOLE_VM_PROOT")
        if override and os.access(override, os.X_OK):
            return override
        if distros.machine() not in ("x86_64", "amd64"):
            found = find_proot()
            if found:
                return found
            raise SandboxError(
                f"no prebuilt proot for {os.uname().machine}. Install it with "
                "your package manager (apt/apk install proot) or set "
                "RCONSOLE_VM_PROOT.")
        dest = _pinned_proot()
        if not (dest.is_file() and os.access(dest, os.X_OK)):
            _download(PROOT_URL, dest, PROOT_SHA256)
            os.chmod(dest, 0o755)
        return str(dest)


def parse_alpine_release(text, flavor="alpine-minirootfs"):
    """Pick ``(file, sha256)`` for ``flavor`` from Alpine's latest-releases.yaml."""
    try:
        return distros.parse_alpine_release(text, flavor)
    except distros.DistroError as e:
        raise SandboxError(str(e)) from e


def _prune_cache(cache, keep):
    """Keep the newest few tarballs (and ``keep``); older ones just waste disk."""
    files = sorted((p for p in cache.glob("*") if p.is_file() and ".part" not in p.name),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    for p in files[CACHE_KEEP:]:
        if p != keep:
            p.unlink(missing_ok=True)


def _fetch_rootfs(distro, release, progress=None):
    """Return ``(tarball_path, label)`` for a verified root filesystem (cached).

    ``RCONSOLE_VM_ROOTFS_URL`` (+ optional ``RCONSOLE_VM_ROOTFS_SHA256``)
    overrides the catalog, e.g. for air-gapped mirrors and tests.
    """
    cache = config.VM_DIR / "cache"
    override = os.environ.get("RCONSOLE_VM_ROOTFS_URL")
    if override:
        name = re.sub(r"[^A-Za-z0-9._-]", "_", override.rsplit("/", 1)[-1]) or "rootfs.tar.gz"
        dest = cache / name
        want = os.environ.get("RCONSOLE_VM_ROOTFS_SHA256")
        if dest.exists() and (not want or _sha256_file(dest) == want.lower()):
            return dest, distro.name
        return _download(override, dest, want, progress), distro.name
    try:
        src = distros.resolve(distro, release)
    except distros.DistroError as e:
        raise SandboxError(str(e)) from e
    dest = cache / src.filename
    if not (dest.exists() and _sha256_file(dest) == src.sha256):
        _download(src.url, dest, src.sha256, progress)
    _prune_cache(cache, keep=dest)
    return dest, src.label


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_filter(member, dest):
    """tarfile filter: safe paths, no device nodes, always owner-writable."""
    member = tarfile.tar_filter(member, dest)
    if member is None or member.isdev():
        return None
    if member.isdir():
        return member.replace(mode=member.mode | 0o700)
    if member.isfile():
        return member.replace(mode=member.mode | 0o600)
    return member


def _flatten_single_dir(target):
    """Some tarballs (Kali NetHunter) wrap the system in one top-level folder."""
    kids = list(Path(target).iterdir())
    if len(kids) == 1 and kids[0].is_dir() and not (Path(target) / "etc").exists():
        inner = kids[0]
        for item in list(inner.iterdir()):
            os.replace(item, Path(target) / item.name)
        inner.rmdir()


def _extract(tarball, target):
    target = Path(target)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    with tarfile.open(tarball) as tf:
        tf.extractall(target, filter=_extract_filter)
    _flatten_single_dir(target)


# ------------------------------------------------------------------ installing
_installs = {}                   # (sid, vm) -> {"state": ..., "message": ...}
_tl = threading.local()          # ._restorer is True on the thread that is rebuilding VMs (it may use a locked VM)
_restoring = {}                  # (sid, vm) -> progress text, while a restore rebuilds that VM
_installs_lock = threading.Lock()


def install_state(sid, vm):
    """State of one VM: ``installing`` / ``updating`` / ``failed`` / ``ready`` / ``absent``."""
    with _installs_lock:
        rec = dict(_installs.get((sid, vm)) or {})
    if rec.get("state") in ("installing", "updating", "failed", "working"):
        return rec
    with _installs_lock:
        msg = _restoring.get((sid, vm))
    if msg is not None:
        return {"state": "restoring", "message": msg}
    return {"state": "ready" if installed(sid, vm) else "absent", "message": ""}


def installing(sid):
    """Names of this user's VMs that are being installed right now."""
    with _installs_lock:
        return [vm for (s, vm), rec in _installs.items()
                if s == sid and rec.get("state") == "installing"]


def updating(sid):
    """Names of this user's VMs that ``vm update`` is working on (they are locked)."""
    with _installs_lock:
        return [vm for (s, vm), rec in _installs.items()
                if s == sid and rec.get("state") == "updating"]


def any_updating():
    """Is any user's VM being updated right now? (the server must not restart mid-update)"""
    with _installs_lock:
        return any(rec.get("state") == "updating" for rec in _installs.values())


def working(sid):
    """Names of this user's VMs locked by a snapshot, restore-from-snapshot or clone (see :mod:`vmsnap`)."""
    with _installs_lock:
        return [vm for (s, vm), rec in _installs.items()
                if s == sid and rec.get("state") == "working"]


def busy_reason(sid, vm):
    """Why ``vm`` cannot be used right now (installing / updating), or ``None``."""
    st = install_state(sid, vm)["state"]
    if st == "installing":
        return f"{vm} is still installing; check `vm status`."
    if st == "restoring":
        if getattr(_tl, "restorer", False):
            return None
        return (f"{vm} is being restored from your backup ({install_state(sid, vm)['message']}); "
                "it is locked until its packages are back (`vm status` shows progress).")
    if st == "updating":
        return (f"{vm} is being updated and is locked until it finishes (`vm status` shows "
                f"progress). Use another system meanwhile, e.g. `vm use <name>`.")
    if st == "working":
        if getattr(_tl, "restorer", False):
            return None
        return (f"{vm} is busy ({install_state(sid, vm)['message']}) and locked until that finishes "
                f"(`vm status` shows progress). Use another system meanwhile, e.g. `vm use <name>`.")
    return None


def _set_install(sid, vm, st, msg=""):
    with _installs_lock:
        _installs[(sid, vm)] = {"state": st, "message": msg}


def _clear_install(sid, vm):
    with _installs_lock:
        _installs.pop((sid, vm), None)


def distro_info(sid, vm=None):
    """What a VM was built from (``None`` if it is not installed)."""
    vm = vm or active_vm(sid) or (installed_vms(sid) or [None])[0]
    if not vm:
        return None
    try:
        return json.loads((vm_dir(sid, vm) / DISTRO_FILE).read_text())
    except (OSError, ValueError):
        pass
    if installed(sid, vm):
        d = distros.CATALOG.get(vm)
        return {"id": vm, "release": "", "family": d.family if d else "alpine",
                "label": d.name if d else vm}
    return None


def family(sid, vm=None):
    """Package-manager family of a VM: ``alpine``, ``debian`` or ``arch``."""
    return (distro_info(sid, vm) or {}).get("family", "debian")


def install(sid, choice=None, wait=False):
    """Provision one VM from ``choice`` (``"debian:bookworm"`` etc.)."""
    return install_many(sid, [choice], wait=wait)


def install_many(sid, choices, wait=False, skip_installed=False):
    """Install several systems one after another in a background thread.

    Returns ``(started, message)``. Everything is validated up front so typos
    and duplicates are reported immediately instead of failing later. With
    ``skip_installed`` (used for ``vm install all``) systems you already have are
    left alone instead of being an error.
    """
    if not supported():
        return False, "the VM is unavailable (needs Linux and RCONSOLE_VM=1)."
    plan, seen = [], set()
    for choice in choices:
        try:
            distro, release = distros.parse_choice(choice)
        except distros.DistroError as e:
            return False, str(e)
        if distro.id in seen:
            continue
        seen.add(distro.id)
        if installed(sid, distro.id):
            if skip_installed:
                continue
            return False, (f"{distro.name} is already installed. Use `vm remove "
                           f"{distro.id} --yes` first if you want a fresh one.")
        plan.append((distro, release))
    if not plan:
        return False, "everything you asked for is already installed." if skip_installed \
            else "nothing to install."
    busy = installing(sid)
    if busy:
        return False, f"already installing {', '.join(busy)}; check `vm status`."
    if updating(sid):
        return False, f"{', '.join(updating(sid))} is being updated; wait for it to finish (`vm status`)."
    for distro, _ in plan:
        _set_install(sid, distro.id, "installing", "queued")
    t = threading.Thread(target=_install_worker, args=(sid, plan), daemon=True)
    t.start()
    if wait:
        t.join()
        bad = [d.id for d, _ in plan
               if (_installs.get((sid, d.id)) or {}).get("state") in ("installing", "updating", "failed")
               or not installed(sid, d.id)]
        if bad:
            return False, install_state(sid, bad[0])["message"] or "failed"
        return True, "ready"
    names = ", ".join(f"{d.name} ({r})" for d, r in plan)
    return True, f"installing {names} in the background; check `vm status`."


def _fix_resolv_conf(rootfs):
    """Make ``etc/resolv.conf`` a plain file.

    Debian-family images ship it as a symlink into /run/systemd (dangling in a
    VM); a regular file keeps the host-DNS bind mount and any tool that rewrites
    the file working.
    """
    conf = Path(rootfs) / "etc" / "resolv.conf"
    try:
        if conf.is_symlink() or not conf.exists():
            conf.parent.mkdir(parents=True, exist_ok=True)
            conf.unlink(missing_ok=True)
            host = ""
            try:
                host = Path("/etc/resolv.conf").read_text()
            except OSError:
                pass
            conf.write_text(host if "nameserver" in host else "nameserver 1.1.1.1\nnameserver 8.8.8.8\n")
    except OSError:
        pass


def _seed_home(rootfs, home, vm):
    """Give a fresh ``/root`` the distro's dotfiles (the bind hides rootfs/root).

    Also gives bash a prompt that says *which* VM you are in.
    """
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    os.chmod(home, 0o700)
    skel = Path(rootfs) / "root"
    try:
        if skel.is_dir() and not any(home.iterdir()):
            for item in skel.iterdir():
                if item.is_file() and not item.is_symlink():
                    shutil.copy2(item, home / item.name)
    except OSError:
        pass
    # Kali prints a "minimal installation" banner at every login; this hides it.
    try:
        (home / ".hushlogin").touch(exist_ok=True)
        (home / ".rconsole-hush-done").touch(exist_ok=True)
    except OSError:
        pass
    _write_env_file(home)
    _ensure_prompt(home)


PROMPT_FILE = ".rconsole_prompt"
PROMPT_SOURCE = f'[ -r "$HOME/{PROMPT_FILE}" ] && . "$HOME/{PROMPT_FILE}"   # rconsole prompt'
# The interactive prompt says which system you are in (<name>@root:<dir>), not the machine's long host id.
# bash gets colours; busybox ash / dash only understand the plain form.
PROMPT_FILE_TEXT = r"""# Managed by rconsole: the prompt shows which system you are in, e.g. ubuntu@root:~#
""" + USER_PATH_SNIPPET + GAMES_PATH_SNIPPET + r"""case $- in
  *i*)
    if [ -n "$BASH_VERSION" ]; then
      PS1='\[\e[1;32m\]${RCONSOLE_VM:-vm}@root\[\e[0m\]:\[\e[1;34m\]\w\[\e[0m\]\$ '
    else
      PS1='${RCONSOLE_VM:-vm}@root:\w\$ '
    fi
    ;;
esac
"""


def _ensure_prompt(home):
    """Create/refresh ``~/.rconsole_prompt`` and make ``.bashrc`` / ``.profile`` read it (once).

    Also retires the older per-VM ``PS1=`` line this module used to append to ``.bashrc``."""
    home = Path(home)
    try:
        path = home / PROMPT_FILE
        if not path.exists() or path.read_text() != PROMPT_FILE_TEXT:
            path.write_text(PROMPT_FILE_TEXT)
        for name in (".bashrc", ".profile"):
            rc = home / name
            text = rc.read_text() if rc.exists() else ""
            new = re.sub(r"\n# rconsole prompt\nPS1=[^\n]*\n", "\n", text)
            if PROMPT_FILE not in new:
                new = new.rstrip("\n") + "\n\n" + PROMPT_SOURCE + "\n"
            if new != text:
                rc.write_text(new)
        prof = home / ".profile"
        ptext = prof.read_text()
        if ".bashrc" not in ptext:
            with open(prof, "a") as f:
                f.write('\n[ -n "$BASH_VERSION" ] && [ -f "$HOME/.bashrc" ] && . "$HOME/.bashrc"\n')
    except OSError:
        pass


def _write_env_file(home):
    """Create/refresh ``~/.rconsole_env`` (ours to manage, unlike the dotfiles)."""
    path = Path(home) / ENV_FILE
    try:
        if not path.exists() or path.read_text() != ENV_FILE_TEXT:
            path.write_text(ENV_FILE_TEXT)
    except OSError:
        pass


def _post_setup(rootfs, distro):
    """Small per-family tweaks so the system behaves under proot."""
    rootfs = Path(rootfs)
    for d in ("dev", "proc", "tmp", "root", "home", "etc", "usr/local/bin"):
        (rootfs / d).mkdir(parents=True, exist_ok=True)
    try:
        (rootfs / "tmp").chmod(0o1777)
    except OSError:
        pass
    _fix_resolv_conf(rootfs)
    if distro.family == "debian":
        # Pre-answer tzdata's "which time zone?" question.
        tz = rootfs / "etc/timezone"
        if not tz.exists():
            tz.write_text("Etc/UTC\n")
        lt = rootfs / "etc/localtime"
        if not lt.exists() and not lt.is_symlink():
            try:
                lt.symlink_to("/usr/share/zoneinfo/Etc/UTC")
            except OSError:
                pass
        # apt normally drops to an unprivileged `_apt` user, which fake-root
        # proot cannot do; services must not try to start during installs; and
        # `apt` (as opposed to apt-get) nags "does not have a stable CLI
        # interface" whenever its output is not a terminal (e.g. `vm run`).
        conf = rootfs / "etc/apt/apt.conf.d"
        conf.mkdir(parents=True, exist_ok=True)
        (conf / "99rconsole").write_text(
            'APT::Sandbox::User "root";\n'
            'APT::Cmd::Disable-Script-Warning "true";\n'
            'Acquire::Retries "3";\n'
            'Dpkg::Options { "--force-unsafe-io"; };\n')
        policy = rootfs / "usr/sbin/policy-rc.d"
        policy.parent.mkdir(parents=True, exist_ok=True)
        policy.write_text("#!/bin/sh\nexit 101\n")
        policy.chmod(0o755)
    elif distro.family == "arch":
        _arch_post_setup(rootfs)


def _arch_post_setup(rootfs):
    """Make pacman work under proot (idempotent: also re-run by every ``vm update``)."""
    conf = rootfs / "etc/pacman.conf"
    try:
        text = conf.read_text()
    except OSError:
        text = ""
    if text:
        new = []
        for line in text.splitlines():
            bare = line.strip()
            if re.match(r"CheckSpace\b", bare):                 # needs real mount points
                line = "#" + line
            elif re.match(r"DownloadUser\b", bare):             # downloads as an unprivileged user
                line = "#" + line                               # (a fake root cannot become one)
            elif re.match(r"#\s*DisableSandbox\w*\s*$", bare):  # landlock/seccomp sandbox
                line = bare.lstrip("#").strip()
            new.append(line)
        out = "\n".join(new) + "\n"
        if out != text:
            conf.write_text(out)
    mirrors = rootfs / "etc/pacman.d/mirrorlist"
    try:
        have = any(ln.strip().startswith("Server") for ln in mirrors.read_text().splitlines())
    except OSError:
        have = False
    if not have:
        mirrors.parent.mkdir(parents=True, exist_ok=True)
        if distros.machine() in ("aarch64", "arm64"):
            server = "http://mirror.archlinuxarm.org/$arch/$repo"
        else:
            server = "https://geo.mirror.pkgbuild.com/$repo/os/$arch"
        mirrors.write_text(f"Server = {server}\n")
    hooks = rootfs / "etc/pacman.d/hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    for name, target in PACMAN_NOOP_HOOKS.items():
        text = PACMAN_NOOP_HOOK_TEXT.format(target=target)
        path = hooks / name
        if not path.exists() or path.read_text() != text:
            path.write_text(text)


def _sync_procfd(root):
    """Copy the /proc/self helper for this CPU into the VM (only when it changed)."""
    cpu = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}.get(
        platform.machine().lower())
    if not cpu:
        return
    dest = Path(root) / PROCFD_GUEST.lstrip("/")
    dest.parent.mkdir(parents=True, exist_ok=True)
    # a link planted by the VM must not make the server write outside it
    if os.path.commonpath([os.path.realpath(root), os.path.realpath(dest.parent)]) != os.path.realpath(root):
        return
    data = (config.HERE / "vmtools" / f"procfd-{cpu}.so").read_bytes()
    if dest.is_symlink() or not dest.exists() or dest.read_bytes() != data:
        tmp = dest.parent / ".procfd.new"
        tmp.unlink(missing_ok=True)
        tmp.write_bytes(data)          # rename over the old one: running programs keep their copy
        tmp.chmod(0o755)
        os.replace(tmp, dest)


def _with_procfd(sid, vm, inner, ns, user_env=None):
    """Prefix ``inner`` so every program in a VM without /proc/self loads the helper. Set inside the VM
    (through ``env``), never on the host-side proot process."""
    root = rootfs_path(sid, vm)
    if ns or not (root / PROCFD_GUEST.lstrip("/")).is_file() or not os.path.lexists(root / "usr/bin/env"):
        return list(inner)
    extra = (user_env or {}).get("LD_PRELOAD")
    value = f"{PROCFD_GUEST}:{extra}" if extra else PROCFD_GUEST
    return ["/usr/bin/env", f"LD_PRELOAD={value}", *inner]


def sync_guest_tools(sid, vm=None):
    """Install the ``neofetch``/``fetch``/``rfetch`` shim into a VM.

    Lives in ``/usr/local/bin`` so it works in every distro and takes priority
    over a real neofetch installed later (which stays at /usr/bin/neofetch).
    """
    try:
        dest_dir = rootfs_path(sid, vm) / "usr/local/bin"
        dest_dir.mkdir(parents=True, exist_ok=True)
        _sync_procfd(rootfs_path(sid, vm))
        dest = dest_dir / "rfetch"
        if not dest.exists() or dest.stat().st_size != TOOLS_SRC.stat().st_size:
            shutil.copyfile(TOOLS_SRC, dest)
            dest.chmod(0o755)
        lnshim = dest_dir / "ln"
        if not lnshim.exists() or lnshim.read_text() != LN_SHIM_TEXT:
            lnshim.write_text(LN_SHIM_TEXT)
            lnshim.chmod(0o755)
        shims = {"ps": PS_SHIM_TEXT, "top": TOP_SHIM_TEXT, **guestshims.all_shims()}
        for name, text in shims.items():
            shim = dest_dir / name
            if not shim.exists() or shim.read_text() != text:
                shim.write_text(text)
                shim.chmod(0o755)
        if (rootfs_path(sid, vm) / "etc/debian_version").exists():   # Debian, Ubuntu, Kali
            for name, text in (("journalctl", JOURNALCTL_SHIM_TEXT),
                               ("systemd-hwdb", HWDB_SHIM_TEXT), ("udevadm", UDEVADM_SHIM_TEXT)):
                shim = dest_dir / name
                if not shim.exists() or shim.read_text() != text:
                    shim.write_text(text)
                    shim.chmod(0o755)
        if (rootfs_path(sid, vm) / "etc/pacman.conf").exists():       # Arch
            pm = dest_dir / "pacman"
            if not pm.exists() or pm.read_text() != PACMAN_SHIM_TEXT:
                pm.write_text(PACMAN_SHIM_TEXT)
                pm.chmod(0o755)
        for alias in ("neofetch", "fetch"):
            link = dest_dir / alias
            if not link.exists() and not link.is_symlink():
                link.symlink_to("rfetch")
        if (vm_dir(sid, vm or _any_vm(sid)) / APPS_DIRNAME).is_dir():
            import apps
            name = vm or _any_vm(sid)
            mount_point(sid, name)
            apps.sync_vm(sid, name)
        # VMs created before `.hushlogin` was seeded get it exactly once; after
        # that it is the user's file (deleting it brings the banner back for good).
        home = home_path(sid, vm)
        _write_env_file(home)               # existing VMs pick this up on next launch
        if home.is_dir():
            _ensure_prompt(home)
        done = home / ".rconsole-hush-done"
        if home.is_dir() and not done.exists():
            (home / ".hushlogin").touch(exist_ok=True)
            done.touch()
    except (OSError, SandboxError):
        pass   # cosmetic: never block the VM on this


def _install_worker(sid, plan):
    """Install each ``(distro, release)`` in ``plan``; a failure doesn't stop the rest."""
    for distro, release in plan:
        _install_one(sid, distro, release)


def _install_one(sid, distro, release, vm=None):
    """Provision one system. ``vm`` is the name it gets (default: the distro's id); a rebuilt clone
    (``vm clone``) is reinstalled from its distro under its own name."""
    global _no_seccomp
    vm = vm or distro.id
    base = vm_dir(sid, vm)
    try:
        config.ensure_private_dir(config.VM_DIR)
        config.ensure_private_dir(user_dir(sid))
        _set_install(sid, vm, "installing", "fetching proot")
        ensure_proot()
        _set_install(sid, vm, "installing", f"downloading {distro.name}")
        tarball, label = _fetch_rootfs(distro, release)
        _set_install(sid, vm, "installing", "extracting")
        config.ensure_private_dir(base)
        tmp_root = base / (ROOTFS_DIRNAME + ".new")
        _extract(tarball, tmp_root)
        final = rootfs_path(sid, vm)
        if final.exists():
            shutil.rmtree(final, ignore_errors=True)
        os.replace(tmp_root, final)
        (config.VM_DIR / "tmp").mkdir(parents=True, exist_ok=True)
        _post_setup(final, distro)
        _seed_home(final, home_path(sid, vm), vm)
        sync_guest_tools(sid, vm)
        _set_install(sid, vm, "installing", "testing proot")
        err = _probe(sid, vm)
        if err:
            _no_seccomp = True            # retry without seccomp acceleration
            err = _probe(sid, vm)
            if not err:
                _NO_SECCOMP_MARKER.write_text("1")
        if err:
            shutil.rmtree(final, ignore_errors=True)
            raise SandboxError(
                "proot cannot run on this host (ptrace may be blocked): " + err)
        if distro.family == "arch":
            _set_install(sid, vm, "installing", "creating the pacman signing keys")
            arch_keyring(sid, vm)                     # not fatal: `vm update` retries it
        (base / DISTRO_FILE).write_text(json.dumps({
            "id": distro.id, "release": release, "family": distro.family,
            "label": label, "installed_at": int(time.time())}))
        vmlayer.record(base, final)             # what "as installed" looks like (only differences are stored)
        try:                                    # repo storage: your files are laid over the fresh system
            import gitstore
            gitstore.materialize_vm(sid, vm)    # before READY, so the image's files are never uploaded first
            sync_guest_tools(sid, vm)
        except Exception:
            pass
        (base / READY_MARKER).write_text(str(int(time.time())))
        _set_install(sid, vm, "ready", "")
        _clear_install(sid, vm)
    except Exception as e:  # surfaced through `vm status`
        shutil.rmtree(base / (ROOTFS_DIRNAME + ".new"), ignore_errors=True)
        _set_install(sid, vm, "failed", str(e))


KEYRING_SCRIPT = ("/usr/bin/pacman-key --init && /usr/bin/pacman-key --populate "
                  "$(ls /usr/share/pacman/keyrings/*.gpg | sed 's#.*/##; s#[.]gpg$##')")


def _keyring_ok(rootfs):
    gnupg = rootfs / "etc/pacman.d/gnupg"
    ring = [gnupg / "pubring.gpg", gnupg / "pubring.kbx"]
    return ((gnupg / "trustdb.gpg").exists()
            and any(p.exists() and p.stat().st_size > 0 for p in ring))


def arch_keyring(sid, vm, timeout=900):
    """Create Arch's pacman signing keys. Returns an error string, or ``None`` when done.

    ``pacman-key`` uses bash process substitution (``<(...)``), which needs ``/dev/fd`` ->
    ``/proc/self/fd``. Where a VM has no PID namespace of its own (hosts that block ``unshare``)
    the VM only sees a handful of /proc files, so it fails there. rconsole therefore runs this
    one fixed command itself, with the real /proc, instead of leaving it to the user's shell.
    """
    import subprocess
    root = rootfs_path(sid, vm)
    if not (root / "etc/pacman.conf").exists() or _keyring_ok(root):
        return None
    shutil.rmtree(root / "etc/pacman.d/gnupg", ignore_errors=True)      # drop a half-made ring
    argv = _proot_prefix(sid, vm, "/", admin=True, own_pidns=True) + [
        "/usr/bin/bash", "-c", KEYRING_SCRIPT]
    try:
        p = subprocess.run(argv, env=_vm_env(sid, vm, probe=True), capture_output=True,
                           text=True, timeout=timeout, cwd=str(config.VM_DIR))
    except Exception as e:
        return f"could not create the pacman keys: {e}"
    if p.returncode != 0 or not _keyring_ok(root):
        return "could not create the pacman keys: " + (p.stderr or p.stdout or
                                                       f"exit {p.returncode}").strip()[-300:]
    return None


def _probe(sid, vm):
    """Run ``echo ok`` inside the VM. Returns an error string, or ``None``."""
    import subprocess
    # `ls` is a real external program on every system (on Ubuntu 26.04 it is the
    # Rust coreutils multi-call binary, which old proots cannot run).
    argv = _proot_prefix(sid, vm, VM_HOME, admin=True) + [
        "/bin/sh", "-c", "echo ok; ls / >/dev/null || exit 3"]
    try:
        p = subprocess.run(argv, env=_vm_env(sid, vm, probe=True), capture_output=True,
                           text=True, timeout=30, cwd=str(config.VM_DIR))
    except Exception as e:
        return str(e)
    if p.returncode != 0 or "ok" not in p.stdout:
        msg = (p.stderr or p.stdout or f"exit {p.returncode}").strip()[:300]
        if "unknown program" in msg or "prooted" in msg:
            msg += (f" — this proot ({proot_version(find_proot())}) is too old for this "
                    "system; rconsole needs proot 5.5.0+ (it downloads one on x86-64; "
                    "elsewhere install a newer proot or try an older release such as "
                    "`ubuntu:24.04`).")
        return msg
    return None


def reset(sid, vm=None, keep_home=True):
    """Delete a VM's root filesystem (and optionally its home dir).

    With ``keep_home=False`` the whole VM directory goes. ``vm=None`` means
    *every* VM of this user (used when deleting an account).
    """
    if vm is None:
        _migrate_legacy(sid)
        names = [d.name for d in user_dir(sid).iterdir() if d.is_dir()] \
            if user_dir(sid).exists() else []
        if not names:
            return False
        for name in names:
            reset(sid, name, keep_home)
        if not keep_home:
            shutil.rmtree(user_dir(sid), ignore_errors=True)
            try:
                import vmsnap
                vmsnap.remove_user(sid)             # their snapshots and private templates go with the account
            except Exception:
                pass
        return True
    base = vm_dir(sid, vm)
    if not base.exists():
        return False
    if install_state(sid, vm)["state"] == "updating":
        raise SandboxError(f"{vm} is being updated; wait for it to finish (`vm status`).")
    import gui
    gui.stop(sid, vm)
    pidns.stop(sid, vm)                 # nothing may keep running from a system that is being deleted
    procview.forget(base)
    (base / READY_MARKER).unlink(missing_ok=True)
    (base / DISTRO_FILE).unlink(missing_ok=True)
    vmlayer.forget(base)
    import gitstore
    # a wiped system must not come back from the repo (with /root kept unless the whole VM is removed)
    if gitstore.wanted():
        gitstore.forget(f"vm/{sid}/{vm}/sys" if keep_home else f"vm/{sid}/{vm}")
    shutil.rmtree(rootfs_path(sid, vm), ignore_errors=True)
    shutil.rmtree(base / (ROOTFS_DIRNAME + ".new"), ignore_errors=True)
    if not keep_home:
        shutil.rmtree(base, ignore_errors=True)
        import apps
        apps.forget_system(sid, vm)
    _clear_install(sid, vm)
    if state.get_vm(sid) == vm:
        state.set_vm(sid, None)
    return True


# ------------------------------------------------- rebuilding VMs after a restore
def build_baseline(sid, vm):
    """For a system installed before baselines existed: list its distro image (downloaded if needed)."""
    meta = json.loads((vm_dir(sid, vm) / DISTRO_FILE).read_text())
    distro = distros.CATALOG[meta.get("id")]
    tarball, _label = _fetch_rootfs(distro, meta.get("release") or distro.default_release)
    vmlayer.from_tarball(vm_dir(sid, vm), tarball, _extract_filter)


def record_setup(sid, vm, profile):
    """Remember a `vm setup` profile so it can be re-applied after a restore."""
    path = vm_dir(sid, vm) / "setup.json"
    try:
        have = json.loads(path.read_text()) if path.exists() else []
    except (OSError, ValueError):
        have = []
    if profile not in have:
        have.append(profile)
        path.write_text(json.dumps(have))


def recorded_setups(sid, vm):
    try:
        data = json.loads((vm_dir(sid, vm) / "setup.json").read_text())
        return [p for p in data if isinstance(p, str)]
    except (OSError, ValueError):
        return []


def missing_vms():
    """VMs whose metadata survived (e.g. a backup restore) but whose system is gone.

    Returns ``[(user_dir_name, vm_id, release), ...]``."""
    out = []
    try:
        users = [u for u in config.VM_DIR.iterdir()
                 if u.is_dir() and u.name not in ("bin", "cache", "tmp")]
    except OSError:
        return out
    for u in users:
        try:
            for v in (x for x in u.iterdir() if x.is_dir()):
                meta = v / DISTRO_FILE
                if meta.is_file() and not (v / READY_MARKER).exists() and _valid_vm_id(v.name):
                    info = json.loads(meta.read_text())
                    out.append((u.name, v.name, info.get("release") or ""))
        except (OSError, ValueError):
            continue
    return out


def _set_restoring(sid, vm, msg):
    with _installs_lock:
        _restoring[(sid, vm)] = msg


def _end_restoring(sid, vm):
    with _installs_lock:
        _restoring.pop((sid, vm), None)


def _rebuild_one(user, vm, release, choice):
    """Reinstall one system after a restore. A clone (``vm clone``, any name that is not a catalog id) is
    rebuilt from the distro its ``distro.json`` names, under its own name: a fresh system of that distro with
    its ``/root`` and recorded setups, not a byte copy (snapshots and templates stay on the disk they were
    made on)."""
    if vm in distros.CATALOG:
        return install(user, choice, wait=True)
    try:
        meta = json.loads((vm_dir(user, vm) / DISTRO_FILE).read_text())
    except (OSError, ValueError, SandboxError):
        return False, "its metadata is unreadable"
    distro = distros.CATALOG.get(meta.get("id"))
    if distro is None:
        return False, f"unknown base system '{meta.get('id')}'"
    if not supported():
        return False, "the VM is unavailable (needs Linux and RCONSOLE_VM=1)."
    _set_install(user, vm, "installing", "queued")
    _install_one(user, distro, release or distro.default_release, vm=vm)
    if installed(user, vm):
        return True, "ready"
    return False, install_state(user, vm).get("message") or "failed"


def restore_vms(log=print):
    """Rebuild missing VMs one by one: system, then `vm setup` profiles, then the recorded packages.

    Each VM stays in the ``restoring`` state (locked; its services wait) until all of that
    is done, so nothing starts on a half-built system."""
    import subprocess

    import devsetup
    import vmdeps
    _tl.restorer = True
    todo = missing_vms()
    for user, vm, _r in todo:
        _set_restoring(user, vm, "queued")
    for user, vm, release in todo:
        try:
            choice = f"{vm}:{release}" if release and distros.CATALOG.get(vm) \
                and release != distros.CATALOG[vm].default_release else vm
            log(f"[rconsole] rebuilding {user}/{vm} …")
            _set_restoring(user, vm, "installing the system")
            ok, msg = _rebuild_one(user, vm, release, choice)
            if not ok:
                log(f"[rconsole] could not rebuild {user}/{vm}: {msg}")
                continue
            import gitstore
            if gitstore.has_system(user, vm):
                log(f"[rconsole] {user}/{vm}: system files came back from the repo, nothing to reinstall")
                continue
            if config.RESTORE_SETUP:
                for profile in recorded_setups(user, vm):
                    _set_restoring(user, vm, f"re-applying setup '{profile}'")
                    try:
                        text = devsetup.script(profile, family(user, vm))
                        path = rootfs_path(user, vm) / "tmp" / f"rconsole-setup-{profile}.sh"
                        path.write_text(text)
                        path.chmod(0o755)
                        sp = spec(user, f"@vm:{vm} sh /tmp/{path.name}", "/root")
                        log(f"[rconsole] re-applying setup '{profile}' in {user}/{vm} …")
                        subprocess.run(sp.argv, cwd=sp.cwd, env=sp.env, capture_output=True, text=True,
                                       timeout=3600)
                    except Exception as e:
                        log(f"[rconsole] setup '{profile}' for {user}/{vm} failed: {e}")
            if config.RESTORE_DEPS:
                _set_restoring(user, vm, "reinstalling packages")
                try:
                    vmdeps.restore(user, vm, log=log)
                except Exception as e:
                    log(f"[rconsole] dependencies for {user}/{vm} failed: {e}")
        finally:
            _end_restoring(user, vm)
    _tl.restorer = False
    log("[rconsole] VM restore finished")


def restore_vms_background():
    """Start :func:`restore_vms` in a thread if anything needs rebuilding."""
    if not supported():
        return False
    todo = missing_vms()
    if not todo:
        return False
    for user, vm, _r in todo:            # locked *now*, before the supervisor's first pass
        _set_restoring(user, vm, "queued")
    import sys
    threading.Thread(target=restore_vms,
                     kwargs={"log": lambda m: print(m, file=sys.stderr, flush=True)},
                     name="rconsole-restore-vms", daemon=True).start()
    return True


def rename_user(old, new):
    """Move a user's VM directory when the account is renamed."""
    src, dst = user_dir(old), user_dir(new)
    if updating(old):
        raise SandboxError(f"{old}'s system is being updated; wait for it to finish.")
    if src.exists() and not dst.exists():
        os.replace(src, dst)
    try:
        import vmsnap
        vmsnap.rename_user(old, new)
    except Exception:
        pass
    with _installs_lock:
        for key in [k for k in _installs if k[0] == old]:
            _installs.pop(key, None)
    _migrated.discard(old)


def disk_usage(sid, vm=None):
    total = 0
    root = vm_dir(sid, vm) if vm else user_dir(sid)
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


def describe(sid, vm=None):
    """Human-readable facts about one VM (``vm=None``: the active/first one)."""
    vm = vm or active_vm(sid) or (installed_vms(sid) or [None])[0]
    st = install_state(sid, vm) if vm else {"state": "absent", "message": ""}
    info = {
        "supported": supported(), "vm": vm, "state": st["state"], "message": st["message"],
        "mode": effective_mode(sid), "proot": find_proot(),
        "host_allowed": host_allowed(sid), "distro": None, "disk": None,
        "family": None, "distro_id": vm, "release": None, "label": None,
        "active": bool(vm and vm == active_vm(sid)),
    }
    if vm and installed(sid, vm):
        meta = distro_info(sid, vm) or {}
        info.update(release=meta.get("release"), family=meta.get("family"),
                    label=meta.get("label"))
        try:
            text = (rootfs_path(sid, vm) / "etc" / "os-release").read_text()
            m = re.search(r'PRETTY_NAME="?([^"\n]+)', text)
            info["distro"] = m.group(1) if m else meta.get("label")
        except OSError:
            info["distro"] = meta.get("label")
        info["disk"] = disk_usage(sid, vm)
    return info


def describe_all(sid):
    """:func:`describe` for every VM that exists or is being installed."""
    names = list(installed_vms(sid))
    with _installs_lock:
        extra = [vm for (s, vm) in _installs if s == sid and vm not in names]
    return [describe(sid, vm) for vm in names + sorted(extra)]


# ------------------------------------------------------------------ UI helpers
def installable(sid):
    """Catalog entries this user has not installed yet."""
    have = set(installed_vms(sid))
    return [d for d in distros.CATALOG.values() if d.id not in have]


def targets(sid):
    """Everything the browser's target dropdown needs."""
    items = []
    if host_allowed(sid):
        items.append({"id": HOST, "label": "Host (server)", "kind": "host"})
    for vm in installed_vms(sid):
        meta = distro_info(sid, vm) or {}
        items.append({"id": f"vm:{vm}", "label": meta.get("label") or vm,
                      "kind": "vm", "family": meta.get("family")})
    return {
        "current": current_target(sid),
        "label": target_label(sid),
        "targets": items,
        "installing": installing(sid),
        "updating": updating(sid),
        "installable": [{"id": d.id, "name": d.name, "size": d.size}
                        for d in installable(sid)],
        "supported": supported(),
    }


def choice(sid, then=None, template=None, install=True):
    """Picker payload for the browser: pick a system, then run commands.

    * ``then`` — the command that triggered the question; after picking, the
      system becomes the user's default (``vm use <id>``) and ``then`` is re-run.
    * ``template`` — instead, run ``template.format(vm=<id>)`` for the picked
      system without changing the default (``"vm shell {vm}"``).
    * ``install`` — also offer the systems that are not installed yet.
    """
    opts = []
    for vm in installed_vms(sid):
        meta = distro_info(sid, vm) or {}
        label = meta.get("label") or vm
        if template:
            cmds = [template.format(vm=vm)]
        else:
            cmds = [f"vm use {vm}"] + ([then] if then else [])
        opts.append({"label": label, "cmds": cmds})
    if host_allowed(sid) and then and not template:
        opts.append({"label": "Host (server shell)", "cmds": ["vm mode host", then]})
    if install:
        for d in installable(sid):
            opts.append({"label": f"+ Install {d.name} ({d.size})",
                         "cmds": [f"vm install {d.id}"], "group": "install"})
    return {"title": "Choose a system", "options": opts}


# --------------------------------------------------------------- launch specs
def _guest_shell(sid, vm):
    root = rootfs_path(sid, vm)
    for cand in ("/bin/bash", "/bin/sh"):
        p = root / cand.lstrip("/")
        if p.exists() or p.is_symlink():
            return cand
    return "/bin/sh"


def _vm_env(sid, vm, probe=False, tty=False):
    env = {
        "HOME": VM_HOME, "USER": "root", "LOGNAME": "root",
        "PATH": ":".join(USER_BIN_DIRS) + ":" + SYSTEM_PATH,
        "TERM": os.environ.get("TERM") or "xterm-256color",
        "COLORTERM": "truecolor", "LANG": "C.UTF-8", "HOSTNAME": vm,
        "SHELL": _guest_shell(sid, vm), "RCONSOLE_VM": vm,
        "PROOT_TMP_DIR": str(config.VM_DIR / "tmp"),
    }
    # Never ask questions: tzdata's "select your geographic area", keyboard and
    # needrestart dialogs are unusable on a phone and hang scripts. Anyone who
    # really wants the dialogs can `export DEBIAN_FRONTEND=dialog`.
    env["DEBIAN_FRONTEND"] = "noninteractive"
    env["NEEDRESTART_MODE"] = "a"
    env["APT_LISTCHANGES_FRONTEND"] = "none"
    # Debian 12+/Ubuntu 24.04 mark system Python "externally managed" and make a
    # bare `pip install` fail; inside a throwaway VM that protection only gets in
    # the way (use a venv if you prefer).
    env["PIP_BREAK_SYSTEM_PACKAGES"] = "1"
    env["PIP_ROOT_USER_ACTION"] = "ignore"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    if _seccomp_off():
        env["PROOT_NO_SECCOMP"] = "1"
    if env["SHELL"].endswith("bash"):
        env["BASH_ENV"] = f"{VM_HOME}/{ENV_FILE}"
    if not probe:
        for k, v in (state.get_env(sid) or {}).items():
            if not k.startswith("PROOT_"):
                env[k] = v
    return env


def _proot_prefix(sid, vm, cwd, admin, extra_binds=(), own_pidns=False):
    proot = find_proot()
    argv = [proot, "-0", "-r", str(rootfs_path(sid, vm)),
            "-b", "/dev", "-b", f"{home_path(sid, vm)}:{VM_HOME}"]
    if own_pidns:
        # Inside the VM's private PID namespace /proc lists only this VM's processes, so
        # everybody (not just admins) gets the real one: ps, top, kill, free all just work.
        argv += ["-b", "/proc"]
    elif config.env_bool("RCONSOLE_USER_VM_PROC", False) or (admin and config.VM_PIDNS == "off"):
        argv += ["-b", "/proc"]       # explicit opt-in (or VM_PIDNS=off for admins): the real, unfiltered /proc
    else:
        # Nobody gets the real /proc by default, admins included: every process runs as the server's uid,
        # so /proc/<pid>/fd/N and environ would open other people's files and secrets. They get a safe
        # /proc instead (see procview.py): harmless system-wide files plus a copy-only view of this
        # VM's own processes, enough for ps, top, pgrep, free, uptime, df, neofetch and friends.
        for host, guest in procview.binds(vm_dir(sid, vm), rootfs_path(sid, vm)):
            argv += ["-b", f"{host}:{guest}"]
    if os.path.exists("/etc/resolv.conf"):
        argv += ["-b", "/etc/resolv.conf:/etc/resolv.conf"]
    # Some systems (Kali's login scripts) try to create /dev/net/tun. The host's
    # /dev is read-only for us, so give the VM a private, writable /dev/net.
    devnet = vm_dir(sid, vm) / "dev-net"
    try:
        devnet.mkdir(exist_ok=True)
        argv += ["-b", f"{devnet}:/dev/net"]
    except OSError:
        pass
    apps_dir = vm_dir(sid, vm) / APPS_DIRNAME
    if apps_dir.is_dir():
        argv += ["-b", f"{apps_dir}:{VM_APPS}"]
    for host_path, guest_path in extra_binds:
        argv += ["-b", f"{host_path}:{guest_path}"]
    argv += ["-w", cwd or VM_START]
    if proot_supports(proot, "--kill-on-exit"):
        argv.append("--kill-on-exit")   # reap guest daemons when the shell exits
    return argv


def _vm_cwd(sid, vm, cwd):
    """Validate a guest cwd; fall back to the guest home."""
    if not cwd or not cwd.startswith("/"):
        return VM_START
    try:
        host, _ = resolve_in_root(rootfs_path(sid, vm), cwd, binds=_binds(sid, vm))
        return cwd if host.is_dir() or cwd in (VM_HOME, VM_START) else VM_START
    except (OSError, SandboxError):
        return VM_START


def _guest_resolver(sid, vm, guest_cwd):
    """Map a word of a VM command to the host path of the file it may name (only the folders that repo
    storage keeps are considered; anything else gives ``None``)."""
    rootfs = config.VM_DIR / sid / vm / "rootfs"

    def resolve_word(word):
        w = "/root" + word[1:] if word.startswith("~") else word
        g = posixpath.normpath(posixpath.join(guest_cwd or "/", w))
        top = g.strip("/").split("/", 1)[0]
        import gitstore
        if g.startswith(VM_APPS + "/"):
            return rootfs.parent / APPS_DIRNAME / g[len(VM_APPS) + 1:]
        if top not in gitstore.VM_PREFIXES:
            return None
        return rootfs / g.lstrip("/")
    return resolve_word


def _fetch_stored(cmd, resolver):
    """Repo storage: bring back any evicted file a command names, before it runs."""
    import gitstore
    if not cmd or not gitstore.STUBS or not gitstore.active():
        return
    try:
        gitstore.before_command(cmd, "", lambda w: resolver(w))
    except gitstore.StoreError as e:
        raise SandboxError(f"could not fetch a file from the repository: {e}") from None


def spec(sid, cmd, cwd, forced=None, tty=False):
    """Build the launch :class:`Spec` for a shell command (or login shell).

    ``cmd`` may carry an ``@host``/``@vm``/``@vm:<id>`` prefix. An empty command
    means an interactive shell. ``tty`` says the process gets a real terminal
    (then prompts may be interactive). Raises :class:`SandboxError` if not
    permitted, or :class:`NeedVmChoice` if the user must pick a system first.
    """
    tag, cmd = parse_target(cmd)
    tgt = resolve(sid, forced or tag)
    if tgt.mode == HOST:
        import shellutil
        exe, flag = shellutil.detect_shell()
        argv = [exe, flag, cmd] if cmd else [exe]
        host_cwd = cwd if cwd and os.path.isdir(cwd) else state.default_cwd()
        _fetch_stored(cmd, lambda w: Path(os.path.normpath(os.path.join(host_cwd, os.path.expanduser(w)))))
        env = shellutil.build_env(sid)
        if tty and not cmd:
            # An interactive window on the host: bash with history and a prompt that shows the path.
            argv, extra = shellutil.interactive_host(host_cwd)
            for k, v in extra.items():
                env.setdefault(k, v)
        return Spec(argv, host_cwd, env, HOST)
    config.ensure_private_dir(config.VM_DIR)
    guest_cwd = _vm_cwd(sid, tgt.vm, cwd)
    _fetch_stored(cmd, _guest_resolver(sid, tgt.vm, guest_cwd))
    sh = _guest_shell(sid, tgt.vm)
    inner = [sh, "-c", cmd] if cmd else [sh, "-l"]
    ns = pidns.ensure(sid, tgt.vm)
    env = _vm_env(sid, tgt.vm, tty=tty)
    inner = _with_procfd(sid, tgt.vm, inner, ns, env)
    argv = _proot_prefix(sid, tgt.vm, guest_cwd, is_admin(sid), own_pidns=ns) + inner
    env.pop("LD_PRELOAD", None)          # a path inside the VM
    if ns:
        argv = pidns.wrap(sid, tgt.vm, argv, str(config.VM_DIR))
    return Spec(argv, str(config.VM_DIR), env, VM, tgt.vm,
                note=guest_cwd)


def argv_spec(sid, inner_argv, cwd, forced=None, extra_env=None, extra_binds=()):
    """Like :func:`spec` but for an explicit argv (hosted apps) — no shell.

    ``extra_env`` is merged into the environment; ``extra_binds`` is a list of
    ``(host_path, guest_path)`` pairs mounted into the VM (ignored on host).
    """
    tgt = resolve(sid, forced)
    if tgt.mode == HOST:
        import shellutil
        env = shellutil.build_env(sid)
        env.update(extra_env or {})
        return Spec(list(inner_argv), cwd, env, HOST)
    config.ensure_private_dir(config.VM_DIR)
    guest_cwd = _vm_cwd(sid, tgt.vm, cwd)
    ns = pidns.ensure(sid, tgt.vm)
    env = _vm_env(sid, tgt.vm)
    env.update(extra_env or {})
    inner = _with_procfd(sid, tgt.vm, inner_argv, ns, env)
    argv = _proot_prefix(sid, tgt.vm, guest_cwd, is_admin(sid), extra_binds, own_pidns=ns) + inner
    env.pop("LD_PRELOAD", None)
    if ns:
        argv = pidns.wrap(sid, tgt.vm, argv, str(config.VM_DIR))
    return Spec(argv, str(config.VM_DIR), env, VM, tgt.vm, note=guest_cwd)


# ------------------------------------------------------------- path confinement
def _split(path):
    return [p for p in path.split("/") if p not in ("", ".")]


def _to_host(root, binds, parts):
    """Map guest path components to a host path, honouring bind mounts."""
    for vprefix, hdir in (binds or {}).items():
        pre = _split(vprefix)
        if parts[:len(pre)] == pre:
            return Path(hdir).joinpath(*parts[len(pre):])
    return root.joinpath(*parts)


def resolve_in_root(root, vpath, follow_last=True, max_links=40, binds=None):
    """Resolve ``vpath`` inside ``root`` as if ``root`` were ``/``.

    Symlinks (including absolute ones) are interpreted relative to ``root`` and
    ``..`` can never climb above it, so the result is always inside ``root`` (or
    inside one of the ``binds``, host directories mounted at a guest path — the
    VM's ``/root`` home). Returns ``(host_path, virtual_path)``.
    """
    root = Path(os.path.realpath(root))
    pending = list(reversed(_split(vpath)))
    resolved = []
    links = 0
    while pending:
        comp = pending.pop()
        if comp == "..":
            if resolved:
                resolved.pop()
            continue
        host = _to_host(root, binds, [*resolved, comp])
        if (follow_last or pending) and host.is_symlink():
            links += 1
            if links > max_links:
                raise OSError("too many levels of symbolic links")
            target = os.readlink(host)
            if target.startswith("/"):
                resolved = []
            pending.extend(reversed(_split(target)))
            continue
        resolved.append(comp)
    return _to_host(root, binds, resolved), "/" + "/".join(resolved)


class FsView:
    """A path namespace: the whole host, or a VM's root filesystem."""

    def __init__(self, root=None, binds=None):
        self.guard = None               # set by the file manager (apps.FileGuard)
        self.root = Path(root) if root else None
        self.binds = dict(binds or {})

    @property
    def unrestricted(self):
        return self.root is None

    def host(self, path, cwd=None, follow_last=True):
        """Map a (possibly relative) view path to a real host ``Path``."""
        found = self._host(path, cwd, follow_last)
        if self.guard and self.guard.state(self.real(found, follow_last)) == "closed":
            raise SandboxError("this app does not share that with the file manager")
        return found

    @staticmethod
    def real(path, follow_last=True):
        if follow_last:
            return os.path.realpath(path)
        head, tail = os.path.split(os.fspath(path))
        return os.path.join(os.path.realpath(head), tail)

    def whole(self, path):
        """Refuse an action on a folder's whole content when part of it is private to an app."""
        if self.guard and not self.guard.whole(self.real(path, False)):
            raise SandboxError("that folder holds app files the file manager may not touch")
        return path

    def _host(self, path, cwd, follow_last):
        path = (path or "").strip()
        if self.root is None:
            p = path if os.path.isabs(path) else os.path.join(cwd or state.default_cwd(), path)
            return Path(os.path.abspath(p))
        if not path.startswith("/"):
            path = posixpath.join(cwd or VM_START, path)
        return resolve_in_root(self.root, path, follow_last, binds=self.binds)[0]

    def virt(self, host_path):
        """Map a real host path back to the view's path."""
        if self.root is None:
            return str(host_path)
        real = os.path.realpath(host_path)
        for vprefix, hdir in self.binds.items():
            h = os.path.realpath(hdir)
            if real == h or real.startswith(h + os.sep):
                rel = os.path.relpath(real, h)
                return vprefix if rel == "." else vprefix + "/" + rel.replace(os.sep, "/")
        rel = os.path.relpath(real, os.path.realpath(self.root))
        if rel == ".." or rel.startswith(".." + os.sep):
            raise SandboxError("path escapes the VM")
        return "/" if rel == "." else "/" + rel.replace(os.sep, "/")

    def default_cwd(self):
        return state.default_cwd() if self.root is None else VM_START

    def child_virt(self, parent_virt, name):
        if self.root is None:
            return os.path.join(parent_virt, name)
        return posixpath.join(parent_virt, name)


def _binds(sid, vm):
    """Directories mounted into the VM: guest path -> host directory."""
    binds = {VM_HOME: home_path(sid, vm)}
    apps_dir = vm_dir(sid, vm) / APPS_DIRNAME
    if apps_dir.is_dir():
        binds[VM_APPS] = apps_dir
    return binds


def fs(sid, forced=None):
    """File namespace for ``sid`` (raises :class:`SandboxError` if unavailable)."""
    tgt = resolve(sid, forced)
    if tgt.mode == HOST:
        return FsView(None)
    return FsView(rootfs_path(sid, tgt.vm), _binds(sid, tgt.vm))
