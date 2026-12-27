"""ra-apps: user-made apps installed from GitHub repositories called ``ra-app-<name>``.

An app is a Python program with a ``metadata.json`` at its top level (see sdk/rconsole_apps, a copy of
github.com/Salehin-07/rconsole-apps). It never runs inside the console process: a web or background app
is an ordinary supervised *service* (``app-<name>``) published with ``expose`` at ``/<name>/``, and a
console command starts one short-lived process. apprunner.py launches both.

An app is NOT sandboxed: it runs on the host as the console's user. So only admins may install, apps
from owners outside RCONSOLE_APPS_TRUSTED need an explicit confirmation, and nothing updates by itself.

Layout: every app lives in ``/home/apps/<name>/{code,data,site}`` of the system it was installed in.
On the host ``/home/apps`` is a link to ``<data>/apps`` (so it stays on the persistent disk); in a VM it is
``<vm>/apps`` mounted into the guest. ``<data>/apps/apps.json`` is the list. ``site`` holds pip
dependencies; it is not backed up and is rebuilt on first start."""
import copy
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

import config

HERE = Path(__file__).resolve().parent
SDK_DIR = HERE / "sdk"
if str(SDK_DIR) not in sys.path:
    sys.path.append(str(SDK_DIR))

from rconsole_apps import manifest  # noqa: E402

ROOT = config.DATA_DIR / "apps"
HOST_HOME = Path(os.environ.get("RCONSOLE_APPS_HOME") or "/home/apps")
GUEST_HOME = "/home/apps"
HOST = "host"
REGISTRY = ROOT / "apps.json"
STORE_CACHE = ROOT / "store.json"
KEPT = ROOT / "kept.json"          # uninstalled apps whose data was kept: name -> repository
PREFIX = manifest.REPO_PREFIX
MAX_ZIP = 64 * 1024 * 1024
MAX_UNPACKED = 256 * 1024 * 1024
MAX_FILES = 5000
STORE_TTL = 600
DESCRIBE_TTL = 24 * 3600      # an unchanged repository is not read again for this long
SEARCH_PAGES = 3
TOPIC = "rconsole-app"             # how other people's apps are found in the store
RETRY_AFTER_ERROR = 60
PORTS = range(18000, 19000)
OWNER_RE = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})"
SHELL_WORDS = frozenset({"sudo", "cd", "echo", "exit", "export", "set", "source", "alias", "unalias", "test",
                         "true", "false", "read", "exec", "eval", "if", "for", "while", "kill", "pwd", "type"})

_lock = threading.RLock()
_store_failed = [0.0, ""]
_refresh_lock = threading.Lock()
_files = {}                         # path -> (signature, parsed JSON)
_local = threading.local()
EXTRA_KEYS = manifest.LINK_KEYS + ("license", "tags")


class AppError(Exception):
    pass


# ------------------------------------------------------------------ registry
def _read_json(path):
    """A JSON file, parsed once per change (both files here are read on every dashboard poll)."""
    try:
        st = os.stat(path)
        sig = (st.st_mtime_ns, st.st_size, st.st_ino)
        hit = _files.get(path)
        if not hit or hit[0] != sig:
            hit = _files[path] = (sig, json.loads(path.read_text(encoding="utf-8")))
        return hit[1]
    except (OSError, ValueError):
        return None


def installed():
    """``{name: record}`` of every installed app (a copy the caller may change)."""
    data = _read_json(REGISTRY)
    return copy.deepcopy(data) if isinstance(data, dict) else {}


