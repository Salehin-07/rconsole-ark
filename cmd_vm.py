"""``vm`` — manage and enter your Linux environments (PRoot, not true virtual machines).

You can have **several** systems installed at once (Alpine, Debian, Ubuntu,
Kali, ...). Each one has its own root filesystem and its own ``/root``; nothing
is shared between them. Inside a VM you are ``root`` and can install anything,
even on platforms that give the server no privileges (Render, etc.).

Subcommands::

    vm                    show your systems and which one is active
    vm list               show every system you can install
    vm install <name>...  install one or more (or `all`), e.g. debian ubuntu:24.04
    vm shell [name]       open an interactive shell in a VM
    vm run [--vm name] <command>   run one command in a VM
    vm use <name>         make a VM the one plain commands run in
    vm mode [host|vm [name]]       choose where plain commands run
    vm reset [name] --yes          recreate a VM's system files (keeps /root)
    vm remove <name|all> --yes     delete a VM and its /root
    vm setup <profile> [name]      install Python/build tools/Node/Docker/Kali tools (see `vm setup`)
    vm update [name]      update a VM to the latest version (Alpine: newest release), safely
    vm ps [name]          list the processes of a VM (each VM has its own PID space)
  vm kill <pid> [name]  stop one process of a VM (--9 forces it)
  vm deps [name]        packages a restore will reinstall; `capture` / `restore` run it now
  vm doctor [name]      check that a VM works and show what is wrong if not
  vm snapshot ...       save a VM at a moment and put it back later (`vm snapshot help`)
  vm clone <vm>[@snap] <new>   a second, independent VM copied from a VM or one of its snapshots
  vm template ...       pre-baked VMs: save, bake, use, delete (`vm template help`)
  vm ports [name]       every TCP port a VM listens on, with "open in proxy" (`vm ports help`)

With a single VM you never need to type its name. With several, commands that
need to know which one show a picker (a dropdown in the browser).

``vm`` is available to every user: it only ever touches your own VMs.
"""
import platform
import subprocess
import textwrap
import time

import commands
import devsetup
import gui
import distros
import jobs
import pidns
import sandbox
import vmdeps
import vmports
import vmsnap
import vmupdate

RUN_TIMEOUT = 90      # under Render's 100 s HTTP limit; use `vm shell` or `&` for more

_USAGE = """\
  vm                    your systems and the active one
  vm list               systems you can install
  vm install <name>...  alpine | debian | ubuntu | kali | all
                        e.g. vm install debian ubuntu:24.04
  vm shell [name]       interactive shell in a VM
  vm run [--vm n] <cmd> run one command in a VM
  vm use <name>         make a VM the default
  vm mode [host|vm [n]] where plain commands run
  vm reset [name] --yes recreate system files (keeps /root)
  vm remove <name|all> --yes   delete a VM and its /root
  vm setup <profile> [n] install python, build tools, node, docker, kali ... (`vm setup` lists them)
  vm update [name]      update to the latest version, safely (locks it; rolls back on any problem)
                        --stay keeps the current release (packages only)
  vm ps [name]          processes running in a VM (each VM sees only its own)
  vm kill <pid> [name]  stop one of them (add --9 to force)
  vm deps [name]        what a restore will reinstall (`vm deps capture` / `vm deps restore` run it now)
  vm doctor [name]      diagnose a VM
  vm snapshot [create|list|restore|delete]   save / put back a VM  (`vm snapshot help`)
  vm clone <vm>[@snap] <new>   copy a VM (or a snapshot of it) into a new one
  vm template [list|save|bake|use|delete]    pre-baked VMs, made once, started in seconds
  vm ports [open|close] listening ports of a VM and the proxy toggle"""


def _human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def _wrap(text, cols, indent=8):
    pad = " " * indent
    return textwrap.fill(text, width=max(cols, indent + 12), initial_indent=pad,
                         subsequent_indent=pad, break_long_words=False)


# ------------------------------------------------------------------- pickers
def _picker(sid, text, template, install=True):
    """A reply that makes the browser show a dropdown of systems."""
    return {"output": text, "choice": sandbox.choice(sid, template=template, install=install)}


def _no_vm_reply(sid):
    return {"output": "You have no system yet. Pick one to install:",
            "choice": sandbox.choice(sid)}


def _pick_vm(sid, rest, verb, template):
    """Work out which VM a command is about.

    Returns ``(vm, remaining_args, reply)``; ``reply`` is set instead of ``vm``
    when the user has to choose (picker) or something is wrong.
    """
    vms = sandbox.installed_vms(sid)
    if rest and rest[0] in vms:
        return rest[0], rest[1:], None
    if rest and rest[0] in distros.CATALOG:
        return None, rest, (f"vm: {rest[0]} is not installed. Run `vm install {rest[0]}` "
                            "first (or `vm list`).")
    if not vms:
        return None, rest, _no_vm_reply(sid)
    active = sandbox.active_vm(sid)
    if active:
        return active, rest, None
    return None, rest, _picker(sid, f"Which system should `{verb}` use?", template)


