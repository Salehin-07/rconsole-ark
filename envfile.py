"""``rconsole setup-env``: one ``.env`` file that brings this instance back on a fresh deploy.

The file holds every ``RCONSOLE_*`` option in effect (environment and dashboard) plus the session secret and
password pepper. Data is not in it: it comes back from the backup repository the file points at.
"""
import os

import auth
import backup
import config
import gitstore

FILENAME = "rconsole.env"
# Belong to the machine you are leaving, so they are written commented out.
HOST_BOUND = ("RCONSOLE_DATA_DIR", "RCONSOLE_PUBLIC_URL", "RCONSOLE_HOST", "RCONSOLE_SERVER",
              "RCONSOLE_UPDATE_API")


def values():
    out = {k: v for k, v in os.environ.items() if k.startswith("RCONSOLE_") and v != ""}
    out["RCONSOLE_SECRET"] = config.persistent_secret("RCONSOLE_SECRET", "secret.key")
    out["RCONSOLE_PEPPER"] = auth.PEPPER
    for name, value in (("RCONSOLE_BACKUP_URL", config.BACKUP_URL), ("RCONSOLE_BACKUP_TOKEN", config.BACKUP_TOKEN),
                        ("RCONSOLE_BACKUP_PASSPHRASE", config.BACKUP_PASSPHRASE)):
        if value:
            out[name] = value
    if config.BACKUP_URL or gitstore.wanted():
        out["RCONSOLE_STORAGE"] = config.STORAGE
        out["RCONSOLE_STORAGE_SYSTEM"] = "1" if config.STORAGE_SYSTEM else "0"
    return out


def warnings():
    out = []
    if not backup.configured() or backup.problems():
        out.append("no working backup is set up: this file restores your settings, NOT your files. Set "
                   "RCONSOLE_BACKUP_URL, RCONSOLE_BACKUP_TOKEN and RCONSOLE_BACKUP_PASSPHRASE, then run it again")
    elif not gitstore.active():
        out.append("repo storage is not active: only the periodic snapshot (not VM system files) comes back")
    return out


def render():
    lines = ["# Rconsole deploy file (made by `rconsole setup-env`). KEEP IT PRIVATE: it holds every secret.",
             "# Render: Environment > Add from .env    Docker: docker run --env-file rconsole.env ...",
             "# Local: uv run --env-file rconsole.env serve.py"]
    lines += [f"# WARNING: {w}" for w in warnings()]
    lines.append("")
    for key, value in sorted(values().items()):
        if "\n" in value or "\r" in value:
            lines.append(f"# {key} has several lines: set it by hand")
        elif key in HOST_BOUND:
            lines.append(f"# {key}={value}")
        else:
            lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def write():
    """Save the file in the workspace (readable by the owner only; never uploaded or backed up)."""
    config.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    path = config.WORKSPACE_DIR / FILENAME
    tmp = path.with_name(FILENAME + ".part")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(render())
    os.replace(tmp, path)
    return path


def save_data_now():
    """Upload files and take a snapshot, so what the file points at is current. Returns report lines."""
    out = []
    if gitstore.active():
        ok, msg = gitstore.sync_once("command", force=True)
        out.append(("files: " if ok else "files NOT saved: ") + msg)
    if backup.configured() and not backup.problems():
        ok, msg = backup.backup_now(reason="setup-env")
        out.append(("snapshot: " if ok else "snapshot FAILED: ") + msg)
    return out