def _write(path, data):
    config.ensure_private_dir(ROOT)
    fd, tmp = tempfile.mkstemp(dir=ROOT, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def system_of(rec):
    return (rec or {}).get("system") or HOST


def app_dir(name, rec=None):
    """Where an app's files are on the server's disk."""
    rec = rec or installed().get(name) or kept_records().get(name)
    system = system_of(rec)
    if system == HOST:
        return ROOT / name
    import sandbox
    return sandbox.vm_dir(rec["owner"], system[3:]) / sandbox.APPS_DIRNAME / name


def host_dir(name):
    """The path a host app (and its user) sees: ``/home/apps/<name>`` when the link is in place."""
    try:
        if os.path.samefile(HOST_HOME, ROOT):
            return HOST_HOME / name
    except OSError:
        pass
    return ROOT / name


def shown_path(name, rec=None):
    rec = rec or installed().get(name)
    return f"{GUEST_HOME}/{name}" if system_of(rec) != HOST else str(host_dir(name))


def ensure_home():
    """Make ``/home/apps`` a link to the apps folder. Whatever was already there is moved in, never deleted.
    Returns ``False`` when this server does not let us (the apps then stay under ``<data>/apps``)."""
    if os.name == "nt":
        return False
    try:
        config.ensure_private_dir(ROOT)
        if HOST_HOME.is_symlink():
            return os.path.realpath(HOST_HOME) == os.path.realpath(ROOT)
        if HOST_HOME.is_dir():
            if os.path.samefile(HOST_HOME, ROOT):
                return True
            for child in list(HOST_HOME.iterdir()):
                if not os.path.lexists(ROOT / child.name):
                    shutil.move(str(child), str(ROOT / child.name))
            HOST_HOME.rmdir()                       # fails, and keeps everything, if something stayed behind
        os.symlink(ROOT, HOST_HOME)
        return True
    except OSError:
        return False


def service_name(name):
    return f"app-{name}"


def trusted_owners():
    raw = os.environ.get("RCONSOLE_APPS_TRUSTED") or "Salehin-07"
    return [o.strip() for o in raw.split(",") if re.fullmatch(OWNER_RE, o.strip())]


def is_trusted(owner):
    return owner.lower() in {o.lower() for o in trusted_owners()}


# ------------------------------------------------------------------ sources
def parse_source(source):
    """``("dir", path)``, ``("github", owner, name)`` or ``("name", name)``."""
    s = (source or "").strip()
    if s.startswith(("/", "./", "../", "~")):
        return ("dir", Path(s).expanduser())
    s = re.sub(r"^(https?://)?github\.com/", "", s).rstrip("/")
    s = s[:-4] if s.endswith(".git") else s
    m = re.fullmatch(rf"(?:({OWNER_RE})/)?([A-Za-z0-9-]+)", s)
    if not m:
        raise AppError("give an app name, owner/name, a GitHub address or a local folder")
    name = m.group(2).lower()
    name = name[len(PREFIX):] if name.startswith(PREFIX) else name
    if not manifest.NAME_RE.match(name):
        raise AppError(f"'{name}' is not a valid app name")
    return ("github", m.group(1), name) if m.group(1) else ("name", name)


def _download(url, limit):
    import requests
    try:
        with requests.get(url, stream=True, timeout=(10, 30)) as r:
            if r.status_code == 404:
                raise AppError("that repository was not found (it must be public)")
            r.raise_for_status()
            buf = io.BytesIO()
            for chunk in r.iter_content(65536):
                buf.write(chunk)
                if buf.tell() > limit:
                    raise AppError("the app is too large")
            return buf.getvalue()
    except requests.RequestException as e:
        raise AppError(f"download failed: {e}") from None


def unpack(blob, dest):
    """Unpack a GitHub zip (one top folder) into ``dest``. Returns the commit id GitHub puts in the
    archive comment (``""`` if none). Links and paths that leave the folder are refused."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        raise AppError("the download is not a zip file") from None
    with zf:
        items = zf.infolist()
        if len(items) > MAX_FILES or sum(i.file_size for i in items) > MAX_UNPACKED:
            raise AppError("the app is too large")
        for info in items:
            path = PurePosixPath(info.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in info.filename or ":" in info.filename:
                raise AppError("the archive has an unsafe path")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise AppError("the app contains a symbolic link, which is not allowed")
            if info.is_dir() or len(path.parts) < 2:
                continue
            target = Path(dest).joinpath(*path.parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
        commit = zf.comment.decode("ascii", "replace").strip()
        return commit if re.fullmatch(r"[0-9a-f]{40}", commit) else ""


def _resolve_name(name):
    """A bare name: a trusted owner's repository wins, else the only one in the store."""
    listing, note = store()
    hits = [a for a in listing if a["name"] == name]
    best = [a for a in hits if a["trusted"]] or hits
    if len(best) == 1:
        return best[0]["owner"], name
    if best:
        raise AppError("several people publish this app, choose one:\n" +
                       "\n".join(f"  app install {a['owner']}/{name}" for a in best))
    owners = trusted_owners()
    if owners:
        return owners[0], name          # not in the store (yet): try the first trusted owner
    raise AppError(f"no app called '{name}'{'; ' + note if note else ''}")


def _stage(source, stage):
    """Put the app's files into ``stage``. Returns ``(metadata, repo, commit)``."""
    kind = parse_source(source)
    repo, commit = "", ""
    if kind[0] == "dir":
        folder = kind[1].resolve()
        if not folder.is_dir():
            raise AppError(f"no folder {folder}")
        shutil.copytree(folder, stage, dirs_exist_ok=True, symlinks=False,
                        ignore=shutil.ignore_patterns(".git", ".data", "__pycache__", ".venv", "node_modules"))
        repo, expected = str(folder), None
    else:
        owner, name = (kind[1], kind[2]) if kind[0] == "github" else _resolve_name(kind[1])
        commit = unpack(_download(f"https://codeload.github.com/{owner}/{PREFIX}{name}/zip/HEAD", MAX_ZIP), stage)
        repo, expected = f"{owner}/{PREFIX}{name}", PREFIX + name
    try:
        meta = manifest.load(stage, expected)
    except manifest.ManifestError as e:
        raise AppError(str(e)) from None
    return meta, repo, commit


# ------------------------------------------------------------------ install / remove
def _version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def _free_port():
    import exposure
    used = {r.get("port") for r in installed().values()} | {e["port"] for e in exposure.list_all()}
    for port in PORTS:
        if port in used or port == exposure.server_port():
            continue
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    raise AppError("no free port for the app")


def _check_clashes(meta, old):
    import commands
    import exposure
    import services
    name = meta["name"]
    if not old:
        if meta["web"] and exposure.get(name):
            raise AppError(f"/{name}/ is already exposed; remove it first (expose rm {name})")
        if services.get(service_name(name)):
            raise AppError(f"a service called {service_name(name)} already exists")
    mine = {c["name"] for c in (old or {}).get("commands", [])}
    for c in meta["commands"]:
        word = c["name"]
        other = command_for(word)
        if (word in commands.COMMANDS or word in SHELL_WORDS or (other and other != name)
                or (word not in mine and shutil.which(word))):
            raise AppError(f"the command '{word}' is already taken on this system")


def command_line(name, *extra):
    rec = installed().get(name)
    if system_of(rec) != HOST:
        return " ".join(shlex.quote(a) for a in ["sh", f"{GUEST_HOME}/{name}/run.sh", *extra])
    argv = [sys.executable, str(HERE / "apprunner.py"), name, *extra]
    return subprocess.list2cmdline(argv) if os.name == "nt" else " ".join(shlex.quote(a) for a in argv)


def _start(name, rec, actor):
    """(Re)create the supervised service of a web or background app."""
    if not (rec["web"] or rec["background"]):
        return
    import services
    system = system_of(rec)
    if system != HOST:
        _write_launcher(name, rec)
        actor = rec["owner"]
    cmd = command_line(name)
    ok, msg = services.add(service_name(name), actor, cmd if os.name == "nt" else "exec " + cmd, system,
                           expose=(rec["port"], name) if rec["web"] else None,
                           public=rec["public"], rewrite=(rec["web"] or {}).get("rewrite", True))
    if not ok:
        raise AppError(msg)


def _stop(name):
    import services
    if services.get(service_name(name)):
        services.remove(service_name(name), "", is_admin=True)


def _put(path, text):
    """Write ``text`` unless it is there already. A link planted by the guest is replaced, never followed."""
    if not path.is_symlink():
        try:
            if path.read_text(encoding="utf-8") == text:
                return
        except (OSError, UnicodeError):
            pass
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _solid(path, base):
    """``path`` is really below ``base``: no part of it was swapped for a link (a VM can write there)."""
    return os.path.realpath(path) == os.path.join(os.path.realpath(base), os.path.relpath(path, base))


def _write_launcher(name, rec):
    """The files a VM app needs inside the VM: a copy of the SDK and ``run.sh`` (the guest's apprunner)."""
    home = app_dir(name, rec)
    if not _solid(home, home.parent):
        raise AppError(f"the folder of '{name}' was replaced by a link; remove it and install again")
    sdk = home / "sdk"
    pkg = sdk / "rconsole_apps"
    for folder in (sdk, pkg):
        if folder.is_symlink():
            folder.unlink()
        folder.mkdir(parents=True, exist_ok=True)
    for src in (SDK_DIR / "rconsole_apps").glob("*.py"):
        _put(pkg / src.name, src.read_text(encoding="utf-8"))
    q = shlex.quote
    d = f"{GUEST_HOME}/{name}"
    env = {"PYTHONPATH": f"{d}/code:{d}/sdk:{d}/site", "PYTHONUNBUFFERED": "1", "RA_APP_NAME": name,
           "RA_APP_DATA": f"{d}/data", "RA_APP_WORKSPACE": "/root", "RA_APP_PREFIX": f"/{name}" if rec["web"] else ""}
    if rec.get("port"):
        env.update(RA_APP_PORT=str(rec["port"]), PORT=str(rec["port"]), HOST="127.0.0.1")
    lines = ["#!/bin/sh", "# Written by Rconsole; changes are overwritten.",
             *[f"export {k}={q(v)}" for k, v in env.items()]]
    reqs = rec.get("requirements") or []
    if reqs:
        mark = f"{d}/site/.ok-{hashlib.sha256(json.dumps(reqs).encode()).hexdigest()[:16]}"
        lines += [f"if [ ! -f {q(mark)} ]; then",
                  f"  rm -rf {q(d + '/site')}",
                  f"  python3 -m pip install --disable-pip-version-check --no-input --target {q(d + '/site')} "
                  + " ".join(map(q, reqs)) + " >&2 || exit 1",
                  f"  : > {q(mark)}",
                  "fi"]
    lines += [f'[ "$1" = --command ] || cd {q(d + "/code")} || exit 1',
              f'exec python3 {q(d + "/code/" + rec["entry"])} "$@"']
    _put(home / "run.sh", "\n".join(lines) + "\n")


def sync_vm(owner, vm):
    """Keep a VM's apps runnable (after a rebuild, restore or Rconsole update). Cheap when nothing changed."""
    for name, rec in installed().items():
        if system_of(rec) == f"vm:{vm}" and rec.get("owner") == owner and (app_dir(name, rec) / "code").is_dir():
            try:
                _write_launcher(name, rec)
            except AppError:
                pass                                # never block the VM; the app itself will not start


def _prepare_vm(owner, system):
    """Check that ``system`` can take an app."""
    import sandbox
    vm = system[3:]
    try:
        sandbox.resolve(owner, system)
    except sandbox.NeedVmChoice:
        raise AppError("choose a VM first (--vm <name>)") from None
    except sandbox.SandboxError as e:
        raise AppError(str(e)) from None
    rootfs = sandbox.rootfs_path(owner, vm)
    if not any(os.path.lexists(rootfs / p) for p in ("usr/bin/python3", "usr/local/bin/python3", "bin/python3")):
        raise AppError(f"{vm} has no Python. Run `vm setup python` in it first, or install on the host (--host).")
    apps_dir = sandbox.vm_dir(owner, vm) / sandbox.APPS_DIRNAME
    mount = rootfs / "home" / "apps"
    if not apps_dir.exists():
        apps_dir.mkdir()
        if mount.is_dir() and not mount.is_symlink():       # something is already in the VM's /home/apps: keep it
            for child in list(mount.iterdir()):
                shutil.move(str(child), str(apps_dir / child.name))
    sandbox.mount_point(owner, vm)


def install(source, actor, public=False, yes=False, update=False, system=None):
    """Install (or, with ``update``, replace the code of) an app. Returns ``(ok, message)``."""
    from version import __version__
    with _lock:
        try:
            config.ensure_private_dir(ROOT)
            with tempfile.TemporaryDirectory(dir=ROOT, prefix=".stage-") as tmp:
                stage = Path(tmp) / "code"
                stage.mkdir()
                meta, repo, commit = _stage(source, stage)
                name = meta["name"]
                old = installed().get(name)
                if old and not update:
                    return False, f"'{name}' is already installed (use: app update {name})"
                if old and old["repo"].lower() != repo.lower():
                    return False, f"'{name}' was installed from {old['repo']}; remove it first"
                before = None if old else kept_data().get(name)
                if before and before.lower() != repo.lower():
                    return False, (f"data kept from {before} is still here; delete it first "
                                   f"(app uninstall {name}) so another app cannot read it")
                need = str(json.loads((stage / "metadata.json").read_text("utf-8-sig")).get("rconsole") or "")
                if need and _version_tuple(need) > _version_tuple(__version__):
                    return False, f"'{name}' needs Rconsole {need}; this is {__version__}"
                local = parse_source(repo)[0] == "dir"
                trusted = local or is_trusted(repo.split("/")[0])
                if not (trusted or yes or (old and old.get("commit") == commit)):
                    return False, (f"CONFIRM: {meta['title']} {meta['version']} comes from {repo}, which is not a "
                                   "trusted owner. An app is not sandboxed: it can read and change everything "
                                   "this console can. Check its code, then run the command again with --yes.")
                _check_clashes(meta, old)
                if old and system and system != system_of(old):
                    return False, f"'{name}' is installed on {system_of(old)}; uninstall it first to move it"
                target = system_of(old) if old else (system or HOST)
                owner = old.get("owner") if old else actor
                place = {"system": target, "owner": owner}
                if target == HOST:
                    ensure_home()
                else:
                    _prepare_vm(owner, target)
                if old:
                    _stop(name)
                home = app_dir(name, place)
                if os.path.lexists(home) and not _solid(home, home.parent):
                    return False, f"{shown_path(name, place)} is a link; remove it first"
                if before:                                  # data kept on another system comes along
                    was = app_dir(name, kept_records()[name])
                    if was != home and (was / "data").is_dir() and not os.path.lexists(home / "data"):
                        home.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(was / "data"), str(home / "data"))
                        shutil.rmtree(was, ignore_errors=True)
                        _forget_data(name, kept_records()[name])
                (home / "data").mkdir(parents=True, exist_ok=True)
                if not _solid(home / "data", home.parent):
                    return False, f"the data folder of '{name}' is a link; remove it first"
                for rel in meta["files"]:                   # so a shared folder is there to drop files into
                    if rel.startswith("data/") and "." not in rel.rsplit("/", 1)[1]:
                        spot = home / rel
                        if os.path.realpath(spot.parent).startswith(os.path.realpath(home)):
                            spot.mkdir(parents=True, exist_ok=True)
                previous = home / "previous"
                shutil.rmtree(previous, ignore_errors=True)
                if (home / "code").exists():
                    os.replace(home / "code", previous)
                os.replace(stage, home / "code")
                rec = {k: meta[k] for k in ("title", "version", "description", "author", "icon", "entry",
                                            "web", "commands", "background", "requirements", "files", "lazy_data")}
                rec.update(place)
                rec.update({k: meta[k] for k in EXTRA_KEYS})
                rec.update(logo=manifest.logo_src(meta["logo_url"], "" if local else repo, commit), repo=repo, commit=commit, trusted=trusted, public=bool(public or (old or {}).get("public")),
                           port=(old or {}).get("port") or (_free_port() if meta["web"] else None),
                           enabled=(old or {}).get("enabled", True), installed=int(time.time()))
                data = installed()
                data[name] = rec
                _write(REGISTRY, data)
                try:
                    if rec["enabled"]:
                        _start(name, rec, actor)
                except AppError as e:
                    if old:
                        data[name] = old
                        shutil.rmtree(home / "code", ignore_errors=True)
                        os.replace(previous, home / "code")
                        _write(REGISTRY, data)
                        if old["enabled"]:
                            _start(name, old, actor)
                    else:
                        del data[name]
                        _write(REGISTRY, data)
                        shutil.rmtree(home / "code" if before else home, ignore_errors=True)
                    return False, str(e)
                shutil.rmtree(previous, ignore_errors=True)
                if before:
                    kept = kept_records()
                    kept.pop(name, None)
                    _write(KEPT, kept)
        except AppError as e:
            return False, str(e)
        except OSError as e:
            return False, f"could not install: {e}"
        lines = [f"{'Updated' if old else 'Installed'} {rec['title']} {rec['version']} from {repo}"
                 + (f" @{commit[:7]}" if commit else ""),
                 f"On {rec['system']}, in {shown_path(name, rec)}/"]
        if rec["web"]:
            lines.append(f"Open /{name}/ (starting now; logs: app logs {name})")
        if rec["commands"]:
            lines.append("Commands: " + ", ".join(c["name"] for c in rec["commands"]))
        return True, "\n".join(lines)


