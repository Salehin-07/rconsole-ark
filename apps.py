"""ra-apps: user-made apps installed from GitHub repositories called ``ra-app-<name>``.

An app is a Python program with a ``metadata.json`` at its top level (see sdk/rconsole_apps, a copy of
github.com/Salehin-07/rconsole-apps). It never runs inside the console process: a web or background app
is an ordinary supervised *service* (``app-<name>``) published with ``expose`` at ``/<name>/``, and a
console command starts one short-lived process. apprunner.py launches both.

An app is NOT sandboxed: it runs on the host as the console's user. So only admins may install, apps
from owners outside RCONSOLE_APPS_TRUSTED need an explicit confirmation, and nothing updates by itself.

Layout: ``<data>/apps/apps.json`` and ``<data>/apps/<name>/{code,data,site}``. ``site`` holds pip
dependencies; it is not backed up and is rebuilt on first start."""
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

import config

HERE = Path(__file__).resolve().parent
SDK_DIR = HERE / "sdk"
if str(SDK_DIR) not in sys.path:
    sys.path.append(str(SDK_DIR))

from rconsole_apps import manifest  # noqa: E402

ROOT = config.DATA_DIR / "apps"
REGISTRY = ROOT / "apps.json"
STORE_CACHE = ROOT / "store.json"
PREFIX = manifest.REPO_PREFIX
MAX_ZIP = 64 * 1024 * 1024
MAX_UNPACKED = 256 * 1024 * 1024
MAX_FILES = 5000
STORE_TTL = 600
RETRY_AFTER_ERROR = 60
PORTS = range(18000, 19000)
OWNER_RE = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})"
SHELL_WORDS = frozenset({"sudo", "cd", "echo", "exit", "export", "set", "source", "alias", "unalias", "test",
                         "true", "false", "read", "exec", "eval", "if", "for", "while", "kill", "pwd", "type"})

_lock = threading.RLock()
_store_failed = [0.0, ""]


class AppError(Exception):
    pass