# -------------------------------------------------------------------- status
def _status(sid, cols, only=None):
    if not sandbox.supported():
        return "VM status\n---------\n  available : no (needs Linux and RCONSOLE_VM=1)"
    infos = sandbox.describe_all(sid)
    if only:
        infos = [i for i in infos if i["vm"] == only]
        if not infos:
            return f"vm: no system called '{only}' (see `vm list`)."
    mode = sandbox.effective_mode(sid)
    active = sandbox.active_vm(sid)
    lines = []
    if not infos:
        lines += ["You have no systems yet.", "",
                  "Run `vm list` to see what you can install, then",
                  "`vm install <name>` (plain `vm install` gives you Debian)."]
    else:
        lines += [f"Your systems ({len(infos)})", "-----------------"]
        for i in infos:
            mark = "*" if i["vm"] == active and mode == sandbox.VM else " "
            st = {"ready": "", "installing": " (installing…)", "updating": " (updating…, locked)",
                  "failed": " (install FAILED)", "absent": "", "restoring": " (restoring…, locked)",
                  "working": " (busy…, locked)"}[i["state"]]
            title = i["distro"] or i["label"] or i["vm"]
            size = f" · {_human(i['disk'])}" if i["disk"] is not None else ""
            lines.append(f"{mark} {i['vm']:<8}{title}{size}{st}")
            if i["message"] and i["state"] in ("installing", "updating", "failed", "restoring", "working"):
                lines.append(_wrap(i["message"], cols or 80, 11))
            last = vmupdate.summary(sid, i["vm"]) if i["state"] == "ready" else ""
            if last and (only or i["vm"] == active):
                lines.append(_wrap(last, cols or 80, 11))
            if i["state"] == "ready" and (only or i["vm"] == active):
                n_snap = len(vmsnap.list_snapshots(sid, i["vm"]))
                if n_snap:
                    lines.append(f"           {n_snap} snapshot(s): `vm snapshot list {i['vm']}`")
                res = vmsnap.last_result(sid, i["vm"])
                if res:
                    lines.append(_wrap(("last copy job: " if res["ok"] else "last copy job FAILED: ") + res["message"],
                                       cols or 80, 11))
        if only and infos[0]["family"]:
            pm = {"alpine": "apk add <pkg>", "arch": "pacman -S <pkg>"}.get(
                infos[0]["family"], "apt install -y <pkg>")
            lines.append(f"  packages : {pm}")
        lines.append("")
        lines.append("Tip: `vm setup python` installs Python + build tools (psycopg2, Pillow, …).")
        if mode == sandbox.HOST:
            lines.append("Plain commands run on the host (admin). `vm mode vm` to switch.")
        elif active:
            lines.append(f"Plain commands run in: {active}   (* = active)")
        else:
            lines.append("Plain commands will ask which system to use.")
    missing = [d.id for d in sandbox.installable(sid)]
    if missing and not only:
        lines.append("Not installed: " + ", ".join(missing) + "  (vm install <name>)")
    if not only:
        proot = sandbox.find_proot()
        lines.append("proot: " + (f"{sandbox.proot_version(proot)}" if proot else "will be fetched on install"))
    return "\n".join(lines)


def _list(sid, cols=80):
    """The catalog, wrapped to the screen width (phones are ~40 columns)."""
    cols = cols or 80
    have = set(sandbox.installed_vms(sid))
    lines = ["Systems you can install", "=======================", ""]
    for d in distros.CATALOG.values():
        mark = "  <- installed" if d.id in have else ""
        lines.append(textwrap.fill(f"{d.id:<8}{d.name} · {d.pkg} · {d.size}{mark}",
                                   width=max(cols, 24), subsequent_indent=" " * 8,
                                   break_long_words=False))
        lines.append(_wrap(d.summary, cols))
        lines.append(_wrap("release: " + d.release_help, cols))
        lines.append("")
    lines += ["Install one or several:", "  vm install debian", "  vm install ubuntu kali arch",
              "  vm install all", ""]
    lines.append(textwrap.fill(
        "You can keep as many as you like. Each has its own /root. "
        "Pick one with `vm use <name>` or `vm shell <name>`.", width=max(cols, 24)))
    return "\n".join(lines)


# ------------------------------------------------------------------ running
def _run(ctx, vm, cmd):
    """Run ``cmd`` inside ``vm`` and return its output."""
    sid = ctx["sid"]
    try:
        sp = sandbox.spec(sid, f"@vm:{vm} {cmd}", "/root")
        p = subprocess.run(sp.argv, cwd=sp.cwd, env=sp.env, capture_output=True,
                           text=True, timeout=RUN_TIMEOUT, stdin=subprocess.DEVNULL)
    except sandbox.SandboxError as e:
        return f"vm: {e}"
    except subprocess.TimeoutExpired:
        return (f"vm: timed out after {RUN_TIMEOUT}s. Long jobs belong in "
                "`vm shell` (no time limit) or run in the background with `&`.")
    except OSError as e:
        return f"vm: {e}"
    return ((p.stdout or "") + (p.stderr or "")).rstrip("\n")