def update(name, actor, yes=False):
    rec = installed().get(name)
    if not rec:
        return False, f"'{name}' is not installed"
    source = rec["repo"]
    return install(source, actor, yes=yes, update=True)


def _data_prefix(name, rec):
    """The repo-storage key of an app's data folder."""
    system = system_of(rec)
    if system == HOST:
        return f"apps/{name}/data"
    return "vm/" + (app_dir(name, rec) / "data").relative_to(config.VM_DIR).as_posix()


def _forget_data(name, rec):
    import gitstore
    gitstore.forget(_data_prefix(name, rec))


def kept_records():
    """``{name: {repo, system, owner}}`` of uninstalled apps whose data was kept."""
    data = _read_json(KEPT)
    if not isinstance(data, dict):
        return {}
    return {n: dict(v) if isinstance(v, dict) else {"repo": v, "system": HOST} for n, v in data.items()}


def kept_data():
    """``{name: repo}`` of uninstalled apps whose data was kept."""
    return {name: rec["repo"] for name, rec in kept_records().items()}


def uninstall(name, keep_data=False):
    """Remove an app and, unless ``keep_data``, everything it stored. Also deletes data kept earlier."""
    name = (name or "").lower()
    if not manifest.NAME_RE.match(name):        # it becomes a folder name below
        return False, f"'{name}' is not a valid app name"
    with _lock:
        data = installed()
        rec = data.pop(name, None)
        kept = kept_records()
        home = app_dir(name, rec)
        where = rec or kept.get(name) or {"system": HOST}
        if not rec:
            if keep_data or not (name in kept or (home / "data").is_dir()):
                return False, f"'{name}' is not installed"
        else:
            _stop(name)
            _write(REGISTRY, data)
        for sub in ("code", "site", "previous", "sdk"):
            shutil.rmtree(home / sub, ignore_errors=True)
        if (home / "run.sh").is_file():
            (home / "run.sh").unlink()
        holds = keep_data and (home / "data").is_dir() and any((home / "data").iterdir())
        if holds:
            kept[name] = {"repo": rec["repo"], "system": system_of(rec), "owner": rec.get("owner")}
        else:
            kept.pop(name, None)
            shutil.rmtree(home, ignore_errors=True)
            _forget_data(name, where)
        _write(KEPT, kept)
        if holds:
            return True, (f"Uninstalled {name}. Its data is kept and comes back if you install it again "
                          f"(app uninstall {name} deletes it).")
        if home.exists():
            return False, f"Uninstalled {name}, but some files in {home} could not be deleted."
        return True, f"Uninstalled {name} and deleted its data." if rec else f"Deleted the kept data of {name}."


