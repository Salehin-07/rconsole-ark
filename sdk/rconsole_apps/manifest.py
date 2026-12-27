"""``metadata.json``: the one file every ``ra-app-<name>`` repository must have at its top level."""
import json
import re
from pathlib import Path
from urllib.parse import quote, urlsplit

NAME_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,26}[a-z0-9])?\Z")
COMMAND_RE = re.compile(r"[a-z][a-z0-9_-]{0,30}\Z")
# Paths the console itself serves at /<name>/.
RESERVED = frozenset({"login", "logout", "api", "static", "ws", "healthz", "console", "admin", "agent",
                      "dashboard", "mcp", "oauth", "favicon", "robots", "sitemap", "assets", "index",
                      "expose", "serve", "app", "apps"})
REPO_PREFIX = "ra-app-"
#: optional keys that hold a web address
LINK_KEYS = ("creator_link", "docs_link", "homepage", "support_link")
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico")


class ManifestError(ValueError):
    """metadata.json is missing or wrong."""


def _text(data, key, limit, default=""):
    value = data.get(key, default)
    if not isinstance(value, str):
        raise ManifestError(f"'{key}' must be text")
    return " ".join(value.split())[:limit]


def _url(data, key, schemes=("https", "http")):
    value = data.get(key) or ""
    if not value:
        return ""
    ok = isinstance(value, str) and len(value) <= 500 and not re.search(r"[\s\"'<>\\]", value)
    if ok:
        try:
            parts = urlsplit(value)
            ok = parts.scheme in schemes and bool(parts.hostname)
        except ValueError:
            ok = False
    if not ok:
        raise ManifestError(f"'{key}' must be a full {' or '.join(schemes)} address")
    return value


def _logo(data):
    value = data.get("logo_url") or ""
    if not value or (isinstance(value, str) and "://" in value):
        return _url(data, "logo_url", ("https",))
    if (not isinstance(value, str) or len(value) > 200 or value.startswith(("/", "\\")) or ":" in value
            or ".." in re.split(r"[/\\]", value) or not value.lower().endswith(IMAGE_TYPES)):
        raise ManifestError("'logo_url' must be an https address or an image file inside the app")
    return value


def logo_src(logo, repo="", ref=""):
    """The address a browser can load the logo from (``""`` if there is none, or a local file)."""
    if not logo or logo.startswith("https://"):
        return logo or ""
    if not repo:
        return ""
    return f"https://raw.githubusercontent.com/{repo}/{ref or 'HEAD'}/{quote(logo)}"


def _files(data):
    """``files``: what the console's file manager may open, as paths inside ``/home/apps/<name>/``.

    Missing or false: nothing. True: the data folder. A list: exactly those folders or files."""
    value = data.get("files")
    if value is None or value is False:
        return []
    if value is True:
        return ["data"]
    if not isinstance(value, list) or len(value) > 50:
        raise ManifestError("'files' must be true, false or a list of up to 50 paths like \"data/uploads\"")
    out = []
    for item in value:
        parts = item.split("/") if isinstance(item, str) else []
        parts = [p for p in parts if p not in ("", ".")]
        if not parts or item.startswith("/") or "\\" in item or ".." in parts or len(item) > 200:
            raise ManifestError("every entry of 'files' must be a path inside the app, like \"data/uploads\"")
        path = "/".join(parts)
        if path not in out:
            out.append(path)
    return out


def validate(data, repo=None):
    """Check a parsed metadata.json and return a normalised copy.

    ``repo`` (e.g. ``ra-app-hello``) makes sure the name matches the repository."""
    if not isinstance(data, dict):
        raise ManifestError("metadata.json must be a JSON object")
    name = data.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name) or name.isdigit() or name in RESERVED:
        raise ManifestError("'name' must be 1-28 of a-z 0-9 '-', not only digits, not a reserved word")
    if repo is not None and repo.lower() != REPO_PREFIX + name:
        raise ManifestError(f"'name' is '{name}', so the repository must be called {REPO_PREFIX}{name}")
    entry = data.get("entry", "main.py")
    if (not isinstance(entry, str) or not entry.endswith(".py") or entry.startswith(("/", "\\", "-"))
            or ".." in re.split(r"[/\\]", entry) or ":" in entry):
        raise ManifestError("'entry' must be a .py file inside the app, like main.py")

    web = data.get("web", False)
    if isinstance(web, dict):
        web = {"rewrite": bool(web.get("rewrite", True))}
    elif isinstance(web, bool):
        web = {"rewrite": True} if web else None
    else:
        raise ManifestError("'web' must be true, false or an object")

    commands = []
    for c in data.get("commands") or []:
        if isinstance(c, str):
            c = {"name": c}
        if not isinstance(c, dict) or not isinstance(c.get("name"), str) or not COMMAND_RE.match(c["name"]):
            raise ManifestError("'commands' must be names like \"hello\" or {\"name\": ..., \"help\": ...}")
        commands.append({"name": c["name"], "help": _text(c, "help", 200)})

    reqs = data.get("requirements") or []
    if not isinstance(reqs, list) or not all(isinstance(r, str) and r.strip() and not r.lstrip().startswith("-")
                                             for r in reqs):
        raise ManifestError("'requirements' must be a list of package names (no pip options)")

    background = bool(data.get("background", False))
    if not (web or commands or background):
        raise ManifestError("the app does nothing: set 'web', 'commands' or 'background'")
    tags = data.get("tags") or []
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise ManifestError("'tags' must be a list of words")
    links = {key: _url(data, key) for key in LINK_KEYS}
    return {**links, "logo_url": _logo(data), "license": _text(data, "license", 40),
            "tags": [t.strip()[:24] for t in tags if t.strip()][:8],
            "rconsole": _text(data, "rconsole", 20),
            "name": name, "entry": entry, "web": web, "commands": commands, "background": background,
            "requirements": [r.strip() for r in reqs],
            "files": _files(data),
            "lazy_data": data.get("lazy_data") is True,
            "title": _text(data, "title", 60) or name,
            "version": _text(data, "version", 20) or "0.0.0",
            "description": _text(data, "description", 300),
            "author": _text(data, "author", 80),
            "icon": _text(data, "icon", 4)}


def load(folder, repo=None):
    """Read and validate ``<folder>/metadata.json`` and check the entry file exists."""
    folder = Path(folder)
    try:
        raw = (folder / "metadata.json").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        raise ManifestError("there is no readable metadata.json at the top level") from None
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise ManifestError(f"metadata.json is not valid JSON: {e}") from None
    meta = validate(data, repo)
    if not (folder / meta["entry"]).is_file():
        raise ManifestError(f"the entry file '{meta['entry']}' does not exist")
    return meta