def _start_setup(ctx, vm, profile):
    """Write the setup script into the VM and run it as a background job."""
    sid = ctx["sid"]
    try:
        sandbox.resolve(sid, f"vm:{vm}")           # authorizes + checks the VM is ready
        refused = devsetup.check_target(profile, (sandbox.distro_info(sid, vm) or {}).get("id"))
        if refused:
            return f"vm setup: {refused}"
        text = devsetup.script(profile, sandbox.family(sid, vm))
        path = sandbox.rootfs_path(sid, vm) / "tmp" / f"rconsole-setup-{profile}.sh"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)
        guest = f"/tmp/rconsole-setup-{profile}.sh"
        jid, _job = jobs.start_job(sid, f"@vm:{vm} {devsetup.quoted_path_cmd(guest)}", "/root")
        sandbox.record_setup(sid, vm, profile)      # re-applied automatically after a restore
    except sandbox.SandboxError as e:
        return f"vm setup: {e}"
    except OSError as e:
        return f"vm setup: could not prepare the script: {e}"
    return {"output": f"Setting up '{profile}' in {vm} as job %{jid} — live output below "
                      f"(it keeps going if you leave; `jobs`, `fg %{jid}`).",
            "jobtail": jid, "fg": True}


def _doctor(ctx, vm):
    """Run a battery of checks inside ``vm`` and report each with its timing."""
    sid = ctx["sid"]
    d = sandbox.describe(sid, vm)
    fam = d["family"] or "alpine"
    proot = sandbox.find_proot()
    lines = [f"Doctor: {vm} ({d['distro'] or d['label'] or '?'})", "=" * 24,
             f"proot   : {proot or 'MISSING'} (v{sandbox.proot_version(proot) if proot else '?'})",
             f"seccomp : {'off' if sandbox._seccomp_off() else 'on'}",
             f"kernel  : {platform.release()}  cpu: {platform.machine()}",
             "pid ns  : " + ("own namespace per VM (processes are isolated)" if pidns.active() else
                             "NOT isolated — " + (pidns.probe()[1] or "unavailable")
                             + " (VMs share the server's PID space; see FEATURES.md, RCONSOLE_VM_PIDNS)"),
             ""]
    kind = (sandbox.distro_info(sid, vm) or {}).get("id") or vm       # a clone keeps its distro's mirror
    host = {"alpine": "dl-cdn.alpinelinux.org", "debian": "deb.debian.org",
            "arch": "geo.mirror.pkgbuild.com"}.get(
        kind, "archive.ubuntu.com" if kind == "ubuntu" else "http.kali.org" if kind == "kali"
        else "deb.debian.org")
    if fam == "alpine":
        dns = f"nslookup {host} >/dev/null 2>&1 && echo ok"
        net = f"nc -w 6 {host} 80 </dev/null >/dev/null 2>&1 && echo ok"
        pkg = "apk --version"
    else:
        dns = f"getent hosts {host} | grep -q . && echo ok"
        net = f"timeout 8 bash -c 'exec 3<>/dev/tcp/{host}/80' && echo ok"
        pkg = "pacman -V | grep -m1 -i pacman" if fam == "arch" else "apt-get --version | head -1"
    steps = [
        ("start a shell", "echo ok", lambda o: o.strip() == "ok"),
        ("run programs (ls)", "ls / >/dev/null && echo ok", lambda o: o.strip() == "ok"),
        ("you are root", "id -u", lambda o: o.strip() == "0"),
        ("write to /root", "echo x > /root/.rc-doctor && cat /root/.rc-doctor && rm /root/.rc-doctor",
         lambda o: o.strip() == "x"),
        ("write to /tmp", "echo y > /tmp/.rc-doctor && rm /tmp/.rc-doctor && echo ok",
         lambda o: o.strip() == "ok"),
        (f"DNS ({host})", dns, lambda o: o.strip() == "ok"),
        (f"internet ({host}:80)", net, lambda o: o.strip() == "ok"),
        ("package manager", pkg, lambda o: bool(o.strip())),
    ]
    bad = 0
    for label, cmd, ok in steps:
        t0 = time.time()
        try:
            sp = sandbox.spec(sid, f"@vm:{vm} {cmd}", "/root")
            p = subprocess.run(sp.argv, cwd=sp.cwd, env=sp.env, capture_output=True,
                               text=True, timeout=25, stdin=subprocess.DEVNULL)
            out, err = p.stdout or "", (p.stderr or "").strip()
            good = p.returncode == 0 and ok(out)
        except subprocess.TimeoutExpired:
            out, err, good = "", "timed out", False
        except (sandbox.SandboxError, OSError) as e:
            out, err, good = "", str(e), False
        dt = time.time() - t0
        lines.append(f"{'✓' if good else '✗'} {label} ({dt:.1f}s)")
        if not good:
            bad += 1
            detail = (err or out).strip().splitlines()
            if detail:
                lines.append("    " + detail[0][:90])
    lines.append("")
    if not bad:
        lines.append("All checks passed.")
    else:
        lines.append(f"{bad} check(s) failed. Include this output when asking for help.")
        if any("unknown program" in l or "prooted" in l for l in lines):
            lines.append("Hint: that is a proot too old for this system. Update rconsole "
                         "(it fetches proot 5.5.0) or pick another system.")
    return "\n".join(lines)