def set_enabled(name, actor, on):
    with _lock:
        data = installed()
        rec = data.get(name)
        if not rec:
            return False, f"'{name}' is not installed"
        if not (rec["web"] or rec["background"]):
            return False, f"'{name}' only adds commands; there is nothing to start or stop"
        try:
            _stop(name)
            if on:
                _start(name, rec, actor)
        except AppError as e:
            return False, str(e)
        rec["enabled"] = on
        _write(REGISTRY, data)
        return True, f"{'Started' if on else 'Stopped'} {name}"


def forget_system(owner, vm):
    """The VM ``vm`` of ``owner`` was deleted, and its apps with it: drop them from the list."""
    system = f"vm:{vm}"
    with _lock:
        data, kept = installed(), kept_records()
        gone = [n for n, r in data.items() if system_of(r) == system and r.get("owner") == owner]
        if gone or [n for n, r in kept.items() if r.get("system") == system and r.get("owner") == owner]:
            import gitstore
            gitstore.forget(f"vm/{owner}/{vm}/apps")
        for name in gone:
            _stop(name)
            del data[name]
        lost = [n for n, r in kept.items() if r.get("system") == system and r.get("owner") == owner]
        for name in lost:
            del kept[name]
        if gone:
            _write(REGISTRY, data)
        if lost:
            _write(KEPT, kept)