# ------------------------------------------------------------------ registry
def installed():
    """``{name: record}`` of every installed app."""
    try:
        data = json.loads(REGISTRY.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, data):
    config.ensure_private_dir(ROOT)
    fd, tmp = tempfile.mkstemp(dir=ROOT, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def app_dir(name):
    return ROOT / name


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
        return owners[0], name          # a new repository can be missing from GitHub search for a while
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
    argv = [sys.executable, str(HERE / "apprunner.py"), name, *extra]
    return subprocess.list2cmdline(argv) if os.name == "nt" else " ".join(shlex.quote(a) for a in argv)


def _start(name, rec, actor):
    """(Re)create the supervised service of a web or background app."""
    if not (rec["web"] or rec["background"]):
        return
    import services
    cmd = command_line(name)
    ok, msg = services.add(service_name(name), actor, cmd if os.name == "nt" else "exec " + cmd, "host",
                           expose=(rec["port"], name) if rec["web"] else None,
                           public=rec["public"], rewrite=(rec["web"] or {}).get("rewrite", True))
    if not ok:
        raise AppError(msg)


def _stop(name):
    import services
    if services.get(service_name(name)):
        services.remove(service_name(name), "", is_admin=True)


def install(source, actor, public=False, yes=False, update=False):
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
                if old:
                    _stop(name)
                home = app_dir(name)
                (home / "data").mkdir(parents=True, exist_ok=True)
                previous = home / "previous"
                shutil.rmtree(previous, ignore_errors=True)
                if (home / "code").exists():
                    os.replace(home / "code", previous)
                os.replace(stage, home / "code")
                rec = {k: meta[k] for k in ("title", "version", "description", "author", "icon", "entry",
                                            "web", "commands", "background", "requirements")}
                rec.update(repo=repo, commit=commit, trusted=trusted, public=bool(public or (old or {}).get("public")),
                           port=(old or {}).get("port") or (_free_port() if meta["web"] else None),
                           enabled=True, installed=int(time.time()))
                data = installed()
                data[name] = rec
                _write(REGISTRY, data)
                try:
                    _start(name, rec, actor)
                except AppError as e:
                    if old:
                        data[name] = old
                        shutil.rmtree(home / "code", ignore_errors=True)
                        os.replace(previous, home / "code")
                        _write(REGISTRY, data)
                        _start(name, old, actor)
                    else:
                        del data[name]
                        _write(REGISTRY, data)
                        shutil.rmtree(home, ignore_errors=True)
                    return False, str(e)
                shutil.rmtree(previous, ignore_errors=True)
        except AppError as e:
            return False, str(e)
        except OSError as e:
            return False, f"could not install: {e}"
        lines = [f"{'Updated' if old else 'Installed'} {rec['title']} {rec['version']} from {repo}"
                 + (f" @{commit[:7]}" if commit else "")]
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


def remove(name, purge=False):
    with _lock:
        data = installed()
        rec = data.pop(name, None)
        if not rec:
            return False, f"'{name}' is not installed"
        _stop(name)
        _write(REGISTRY, data)
        home = app_dir(name)
        for sub in ("code", "site", "previous") + (("data",) if purge else ()):
            shutil.rmtree(home / sub, ignore_errors=True)
        try:
            home.rmdir()
        except OSError:
            return True, f"Removed {name}. Its files are kept in {home / 'data'} (app remove --purge deletes them)."
        return True, f"Removed {name}."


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


def clear():
    """Delete every app (factory reset)."""
    with _lock:
        shutil.rmtree(ROOT, ignore_errors=True)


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
def _get_json(url):
    import requests
    r = requests.get(url, timeout=(5, 15), headers={"Accept": "application/vnd.github+json"})
    if r.status_code in (403, 429):
        raise AppError("GitHub is limiting requests from this server; try again in a few minutes")
    r.raise_for_status()
    return r.json()


def _fetch_store():
    repos = {}
    for owner in trusted_owners():             # listed directly: search is slow to index new repositories
        for repo in _get_json(f"https://api.github.com/users/{owner}/repos?per_page=100&sort=updated"):
            repos[repo["full_name"].lower()] = repo
    found = _get_json(f"https://api.github.com/search/repositories?q={PREFIX}+in:name&sort=stars&per_page=100")
    for repo in found.get("items", []):
        repos.setdefault(repo["full_name"].lower(), repo)
    wanted = [r for r in repos.values() if r["name"].lower().startswith(PREFIX)][:100]

    def describe(repo):
        try:
            data = _get_json(f"https://raw.githubusercontent.com/{repo['full_name']}/HEAD/metadata.json")
            meta = manifest.validate(data, repo["name"])
        except Exception:
            return None                          # no valid metadata.json: not an app
        owner = repo["owner"]["login"]
        return {"name": meta["name"], "owner": owner, "repo": repo["full_name"], "title": meta["title"],
                "version": meta["version"], "description": meta["description"], "icon": meta["icon"],
                "stars": int(repo.get("stargazers_count") or 0), "trusted": is_trusted(owner),
                "url": f"https://github.com/{repo['full_name']}"}

    with ThreadPoolExecutor(max_workers=6) as pool:
        listing = [a for a in pool.map(describe, wanted) if a]
    return sorted(listing, key=lambda a: (not a["trusted"], -a["stars"], a["name"]))


def store(refresh=False):
    """``(apps, note)``. Cached for ten minutes; an old list is shown when GitHub cannot be reached."""
    try:
        cache = json.loads(STORE_CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = None
    if cache and not refresh and time.time() - cache["at"] < STORE_TTL:
        return cache["apps"], ""
    old = cache["apps"] if cache else []
    if not refresh and time.time() - _store_failed[0] < RETRY_AFTER_ERROR:
        return old, _store_failed[1]
    try:
        listing = _fetch_store()
    except Exception as e:
        note = str(e) if isinstance(e, AppError) else "the app store could not be reached"
        _store_failed[:] = [time.time(), note]
        return old, note
    _write(STORE_CACHE, {"at": time.time(), "apps": listing})
    return listing, ""


def overview(admin, refresh=False):
    """What the dashboard shows."""
    import services
    rows = []
    for name, rec in sorted(installed().items()):
        info = services.info(service_name(name)) if rec["web"] or rec["background"] else None
        rows.append({"name": name, "title": rec["title"], "version": rec["version"], "icon": rec["icon"],
                     "description": rec["description"], "repo": rec["repo"], "public": rec["public"],
                     "web": bool(rec["web"]), "commands": [c["name"] for c in rec["commands"]],
                     "enabled": rec["enabled"], "service": bool(info),
                     "running": bool(info and info.get("state") == "running")})
    out = {"installed": rows, "store": [], "note": ""}
    if admin:
        out["store"], out["note"] = store(refresh)
    return out