def _update(ctx, rest):
    """``vm update [name] [--yes] [--stay] [--log]`` — see :mod:`vmupdate` for the whole story."""
    sid = ctx["sid"]
    if not sandbox.supported():
        return "vm: the VM is unavailable (needs Linux and RCONSOLE_VM=1)."
    yes = "--yes" in rest or "-y" in rest
    want_log = "--log" in rest
    stay = "--stay" in rest
    names = [r for r in rest if not r.startswith("-")]
    vms = sandbox.installed_vms(sid)
    if not vms:
        return _no_vm_reply(sid)
    if names:
        vm = names[0]
        if vm not in vms:
            hint = f"Run `vm install {vm}` first." if vm in distros.CATALOG else "See `vm`."
            return f"vm: '{vm}' is not installed. {hint}"
    elif len(vms) == 1:
        vm = vms[0]                                  # the name is optional with a single system
    else:
        return _picker(sid, "Which system should be updated?", "vm update {vm}", install=False)
    if want_log:
        text = vmupdate.log_tail(sid, vm)
        return text or f"vm: no update log for {vm} yet."
    why = vmupdate.can_start(sid, vm)
    if why:
        return f"vm update: {why}"
    everything = vmupdate.stops_everything(sid, vm)
    running = vmupdate.running_in(sid, vm, everything)
    if vmupdate.has_running(running) and not yes:
        scope = "everything you have running" if everything else f"what runs in {vm}"
        return (f"Updating {vm} locks it until it is done and stops {scope}: "
                f"{vmupdate.describe_running(running)}.\n"
                f"Services restart by themselves afterwards. Continue with: vm update {vm} --yes")
    ok, msg = vmupdate.start(sid, vm, everything, stay=stay)
    return msg if ok else f"vm update: {msg}"


# ----------------------------------------------------- snapshots, clones, templates, ports
def _take_opts(args, valued=("--note", "--desc"), flags=("--yes", "-y", "--shared")):
    """Split ``args`` into positionals and options. Returns ``(positionals, options, error)``."""
    pos, opts, i = [], {}, 0
    while i < len(args):
        a = args[i]
        key, eq, val = a.partition("=")
        if key in valued and eq:
            opts[key] = val
        elif a in valued:
            if i + 1 >= len(args):
                return pos, opts, f"{a} needs a value"
            opts[a] = args[i + 1]
            i += 1
        elif a in flags:
            opts[a] = True
        elif a.startswith("-") and len(a) > 1:
            return pos, opts, f"unknown option {a}"
        else:
            pos.append(a)
        i += 1
    return pos, opts, None


def _ago(ts):
    secs = max(0, int(time.time()) - int(ts or 0))
    for unit, n in (("d", 86400), ("h", 3600), ("min", 60)):
        if secs >= n:
            return f"{secs // n} {unit} ago"
    return "just now"


def _snap_lines(sid, vm, cols):
    snaps = vmsnap.list_snapshots(sid, vm)
    if not snaps:
        return []
    out = [f"{vm}  ({len(snaps)} of {vmsnap.MAX_SNAPSHOTS})"]
    for s_ in snaps:
        line = f"  {s_['name']:<22}{_human(s_.get('bytes', 0)):>9}  {_ago(s_.get('created')):<10}"
        out.append(line + (f" {s_['note']}" if s_.get("note") else ""))
    return out


_SNAPSHOT_HELP = """\
vm snapshot — save a VM at one moment and put it back later

  vm snapshot create [vm] [name] [--note "why"]   save the system AND /root
  vm snapshot list [vm]                             what you have saved
  vm snapshot restore [vm] <name> --yes             put it back (stops what runs in that VM)
  vm snapshot delete [vm] <name>                    free the disk space
  vm clone <vm>@<name> <new>                        start a new VM from a snapshot instead

Up to %d per VM. They are compressed, private to you, and live on the server's data
disk (not in your backup: a system is hundreds of MB). The VM is locked while they run.""" % vmsnap.MAX_SNAPSHOTS