# ------------------------------------------------------------------ what the file manager may open
class FileGuard:
    """Which parts of the app folders the console's file manager may open (metadata.json ``files``).

    ``state`` of a real path: ``"open"`` (not an app folder, or shared), ``"via"`` (a folder on the way to
    something shared: it can be listed, nothing more) or ``"closed"``."""

    def __init__(self):
        import sandbox
        self.bases = {os.path.realpath(ROOT): {}}
        for user_vms in config.VM_DIR.glob(f"*/*/{sandbox.APPS_DIRNAME}"):
            self.bases[os.path.realpath(user_vms)] = {}
        for name, rec in installed().items():
            try:
                base = os.path.realpath(app_dir(name, rec).parent)
            except (OSError, KeyError, sandbox.SandboxError):
                continue
            self.bases.setdefault(base, {})[name] = [tuple(p.split("/")) for p in rec.get("files") or []]

    def state(self, real):
        for base, shared in self.bases.items():
            if real == base:
                return "via"
            if not real.startswith(base + os.sep):
                continue
            name, *rest = real[len(base) + 1:].split(os.sep)
            rest = tuple(rest)
            allowed = shared.get(name) or []
            if any(rest[:len(a)] == a for a in allowed):
                return "open"
            return "via" if any(a[:len(rest)] == rest for a in allowed) else "closed"
        return "open"

    def whole(self, real):
        """May everything below ``real`` be copied, packed, moved or deleted?"""
        if self.state(real) != "open":
            return False
        inside = real.rstrip(os.sep) + os.sep
        return not any(base.startswith(inside) and _has_entries(base) for base in self.bases)