def _snapshot(ctx, rest):
    sid, cols = ctx["sid"], ctx.get("cols") or 80
    if not sandbox.supported():
        return "vm: the VM is unavailable (needs Linux and RCONSOLE_VM=1)."
    action = (rest[0].lower() if rest else "list")
    if action in ("help", "-h", "--help"):
        return _SNAPSHOT_HELP
    action = {"ls": "list", "show": "list", "new": "create", "save": "create", "add": "create",
              "rm": "delete", "remove": "delete", "del": "delete", "revert": "restore", "rollback": "restore"
              }.get(action, action)
    if action not in ("create", "list", "restore", "delete"):
        return f"vm snapshot: unknown subcommand '{action}'\n\n" + _SNAPSHOT_HELP
    pos, opts, err = _take_opts(rest[1:])
    if err:
        return f"vm snapshot: {err}"
    vms = sandbox.installed_vms(sid)
    yes = bool(opts.get("--yes") or opts.get("-y"))

    if action == "list":
        names = [pos[0]] if pos else sorted(set(vms) | set(vmsnap.snapshot_vms(sid)))
        lines = []
        for n in names:
            try:
                lines += _snap_lines(sid, n, cols) + [""]
            except vmsnap.SnapError as e:
                return f"vm snapshot: {e}"
        if not any(lines):
            return ("You have no snapshots yet. Save one with `vm snapshot create` "
                    "(before something risky, like an upgrade).")
        return "Snapshots\n---------\n" + "\n".join(lines).rstrip()

    # create / restore / delete: work out the VM and the snapshot name
    name = None
    if action == "create":
        if len(pos) >= 2:
            vm, name = pos[0], pos[1]
        elif len(pos) == 1 and pos[0] in vms:
            vm = pos[0]
        elif len(pos) == 1:
            vm, name = None, pos[0]
        else:
            vm = None
    else:
        if not pos:
            return f"usage: vm snapshot {action} [vm] <name>" + (" --yes" if action == "restore" else "")
        if len(pos) >= 2:
            vm, name = pos[0], pos[1]
        else:
            vm, name = None, pos[0]
    if vm is None:
        vm, _r, reply = _pick_vm(sid, [], f"vm snapshot {action}",
                                 f"vm snapshot {action} {{vm}}" + (f" {name}" if name else ""))
        if reply:
            return reply
    elif action != "delete" and vm not in vms:
        hint = " Bring it back as a new system with `vm clone <vm>@<name> <new>`." if action == "restore" else ""
        return f"vm: '{vm}' is not installed (see `vm`)." + hint

    if action == "create":
        ok, msg = vmsnap.create_snapshot(sid, vm, name, opts.get("--note", ""))
        if ok and vmupdate.has_running(vmupdate.running_in(sid, vm, False)):
            msg += ("\nSomething is running in it: the copy is taken as it is (like a power cut would leave it). "
                    "Stop the app first for a clean snapshot.")
        return msg if ok else f"vm snapshot: {msg}"
    if action == "delete":
        ok, msg = vmsnap.delete_snapshot(sid, vm, name)
        return msg if ok else f"vm snapshot: {msg}"
    # restore
    if not yes:
        running = vmupdate.describe_running(vmupdate.running_in(sid, vm, False))
        return (f"This replaces EVERYTHING in {vm} (system files and /root) with snapshot '{name}' and stops what "
                f"runs in it{': ' + running if running else ''}. What you changed since then is lost.\n"
                f"Continue with: vm snapshot restore {vm} {name} --yes")
    ok, msg = vmsnap.restore_snapshot(sid, vm, name)
    return msg if ok else f"vm snapshot: {msg}"


def _clone(ctx, rest):
    sid = ctx["sid"]
    if not sandbox.supported():
        return "vm: the VM is unavailable (needs Linux and RCONSOLE_VM=1)."
    if rest[:1] in (["help"], ["-h"], ["--help"]):
        return ("vm clone <vm>[@snapshot] <new>   make a second, independent VM\n"
                "  vm clone debian test          a copy of debian as it is now\n"
                "  vm clone debian@before-upgrade test   from a snapshot instead\n"
                "  vm clone test2                (with one system) a copy of it\n"
                "The copy takes seconds and no download. It has its own /root and processes.")
    pos, _opts, err = _take_opts(rest)
    if err:
        return f"vm clone: {err}"
    if not pos or len(pos) > 2:
        return "usage: vm clone <vm>[@snapshot] <new>"
    if len(pos) == 2:
        source, _, snap = pos[0].partition("@")
        new = pos[1]
    else:
        new = pos[0]
        source, _r, reply = _pick_vm(sid, [], "vm clone", f"vm clone {{vm}} {new}")
        if reply:
            return reply
        snap = ""
    ok, msg = vmsnap.clone(sid, source, new, snap or None)
    return msg if ok else f"vm clone: {msg}"


_TEMPLATE_HELP = """\
vm template — pre-baked VMs: do the setup once, start new ones in seconds

  vm template list                                   templates you can use
  vm template save [vm] <name> [--shared]            freeze a VM you prepared
  vm template bake <name> <distro[:release]> [profile ...] [--shared]
                                                     build one from scratch (e.g. debian python node)
  vm template use <name> <new-vm>                    a new VM from a template
  vm template delete <name> [--shared]

Add --desc "text" to describe it. Secrets (shell history, ~/.ssh, tokens) are never copied in.
--shared (admins) makes it available to every user. `vm setup` lists the profiles for `bake`."""


def _template(ctx, rest):
    sid, cols = ctx["sid"], ctx.get("cols") or 80
    if not sandbox.supported():
        return "vm: the VM is unavailable (needs Linux and RCONSOLE_VM=1)."
    action = (rest[0].lower() if rest else "list")
    if action in ("help", "-h", "--help"):
        return _TEMPLATE_HELP
    action = {"ls": "list", "show": "list", "create": "save", "new": "use", "start": "use", "spawn": "use",
              "rm": "delete", "remove": "delete", "del": "delete", "build": "bake"}.get(action, action)
    if action not in ("list", "save", "bake", "use", "delete"):
        return f"vm template: unknown subcommand '{action}'\n\n" + _TEMPLATE_HELP
    pos, opts, err = _take_opts(rest[1:])
    if err:
        return f"vm template: {err}"
    shared = bool(opts.get("--shared"))
    desc = opts.get("--desc", "")

    if action == "list":
        items = vmsnap.list_templates(sid)
        if not items:
            return ("No templates yet.\n  vm template save <vm> <name>   freeze a VM you set up\n"
                    "  vm template bake <name> debian python   build one from scratch\n"
                    "Then `vm template use <name> <new-vm>` starts a copy in seconds.")
        lines = ["Templates", "---------"]
        for t in items:
            tools = ", ".join(t.get("setups") or []) or "no extra tools"
            head = f"{t['name']:<16}{t.get('label') or t.get('distro')} · {tools} · {_human(t.get('bytes', 0))}"
            lines.append(textwrap.fill(head + (" · shared" if t.get("shared") else ""), width=max(cols, 30),
                                       subsequent_indent=" " * 16, break_long_words=False))
            if t.get("description"):
                lines.append(_wrap(t["description"], cols, 16))
        lines += ["", "Start one: vm template use <name> <new-vm>"]
        return "\n".join(lines)

    if action == "use":
        if len(pos) != 2:
            return "usage: vm template use <name> <new-vm>"
        ok, msg = vmsnap.use_template(sid, pos[0], pos[1])
        return msg if ok else f"vm template: {msg}"

    if action == "delete":
        if len(pos) != 1:
            return "usage: vm template delete <name> [--shared]"
        ok, msg = vmsnap.delete_template(sid, pos[0], shared=shared)
        return msg if ok else f"vm template: {msg}"

    if action == "bake":
        if len(pos) < 2:
            return "usage: vm template bake <name> <distro[:release]> [profile ...]   e.g. vm template bake pydev debian python node"
        profiles = [p for chunk in pos[2:] for p in chunk.replace(",", " ").split()]
        ok, msg = vmsnap.bake_template(sid, pos[0], pos[1], profiles, shared=shared, description=desc)
        return msg if ok else f"vm template: {msg}"

    # save
    vms = sandbox.installed_vms(sid)
    if not pos:
        return "usage: vm template save [vm] <name> [--shared]"
    if len(pos) >= 2:
        vm, name = pos[0], pos[1]
    else:
        vm, name = None, pos[0]
    if vm is None:
        vm, _r, reply = _pick_vm(sid, [], "vm template save", f"vm template save {{vm}} {name}")
        if reply:
            return reply
    elif vm not in vms:
        return f"vm: '{vm}' is not installed (see `vm`)."
    ok, msg = vmsnap.save_template(sid, vm, name, shared=shared, description=desc)
    return msg if ok else f"vm template: {msg}"


_PORTS_HELP = """\
vm ports — every TCP port a VM is listening on

  vm ports [vm]                      list them (all your VMs when none is named)
  vm ports open <port> [name]        publish it at /<name>/ (same as `expose <port> <name>`)
  vm ports close <port>              stop publishing it

Add --vm <name> to open/close when two VMs could own the port. The dashboard shows the same list
with a switch per port."""


def _ports(ctx, rest):
    sid = ctx["sid"]
    if not sandbox.supported():
        return "vm: the VM is unavailable (needs Linux and RCONSOLE_VM=1)."
    action = rest[0].lower() if rest else "list"
    if action in ("help", "-h", "--help"):
        return _PORTS_HELP
    vms = sandbox.installed_vms(sid)
    if not vms:
        return _no_vm_reply(sid)
    if action in ("open", "expose", "on", "close", "unexpose", "off"):
        on = action in ("open", "expose", "on")
        pos, opts, err = _take_opts(rest[1:], valued=("--vm", "--name"))
        if err:
            return f"vm ports: {err}"
        if not pos or not pos[0].isdigit():
            return f"usage: vm ports {action} <port>" + (" [name]" if on else "") + "  [--vm <name>]"
        port = int(pos[0])
        name = pos[1] if len(pos) > 1 else opts.get("--name")
        want = opts.get("--vm")
        if want and want not in vms:
            return f"vm: '{want}' is not installed (see `vm`)."
        owners = [want] if want else [v for v in vms if any(r["port"] == port for r in vmports.scan(sid, v))]
        if not owners and not on:
            owners = vms[:1]                          # closing only needs the exposure
        if not owners:
            return f"vm ports: nothing in your systems is listening on port {port} (see `vm ports`)."
        if len(owners) > 1:
            return f"vm ports: more than one system listens on {port} ({', '.join(owners)}); add --vm <name>."
        ok, msg, _n = vmports.toggle(sid, owners[0], port, on, name)
        return msg if ok else f"vm ports: {msg}"
    if action == "list":
        target = rest[1] if len(rest) > 1 else None
    elif action in vms:
        target = action
    else:
        return f"vm ports: unknown subcommand '{action}'\n\n" + _PORTS_HELP
    if target and target not in vms:
        return f"vm: '{target}' is not installed (see `vm`)."
    out = []
    for vm in ([target] if target else vms):
        rows = vmports.scan(sid, vm)
        if not rows and not target and len(vms) > 1:
            continue
        out.append(f"{vm}: " + (f"{len(rows)} listening port(s)" if rows else "nothing is listening"))
        for r in rows:
            proxy = f"/{r['exposed']}/" if r["exposed"] else ("-" if r["proxyable"] else "n/a")
            out.append(f"  {r['port']:>5}  {r['addr']:<12} pid {r['pid']:<5} proxy {proxy:<16} {r['cmd'][:40]}")
            if r["why"]:
                out.append(f"         {r['why']}")
    if not out:
        return "Nothing is listening in any of your systems."
    out.append("")
    out.append("Publish one: vm ports open <port> [name]")
    return "\n".join(out)