def _has_entries(folder):
    try:
        with os.scandir(folder) as it:
            return any(e.is_dir() for e in it)
    except OSError:
        return False


def clear():
    """Delete every app (factory reset)."""
    with _lock:
        shutil.rmtree(ROOT, ignore_errors=True)
        import gitstore
        gitstore.forget("apps")


def command_for(word):
    """The installed app that provides the console command ``word``, else ``None``."""
    for name, rec in installed().items():
        if any(c["name"] == word for c in rec.get("commands", [])):
            return name
    return None


# ------------------------------------------------------------------ dependencies (used by apprunner)
def ensure_deps(name, rec):
    """Install the app's requirements into its own ``site`` folder, once. Returns that folder or ``None``."""
    reqs = rec.get("requirements") or []
    if not reqs:
        return None
    site = app_dir(name) / "site"
    mark = hashlib.sha256(json.dumps([reqs, sys.version_info[:2]]).encode()).hexdigest()
    try:
        if (site / ".ok").read_text() == mark:
            return site
    except OSError:
        pass
    print(f"Installing {len(reqs)} package(s) for {name}…", file=sys.stderr, flush=True)
    tmp = Path(tempfile.mkdtemp(dir=app_dir(name), prefix=".site-"))
    try:
        pip = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--target",
               str(tmp), *reqs]
        if subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True).returncode != 0:
            uv = shutil.which("uv")
            if not uv:
                raise AppError("neither pip nor uv is available to install the app's packages")
            pip = [uv, "pip", "install", "--python", sys.executable, "--target", str(tmp), *reqs]
        if subprocess.run(pip, stdout=sys.stderr, timeout=900).returncode != 0:
            raise AppError("installing the app's packages failed (see the lines above)")
        (tmp / ".ok").write_text(mark)
        shutil.rmtree(site, ignore_errors=True)
        os.replace(tmp, site)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return site