# ------------------------------------------------------------------- command
@commands.command("vm")
def cmd_vm(ctx, args):
    sid = ctx["sid"]
    cols = ctx.get("cols")
    sub = args[0].lower() if args else "status"
    rest = args[1:]

    if sub in ("status", "info"):
        return _status(sid, cols, rest[0] if rest else None)

    if sub in ("help", "-h", "--help"):
        return "vm — your Linux systems\n" + _USAGE

    if sub in ("list", "ls", "distros", "images", "available", "options"):
        return _list(sid, cols)

    if sub == "install":
        choices = distros.join_release_args(rest) or [None]
        everything = any(c.lower() == "all" for c in choices)
        if everything:
            choices = list(distros.CATALOG)
        ok, msg = sandbox.install_many(sid, choices, skip_installed=everything)
        return f"vm: {msg}"

    if sub == "shell":
        vm, _rest, reply = _pick_vm(sid, rest, "vm shell", "vm shell {vm}")
        if reply:
            return reply
        try:
            sandbox.resolve(sid, f"vm:{vm}")
        except sandbox.SandboxError as e:
            return f"vm: {e}"
        # The PTY layer re-authorizes this on spawn; '@vm:<id>' pins the system.
        return {"pty": True, "cmd": f"@vm:{vm}"}

    if sub == "run":
        rest = list(rest)
        named = None
        if rest[:1] in (["--vm"], ["-n"]) and len(rest) >= 2:
            named, rest = rest[1], rest[2:]
        if not rest:
            return "usage: vm run [--vm <name>] <command>"
        if named:
            if named not in sandbox.installed_vms(sid):
                return f"vm: '{named}' is not installed (see `vm`)."
            vm = named
        else:
            vm, _r, reply = _pick_vm(sid, [], "vm run", "vm run --vm {vm} " + " ".join(rest))
            if reply:
                return reply
        return _run(ctx, vm, " ".join(rest))

    if sub == "use":
        if not rest:
            return "usage: vm use <name>   (see `vm` for your systems)"
        ok, msg = sandbox.set_mode(sid, sandbox.VM, rest[0])
        if not ok:
            return f"vm: {msg}"
        sandbox.reset_cwds(sid)
        return f"Using {rest[0]}: plain commands now run there. (tab directories reset)"

    if sub == "mode":
        if not rest:
            cur = sandbox.current_target(sid)
            return f"mode: {sandbox.effective_mode(sid)}" + (f" ({cur})" if cur else " (choose a system)")
        want = rest[0].lower()
        name = rest[1] if len(rest) > 1 else None
        if want == sandbox.VM and not sandbox.installed(sid):
            return _no_vm_reply(sid)
        ok, msg = sandbox.set_mode(sid, want, name)
        if not ok:
            if want == sandbox.VM and "several systems" in (msg or ""):
                return {"output": "Which system should plain commands run in?",
                        "choice": sandbox.choice(sid, install=False)}
            return f"vm: {msg}"
        sandbox.reset_cwds(sid)
        cur = sandbox.current_target(sid)
        where = "host" if cur == sandbox.HOST else f"vm ({cur[3:]})" if cur else want
        return f"mode: {where} — plain commands run there now. (tab directories reset)"

    if sub in ("reset", "remove"):
        yes = "--yes" in rest
        names = [r for r in rest if r != "--yes"]
        vms = sandbox.installed_vms(sid)
        if sub == "remove" and names[:1] == ["all"]:
            targets = vms
        elif names:
            targets = [n for n in names if n in vms]
            missing = [n for n in names if n not in vms]
            if missing:
                return f"vm: not installed: {', '.join(missing)} (see `vm`)."
        elif len(vms) == 1:
            targets = vms
        elif not vms:
            return "vm: you have no systems."
        else:
            return (f"vm: which one? Name it: vm {sub} <name> --yes   (yours: {', '.join(vms)})")
        what = ("system files (your /root is kept)" if sub == "reset"
                else "the system AND everything in its /root")
        if not yes:
            return (f"This deletes {what} of: {', '.join(targets)}.\n"
                    f"Re-run with --yes to confirm: vm {sub} {' '.join(names)} --yes".replace("  ", " "))
        for vm in targets:
            reason = sandbox.busy_reason(sid, vm)
            if reason:
                return f"vm: {reason}"
        for vm in targets:
            sandbox.reset(sid, vm, keep_home=(sub == "reset"))
        if sandbox.effective_mode(sid) == sandbox.VM and not sandbox.installed(sid) \
                and sandbox.host_allowed(sid):
            sandbox.set_mode(sid, sandbox.HOST)       # don't strand commands without a VM
        sandbox.reset_cwds(sid)
        verb = "removed" if sub == "remove" else "reset (run `vm install <name>` to recreate)"
        kept = [f"{n} ({len(vmsnap.list_snapshots(sid, n))})" for n in targets if vmsnap.list_snapshots(sid, n)]
        note = (f"\nIts snapshots are kept: {', '.join(kept)}. `vm clone <vm>@<name> <new>` makes a VM from one; "
                "`vm snapshot delete` frees the space.") if kept else ""
        return f"vm: {', '.join(targets)} {verb}." + note

    if sub in ("setup", "dev", "tools"):
        if not rest or rest[0] in ("list", "help", "-h"):
            return ("Install a ready-made toolchain inside a VM:\n\n" + devsetup.describe() +
                    "\n\nUsage: vm setup <profile> [name]      e.g. vm setup python\n"
                    "It runs as a background job and shows progress; `vm setup python` is what "
                    "you need for pip packages such as psycopg2, Pillow, lxml or mysqlclient.\n"
                    "`vm setup docker` installs the client only (no daemon can run in a VM); "
                    "`vm setup kali` works in a Kali VM only.")
        profile = rest[0].lower()
        if profile == "gui":                      # gui [phone|pc|all]: the asking screen decides by default
            kind = rest[1].lower() if len(rest) > 1 else ""
            if kind in ("phone", "pc", "all"):
                rest = [rest[0], *rest[2:]]
            else:
                kind = gui.client_kind()
            profile = f"gui-{kind}"
        if profile not in devsetup.PROFILES:
            return (f"vm setup: unknown profile '{profile}'.\n\n" + devsetup.describe())
        vm, _r, reply = _pick_vm(sid, rest[1:], f"vm setup {profile}", f"vm setup {profile} {{vm}}")
        if reply:
            return reply
        return _start_setup(ctx, vm, profile)

    if sub in ("update", "upgrade"):
        return _update(ctx, rest)

    if sub in ("ps", "kill", "deps"):
        flags = [a for a in rest if a.startswith("--")]
        pos = [a for a in rest if not a.startswith("--")]
        action = None
        if sub == "deps" and pos and pos[0] in ("capture", "restore", "show"):
            action, pos = pos[0], pos[1:]
        pid = None
        if sub == "kill":
            if not pos or not pos[0].isdigit():
                return "usage: vm kill <pid> [name] [--9]"
            pid, pos = int(pos[0]), pos[1:]
        vms = sandbox.installed_vms(sid)
        if not vms:
            return _no_vm_reply(sid)
        name = pos[0] if pos else sandbox.active_vm(sid) or (vms[0] if len(vms) == 1 else None)
        if not name:
            return _picker(sid, "Which system?", f"vm {sub} " + (f"{pid} " if pid else "") + "{vm}", install=False)
        if name not in vms:
            return f"vm: '{name}' is not installed (see `vm`)."
        if sub == "ps":
            rows = pidns.vm_procs(sid, name)
            if not rows:
                return f"{name}: nothing is running."
            out = [f"{name}: {len(rows)} process(es)" + ("" if pidns.running(sid, name) else
                   "  (no PID namespace: host PIDs)"), "  PID  STAT  RSS(MB)  CPU(s)  COMMAND"]
            out += [f"{r['pid']:>5}  {r['state']:<4}  {r['rss_kb'] / 1024:>7.1f}  {r['cpu_s']:>6}  {r['cmd'][:60]}"
                    for r in rows]
            return "\n".join(out)
        if sub == "kill":
            import signal
            ok = pidns.kill_proc(sid, name, pid, signal.SIGKILL if "--9" in flags else signal.SIGTERM)
            return f"{name}: signalled {pid}." if ok else f"{name}: no process {pid} here (see `vm ps {name}`)."
        reason = sandbox.busy_reason(sid, name)
        if reason:
            return f"vm: {reason}"
        if action == "capture":
            ok, msg = vmdeps.capture(sid, name, force=True)
            return f"{name}: " + ("recorded — " + vmdeps.summary(sid, name) if ok else "could not record: " + msg)
        if action == "restore":
            ok, failed = vmdeps.restore(sid, name)
            return f"{name}: " + ("everything reinstalled." if ok else "some items failed: " + failed)
        rep = vmdeps.last_report(sid, name)
        text = f"{name}: {vmdeps.summary(sid, name)}"
        if rep:
            text += "\nlast restore: " + ("ok" if rep["ok"] else "failed: " + "; ".join(rep["failed"][:5]))
        return text

    if sub in ("snapshot", "snapshots", "snap"):
        return _snapshot(ctx, rest)

    if sub == "clone":
        return _clone(ctx, rest)

    if sub in ("template", "templates", "tpl"):
        return _template(ctx, rest)

    if sub in ("ports", "port"):
        return _ports(ctx, rest)

    if sub in ("doctor", "check", "diagnose"):
        vms = sandbox.installed_vms(sid)
        name = rest[0] if rest else sandbox.active_vm(sid)
        if not vms:
            return _no_vm_reply(sid)
        if not name:
            return _picker(sid, "Which system should I check?", "vm doctor {vm}", install=False)
        if name not in vms:
            return f"vm: '{name}' is not installed (see `vm`)."
        reason = sandbox.busy_reason(sid, name)
        if reason:
            return f"vm: {reason}"
        return _doctor(ctx, name)

    return f"vm: unknown subcommand '{sub}'\n{_USAGE}"