# ------------------------------------------------------------------ store
def _session():
    """One connection per thread: reading many files over a fresh connection each is what is slow."""
    import requests
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
    return _local.session


def _github_token():
    """The backup repository's token, only if that repository is on GitHub: another host's token is never
    sent to GitHub. Read at call time, because the dashboard can change both settings."""
    try:
        host = urlsplit(config.BACKUP_URL or "").hostname
    except ValueError:
        return ""
    return (config.BACKUP_TOKEN or "").strip() if host == "github.com" else ""


def _request(url):
    """GET from GitHub, with the token if there is one (a much higher rate limit). A token that is
    expired, restricted or used up must not break the store, so any refusal is asked again without it."""
    headers = {"Accept": "application/vnd.github+json"}
    token = _github_token()
    if token:
        r = _session().get(url, timeout=(5, 15), headers={**headers, "Authorization": f"Bearer {token}"})
        if r.status_code == 200:
            return r
    return _session().get(url, timeout=(5, 15), headers=headers)


def _get_json(url):
    """Parsed JSON, or ``None`` if there is no such file or it is not JSON."""
    r = _request(url)
    if r.status_code in (403, 429):
        raise AppError("GitHub is limiting requests from this server; try again in a few minutes")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    try:
        return r.json()
    except ValueError:
        return None


def _search(page):
    found = _get_json(f"https://api.github.com/search/repositories?q=topic:{TOPIC}&sort=stars&per_page=100&page={page}")
    return (found or {}).get("items", [])


def _owned(owner):
    return _get_json(f"https://api.github.com/users/{owner}/repos?per_page=100&sort=pushed") or []


def _repositories():
    """Trusted owners' repositories plus every repository with the topic. Searching by name is no use:
    GitHub splits "ra-app-" into words, matching far more repositories than a search can return."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        owned = list(pool.map(_owned, trusted_owners()))
    found = _search(1)
    page = 1
    batch = found
    while len(batch) == 100 and page < SEARCH_PAGES:
        page += 1
        batch = _search(page)
        found = found + batch
    repos = {r["full_name"].lower(): r for group in [*owned, found] for r in group
             if not r.get("private")}      # a token can see private repositories; the store is public
    return {k: r for k, r in repos.items() if r["name"].lower().startswith(PREFIX)}


def _entry(repo):
    """The store entry of a repository, or ``None`` if it has no valid metadata.json."""
    data = _get_json(f"https://raw.githubusercontent.com/{repo['full_name']}/HEAD/metadata.json")
    try:
        meta = manifest.validate(data, repo["name"])
    except manifest.ManifestError:
        return None
    entry = {k: meta[k] for k in ("name", "title", "version", "description", "author", "icon") + EXTRA_KEYS}
    entry.update(owner=repo["owner"]["login"], repo=repo["full_name"],
                 logo=manifest.logo_src(meta["logo_url"], repo["full_name"]),
                 url=f"https://github.com/{repo['full_name']}")
    return entry


def _fetch_store(seen):
    """``(apps, seen)``. ``seen`` remembers what each repository said, so only changed ones are read."""
    now = time.time()

    def describe(item):
        key, repo = item
        old = seen.get(key)
        pushed = repo.get("pushed_at")
        if old and pushed and old["pushed"] == pushed and now - old["at"] < DESCRIBE_TTL:
            record = old
        else:
            try:
                record = {"pushed": pushed, "at": now, "app": _entry(repo)}
            except Exception:
                record = old               # GitHub hiccup: keep what was known, ask again next time
        if record and record["app"]:
            owner = record["app"]["owner"]
            record["app"].update(stars=int(repo.get("stargazers_count") or 0), trusted=is_trusted(owner))
        return key, record

    with ThreadPoolExecutor(max_workers=12) as pool:
        seen = {k: r for k, r in pool.map(describe, _repositories().items()) if r}
    listing = [r["app"] for r in seen.values() if r["app"]]
    return sorted(listing, key=lambda a: (not a["trusted"], -a["stars"], a["name"])), seen


def _cached():
    data = _read_json(STORE_CACHE)
    return data if isinstance(data, dict) and isinstance(data.get("apps"), list) else None


def _refresh():
    """Read the store from GitHub and save it. The caller holds ``_refresh_lock``."""
    try:
        listing, seen = _fetch_store((_cached() or {}).get("seen") or {})
        _write(STORE_CACHE, {"at": time.time(), "apps": listing, "seen": seen})
        _store_failed[:] = [0.0, ""]
    except Exception as e:
        _store_failed[:] = [time.time(), str(e) if isinstance(e, AppError) else "the app store could not be reached"]


def _refresh_in_background():
    if not _refresh_lock.acquire(blocking=False):
        return                                  # already being read

    def run():
        try:
            _refresh()
        finally:
            _refresh_lock.release()
    threading.Thread(target=run, name="rconsole-app-store", daemon=True).start()


def store(refresh=False, wait=True):
    """``(apps, note)``.

    A saved list is answered at once and renewed in the background when it is older than ten minutes.
    Only ``refresh``, or having no list at all, waits for GitHub, and not even then with ``wait=False``."""
    cache = _cached()
    failed = not refresh and time.time() - _store_failed[0] < RETRY_AFTER_ERROR
    stale = not cache or time.time() - cache["at"] >= STORE_TTL
    if (refresh or stale) and not failed:
        if wait and (refresh or not cache):
            with _refresh_lock:
                if refresh or not _cached():
                    _refresh()
            cache = _cached()
        else:
            _refresh_in_background()
    return (cache["apps"] if cache else []), _store_failed[1]


def overview(admin, refresh=False, have=""):
    """What the dashboard shows. ``have`` is the store stamp the browser already holds: the store is
    then left out (``None``), so polling costs almost nothing."""
    import services
    rows = []
    for name, rec in sorted(installed().items()):
        info = services.info(service_name(name)) if rec["web"] or rec["background"] else None
        rows.append({"name": name, "title": rec["title"], "version": rec["version"], "icon": rec["icon"],
                     "description": rec["description"], "repo": rec["repo"], "public": rec["public"],
                     "web": bool(rec["web"]), "commands": [c["name"] for c in rec["commands"]],
                     "enabled": rec["enabled"], "service": bool(info),
                     "system": system_of(rec), "path": shown_path(name, rec), "files": rec.get("files") or [],
                     "running": bool(info and info.get("state") == "running"),
                     "logo": rec.get("logo", ""), "author": rec.get("author", ""),
                     **{k: rec.get(k, "") for k in manifest.LINK_KEYS}})
    out = {"installed": rows, "store": [], "note": "", "stamp": "", "loading": False}
    if admin:
        if refresh:
            _store_failed[:] = [0.0, ""]
            _refresh_in_background()
        listing, note = store(wait=False)
        cache = _cached()
        stamp = str(cache["at"]) if cache else ""
        out.update(store=None if stamp and stamp == have else listing, note=note, stamp=stamp,
                   loading=_refresh_lock.locked())
    return out
