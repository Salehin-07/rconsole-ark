"""Central, environment-driven configuration for rconsole.

Every tunable lives here so deployments (Render, Docker, a VPS) are configured
purely through environment variables and nothing is hard-coded elsewhere.

Environment variables
---------------------
``RCONSOLE_DATA_DIR``          Where users, state, secrets and VMs live
                               (default ``./data``, or the attached volume on
                               Railway). Point it at a persistent disk (e.g.
                               ``/data``) to keep them across deploys.
``RCONSOLE_SECRET``            Flask session signing key. If unset, a random
                               key is generated once and persisted in the data
                               dir so sessions survive restarts.
``RCONSOLE_PEPPER``            Password-hash pepper (same persistence rule).
``RCONSOLE_ADMIN_PASSWORD``    Initial password for the ``ark`` admin account.
                               If unset the legacy ``ark``/``ark`` default is
                               used, but the console forces a password change.
``RCONSOLE_MIN_PASSWORD``      Minimum password length (default 8).
``RCONSOLE_VM``                ``1``/``0`` — enable the built-in VM (default 1).
``RCONSOLE_DEFAULT_MODE``      ``host`` or ``vm`` for admins (default ``host``;
                               non-admins always default to ``vm``).
``RCONSOLE_ALLOW_USER_HOST``   ``1`` lets *non-admin* users run commands on the
                               real host. Off by default — it is full RCE.
``RCONSOLE_TRUST_PROXY``       Honour ``X-Forwarded-*`` headers (default on when a
                               managed platform is detected, see
                               :func:`detect_platform`).
``RCONSOLE_PUBLIC_URL``        The site's public URL (auto-detected on most platforms);
                               used by the keep-alive self-ping.
``RCONSOLE_KEEPALIVE``         Ping our own public URL so free instances never sleep
                               (default on for Render). ``..._INTERVAL`` seconds (600),
                               ``..._EXTRA`` comma list of other URLs to ping too.
``RCONSOLE_BACKUP_URL``        Private git repo to back the data up to (GitHub, GitLab,
                               ...), with ``RCONSOLE_BACKUP_TOKEN`` and a required
                               ``RCONSOLE_BACKUP_PASSPHRASE`` (backups are encrypted).
                               ``RCONSOLE_BACKUP_DIR`` backs up to a folder instead.
``RCONSOLE_APPS_TRUSTED``     GitHub owners whose ra-apps need no extra confirmation (default ``Salehin-07``).
``RCONSOLE_MAX_USERS``         Account cap (default 10): this is for one person or a
                               small team.
``RCONSOLE_MAX_UPLOAD_MB``     Largest single file the file browser will accept (default 1024; big files are sent in parts).
``RCONSOLE_MAX_EXTRACT_MB``    Most an archive may expand to when extracted in the file
                               browser (default 2048): a guard against zip bombs.
``RCONSOLE_STORAGE``           ``host`` or ``github``: keep user files in the backup repo. Default: ``github``
                               when the repo (URL, token, passphrase) is already set up, else ``host``.
``RCONSOLE_STORAGE_*``         ``SYSTEM``, ``ENCRYPT``, ``BRANCH``, ``CHUNK_MB``, ``CACHE_MB``, ``STUB_MB``,
                               ``INTERVAL`` - see gitstore.py and the docs.
``RCONSOLE_SUPERVISOR``        Run the service supervisor (default on).
``RCONSOLE_DEFAULT_SYSTEM``    System ``vm install`` uses by default (default ``debian``).
``RCONSOLE_ALLOWED_ORIGINS``   Extra hostnames the console is served from (comma
                               separated). Normally auto-detected; see README.
``RCONSOLE_COOKIE_SECURE``     Mark the session cookie ``Secure`` (default on
                               when a managed platform is detected).
``RCONSOLE_VM_ROOTFS_URL``     Override the root filesystem tarball URL.
``RCONSOLE_VM_ROOTFS_SHA256``  Expected sha256 for the override tarball.
``RCONSOLE_VM_PROOT``          Path to a proot binary (default: auto-detect).
``RCONSOLE_GUI``               experimental Alpine desktop (default on); ``_IDLE_MIN``, ``_MAX``
``RCONSOLE_UPDATE_REPO``       GitHub ``owner/repo`` that ``rconsole update`` reads releases from
                               (default ``Salehin-07/rconsole-ark``; point it at your fork).
``RCONSOLE_UPDATE_TOKEN``      Optional GitHub token for ``rconsole update`` (private forks only: a
                               public repo needs no token, see updater.py). Never passed to user commands.
"""
import os
import secrets
from pathlib import Path

import settingsfile

HERE = Path(__file__).resolve().parent
# Options changed in the dashboard are saved in <data dir>/settings.json and win over the real environment
# variables: put them in os.environ before anything below (or any other module) reads it.
SAVED_SETTINGS = settingsfile.inject()


def env_bool(name, default=False):
    """Read a boolean environment variable (1/true/yes/on)."""
    val = os.environ.get(name)
    if val is None or val == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def detect_platform(environ=None):
    """Recognise a managed host from its environment variables.

    Returns ``(name, public_hostnames, volume_path)``; ``name`` is ``None`` on a
    plain server. See also :func:`detect_public_url`. Used to turn on proxy trust / secure cookies by default,
    accept the platform's public hostname, and find an attached volume.
    """
    e = os.environ if environ is None else environ
    name, hosts, volume = None, [], None
    if e.get("RENDER"):
        name = "render"
        hosts.append(e.get("RENDER_EXTERNAL_HOSTNAME"))
    if e.get("RAILWAY_PROJECT_ID") or e.get("RAILWAY_ENVIRONMENT"):
        name = "railway"
        hosts.append(e.get("RAILWAY_PUBLIC_DOMAIN"))
        volume = e.get("RAILWAY_VOLUME_MOUNT_PATH")
    if e.get("FLY_APP_NAME"):
        name = "fly"
        hosts.append(e["FLY_APP_NAME"] + ".fly.dev")
    if e.get("KOYEB_APP_NAME"):
        name = "koyeb"
        hosts.append(e.get("KOYEB_PUBLIC_DOMAIN"))
    if e.get("DYNO"):
        name = "heroku"
        hosts.append(e.get("HEROKU_APP_DEFAULT_DOMAIN_NAME"))
    if e.get("K_SERVICE"):
        name = "cloudrun"
    if e.get("WEBSITE_SITE_NAME") or e.get("CONTAINER_APP_NAME"):
        name = "azure"
    return name, tuple(h.lower() for h in hosts if h), volume


def detect_public_url(environ=None):
    """The site's public URL as the platform reports it (or ``""``)."""
    e = os.environ if environ is None else environ
    explicit = (e.get("RCONSOLE_PUBLIC_URL") or "").strip().rstrip("/")
    if explicit:
        return explicit
    if e.get("RENDER_EXTERNAL_URL"):
        return e["RENDER_EXTERNAL_URL"].rstrip("/")
    for var, fmt in (("RAILWAY_PUBLIC_DOMAIN", "https://{}"), ("KOYEB_PUBLIC_DOMAIN", "https://{}"),
                     ("HEROKU_APP_DEFAULT_DOMAIN_NAME", "https://{}")):
        if e.get(var):
            return fmt.format(e[var])
    if e.get("FLY_APP_NAME"):
        return f"https://{e['FLY_APP_NAME']}.fly.dev"
    return ""


PLATFORM, PLATFORM_HOSTS, _PLATFORM_VOLUME = detect_platform()
PUBLIC_URL = detect_public_url()
ON_RENDER = PLATFORM == "render"          # kept for backwards compatibility

DATA_DIR = Path(os.environ.get("RCONSOLE_DATA_DIR") or _PLATFORM_VOLUME
                or (HERE / "data")).resolve()
STATE_DIR = DATA_DIR / "state"
VM_DIR = DATA_DIR / "vm"
LOG_DIR = DATA_DIR / "logs"
# Where host-mode commands start (and what backups include): anything you keep
# here — bots, sites, scripts — is part of the data that survives a restore.
WORKSPACE_DIR = DATA_DIR / "workspace"
# Where the host shell starts. In the Docker image /home/rconsole is the persistent workspace (the entrypoint
# links it to $DATA/workspace); anywhere it does not exist or is not writable, the workspace dir is used.
HOST_HOME = os.environ.get("RCONSOLE_HOST_HOME") or "/home/rconsole"

MIN_PASSWORD_LEN = max(4, env_int("RCONSOLE_MIN_PASSWORD", 8))
# rconsole is built for one person or a small team on a small (often free)
# instance, not for the public: cap the number of accounts.
MAX_USERS = max(1, env_int("RCONSOLE_MAX_USERS", 10))
# Seconds between the admin dashboard's resource samples (CPU, memory, disk, network); one hour of
# history is kept. Larger values cost less on a tiny free instance.
METRICS_INTERVAL = max(2, min(300, env_int("RCONSOLE_METRICS_INTERVAL", 5)))
# Largest single file the file browser's upload button accepts (one request per file).
MAX_UPLOAD_MB = max(1, env_int("RCONSOLE_MAX_UPLOAD_MB", 1024))
# Most an archive may expand to when extracted from the file browser (zip-bomb guard).
MAX_EXTRACT_MB = max(16, env_int("RCONSOLE_MAX_EXTRACT_MB", 2048))

# --- MCP server (see mcp.py): lets an AI agent work in this Rconsole through scoped tokens -----------
# Off by default: while off, /mcp answers 404 like any unknown page.
MCP = env_bool("RCONSOLE_MCP", False)
# How long (seconds) a tool call that needs the owner's approval waits for the decision before it
# tells the agent to retry later. 0 = never wait, answer "pending" at once.
MCP_APPROVAL_WAIT = max(0, min(env_int("RCONSOLE_MCP_APPROVAL_WAIT", 20), 120))
# Sign-in with OAuth for MCP clients that cannot send a header token (the Claude app, claude.ai, ChatGPT ...).
# Only matters while MCP is on. Off: no OAuth addresses exist and /mcp accepts header tokens only.
MCP_OAUTH = env_bool("RCONSOLE_MCP_OAUTH", True)

# --- staying awake on free tiers (see keepalive.py) ---------------------------------
# Free instances (Render, ...) sleep after ~15 minutes without inbound requests.
# Pinging our own *public* URL counts as inbound traffic, so we do it ourselves.
KEEPALIVE = env_bool("RCONSOLE_KEEPALIVE", PLATFORM == "render")
KEEPALIVE_INTERVAL = max(60, env_int("RCONSOLE_KEEPALIVE_INTERVAL", 600))
KEEPALIVE_EXTRA = tuple(u.strip() for u in
                        (os.environ.get("RCONSOLE_KEEPALIVE_EXTRA") or "").split(",") if u.strip())

# --- backups: make free, disk-less hosting survive redeploys (see backup.py) ----------
BACKUP_URL = (os.environ.get("RCONSOLE_BACKUP_URL") or "").strip()        # a private git repo
BACKUP_DIR = (os.environ.get("RCONSOLE_BACKUP_DIR") or "").strip()        # or any folder/mount
BACKUP_TOKEN = os.environ.get("RCONSOLE_BACKUP_TOKEN") or ""
BACKUP_USER = os.environ.get("RCONSOLE_BACKUP_USER") or "x-access-token"
BACKUP_PASSPHRASE = os.environ.get("RCONSOLE_BACKUP_PASSPHRASE") or ""
BACKUP_ENCRYPT = env_bool("RCONSOLE_BACKUP_ENCRYPT", True)
BACKUP_BRANCH = os.environ.get("RCONSOLE_BACKUP_BRANCH") or "rconsole-backup"
BACKUP_INTERVAL = max(60, env_int("RCONSOLE_BACKUP_INTERVAL", 900))
BACKUP_MAX_MB = max(1, env_int("RCONSOLE_BACKUP_MAX_MB", 40))
RESTORE_SETUP = env_bool("RCONSOLE_RESTORE_SETUP", True)   # re-run `vm setup` profiles after a restore
RESTORE_DEPS = env_bool("RCONSOLE_RESTORE_DEPS", True)     # reinstall each VM's packages / pip / npm after a restore
VM_PIDNS = (os.environ.get("RCONSOLE_VM_PIDNS") or "auto").strip().lower()   # auto | on | off: one PID namespace per VM

# --- files in the backup repo instead of on the disk (see gitstore.py) ---------------
# "github" keeps the user's files (the workspace and each VM's /home) in the backup repository, split into
# pieces under GitHub's 100 MB limit, and the host disk only caches them. It needs the backup repo (a GitHub
# URL and token) and, when encrypting, the passphrase; without them everything stays on the host as before.
STORAGE_ENCRYPT = env_bool("RCONSOLE_STORAGE_ENCRYPT", True)
STORAGE_SYSTEM = env_bool("RCONSOLE_STORAGE_SYSTEM", True)   # also keep VMs' /root and changed system files


# --- other storage services (see objstore.py): usable for files and for backups ------
REMOTE_PROVIDERS = ("s3", "webdav", "cloud", "folder")
STORAGE_CHOICES = ("host", "github", *REMOTE_PROVIDERS)
S3_ENDPOINT = (os.environ.get("RCONSOLE_S3_ENDPOINT") or "").strip()
S3_BUCKET = (os.environ.get("RCONSOLE_S3_BUCKET") or "").strip()
S3_REGION = (os.environ.get("RCONSOLE_S3_REGION") or "").strip()
S3_ACCESS_KEY = (os.environ.get("RCONSOLE_S3_ACCESS_KEY") or "").strip()
S3_SECRET_KEY = (os.environ.get("RCONSOLE_S3_SECRET_KEY") or "").strip()
WEBDAV_URL = (os.environ.get("RCONSOLE_WEBDAV_URL") or "").strip()
WEBDAV_USER = os.environ.get("RCONSOLE_WEBDAV_USER") or ""
WEBDAV_PASSWORD = os.environ.get("RCONSOLE_WEBDAV_PASSWORD") or ""
CLOUD_ACCOUNT = (os.environ.get("RCONSOLE_CLOUD_ACCOUNT") or "").strip()
GOOGLE_CLIENT_ID = (os.environ.get("RCONSOLE_GOOGLE_CLIENT_ID") or "").strip()
GOOGLE_CLIENT_SECRET = (os.environ.get("RCONSOLE_GOOGLE_CLIENT_SECRET") or "").strip()
ONEDRIVE_CLIENT_ID = (os.environ.get("RCONSOLE_ONEDRIVE_CLIENT_ID") or "").strip()
DROPBOX_APP_KEY = (os.environ.get("RCONSOLE_DROPBOX_APP_KEY") or "").strip()
STORE_DIR = (os.environ.get("RCONSOLE_STORE_DIR") or "").strip()
STORE_PREFIX = (os.environ.get("RCONSOLE_STORE_PREFIX") or "rconsole").strip().strip("/")
BACKUP_TO = (os.environ.get("RCONSOLE_BACKUP_TO") or "auto").strip().lower()
if BACKUP_TO not in ("auto", *REMOTE_PROVIDERS):
    BACKUP_TO = "auto"


def default_storage():
    """``github`` when the repo is already set up (URL, token and, if encrypting, the passphrase), else ``host``.

    Used when RCONSOLE_STORAGE says nothing, so a configured repo is used for files without another switch.
    Inside a cluster the default is ``host``: the nodes keep each other's files in step (see clusterfs.py)."""
    if CLUSTER_KEY or _cluster_file_key():
        return "host"
    ready = bool(BACKUP_URL and BACKUP_TOKEN and (BACKUP_PASSPHRASE or not STORAGE_ENCRYPT))
    return "github" if ready else "host"


# --- cluster (see cluster.py): several Rconsole instances acting as one ------------------
def _cluster_file_key():
    """The key ``cluster init`` / ``cluster join`` saved (the environment variable wins over it)."""
    try:
        import json
        return str(json.loads((DATA_DIR / "cluster.json").read_text(encoding="utf-8")).get("key") or "")
    except (OSError, ValueError, AttributeError):
        return ""


CLUSTER_KEY = (os.environ.get("RCONSOLE_CLUSTER_KEY") or "").strip()
CLUSTER_JOIN = tuple(u.strip().rstrip("/") for u in (os.environ.get("RCONSOLE_CLUSTER_JOIN") or "").split(",")
                     if u.strip())
CLUSTER_NAME = (os.environ.get("RCONSOLE_CLUSTER_NAME") or "").strip()
CLUSTER_MODE = (os.environ.get("RCONSOLE_CLUSTER_MODE") or "replicated").strip().lower()
if CLUSTER_MODE not in ("replicated", "unified"):
    CLUSTER_MODE = "replicated"
CLUSTER_ROLE = (os.environ.get("RCONSOLE_CLUSTER_ROLE") or "auto").strip().lower()
if CLUSTER_ROLE not in ("auto", "head", "member"):
    CLUSTER_ROLE = "auto"
CLUSTER_URL = (os.environ.get("RCONSOLE_CLUSTER_URL") or "").strip().rstrip("/")
CLUSTER_TAGS = (os.environ.get("RCONSOLE_CLUSTER_TAGS") or "").strip()
try:
    CLUSTER_PRIORITY = int(os.environ["RCONSOLE_CLUSTER_PRIORITY"])
except (KeyError, ValueError):
    CLUSTER_PRIORITY = None
CLUSTER_FAILOVER = (os.environ.get("RCONSOLE_CLUSTER_FAILOVER") or "auto").strip().lower()
if CLUSTER_FAILOVER not in ("auto", "manual"):
    CLUSTER_FAILOVER = "auto"
CLUSTER_FILES = env_bool("RCONSOLE_CLUSTER_FILES", True)
CLUSTER_FILES_MAX_MB = max(1, env_int("RCONSOLE_CLUSTER_FILES_MAX_MB", 128))


def node_branch(branch):
    """Backup and storage branches get the node's name inside a cluster, so two nodes sharing one repo
    never overwrite each other's snapshots."""
    try:
        import cluster
        return cluster.node_branch(branch)
    except Exception:
        return branch


STORAGE = (os.environ.get("RCONSOLE_STORAGE") or "").strip().lower()
if STORAGE not in STORAGE_CHOICES:
    STORAGE = default_storage()
STORAGE_BRANCH = (os.environ.get("RCONSOLE_STORAGE_BRANCH") or "rconsole-storage").strip()
STORAGE_CHUNK_MB = max(1, min(95, env_int("RCONSOLE_STORAGE_CHUNK_MB", 48)))
STORAGE_CACHE_MB = max(16, env_int("RCONSOLE_STORAGE_CACHE_MB", 1024))
STORAGE_STUB_MB = max(1, env_int("RCONSOLE_STORAGE_STUB_MB", 4))
STORAGE_INTERVAL = max(5, env_int("RCONSOLE_STORAGE_INTERVAL", 20))
# Where the repo storage keeps its local index and downloaded-piece scratch space (never part of a backup).
STORAGE_DIR = DATA_DIR / "storage"

# --- the service supervisor (see services.py) ---------------------------------------
SUPERVISOR = env_bool("RCONSOLE_SUPERVISOR", True)

VM_ENABLED = env_bool("RCONSOLE_VM", True)
DEFAULT_ADMIN_MODE = (os.environ.get("RCONSOLE_DEFAULT_MODE") or "host").strip().lower()
if DEFAULT_ADMIN_MODE not in ("host", "vm"):
    DEFAULT_ADMIN_MODE = "host"
ALLOW_USER_HOST = env_bool("RCONSOLE_ALLOW_USER_HOST", False)

TRUST_PROXY = env_bool("RCONSOLE_TRUST_PROXY", PLATFORM is not None)
# Extra hostnames/origins the console may be reached at (comma separated), e.g.
# "console.example.com,https://other.example.com". Only needed if a proxy
# rewrites the Host header AND sends no X-Forwarded-Host.
ALLOWED_ORIGINS = tuple(
    h.strip().lower().split("://", 1)[-1].rstrip("/")
    for h in (os.environ.get("RCONSOLE_ALLOWED_ORIGINS") or "").split(",") if h.strip()
)
COOKIE_SECURE = env_bool("RCONSOLE_COOKIE_SECURE", PLATFORM is not None)

# Login throttling: after MAX_ATTEMPTS failures a key is locked out, with the
# lockout doubling on each repeat up to LOCKOUT_MAX seconds.
LOGIN_MAX_ATTEMPTS = env_int("RCONSOLE_LOGIN_ATTEMPTS", 5)
LOGIN_LOCKOUT_BASE = env_int("RCONSOLE_LOGIN_LOCKOUT", 30)
LOGIN_LOCKOUT_MAX = 15 * 60

# --- self-update (see updater.py): `rconsole update` ---------------------------------
# experimental desktop for Alpine VMs (gui.py)
GUI = env_bool("RCONSOLE_GUI", True)
GUI_IDLE_MIN = max(0, min(env_int("RCONSOLE_GUI_IDLE_MIN", 15), 1440))
GUI_MAX = max(1, min(env_int("RCONSOLE_GUI_MAX", 2), 16))

UPDATE_REPO = (os.environ.get("RCONSOLE_UPDATE_REPO") or "Salehin-07/rconsole-ark").strip()
UPDATE_TOKEN = (os.environ.get("RCONSOLE_UPDATE_TOKEN") or "").strip()
# The GitHub API base. Only ever changed by the test-suite / a GitHub Enterprise mirror.
UPDATE_API = (os.environ.get("RCONSOLE_UPDATE_API") or "https://api.github.com").rstrip("/")
# Everything the updater keeps (downloaded releases, the rollback copy, its state) lives here. It is
# never part of a backup and never touched by anything else.
UPDATE_DIR = DATA_DIR / "update"

# Environment variables that must never leak into user commands or hosted apps.
SECRET_ENV_VARS = (
    "RCONSOLE_SECRET", "RCONSOLE_PEPPER", "RCONSOLE_ADMIN_PASSWORD", "RCONSOLE_UPDATE_TOKEN",
    "RCONSOLE_BACKUP_TOKEN", "RCONSOLE_BACKUP_PASSPHRASE", "RCONSOLE_CLUSTER_KEY",
    "RCONSOLE_S3_ACCESS_KEY", "RCONSOLE_S3_SECRET_KEY", "RCONSOLE_WEBDAV_PASSWORD", "RCONSOLE_CLOUD_ACCOUNT", "RCONSOLE_GOOGLE_CLIENT_SECRET",
)


def ensure_private_dir(path):
    """Create ``path`` (and parents) with owner-only permissions."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def persistent_secret(env_name, filename, nbytes=32):
    """Return a secret from ``env_name`` or a random one persisted on disk.

    Persisting the generated value keeps sessions and password hashes valid
    across restarts and across multiple worker processes.
    """
    val = os.environ.get(env_name)
    if val:
        return val
    ensure_private_dir(DATA_DIR)
    path = DATA_DIR / filename
    try:
        existing = path.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    except OSError:
        pass
    new = secrets.token_hex(nbytes)
    try:
        # O_EXCL: if two workers race, exactly one wins and the other re-reads.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(new)
        return new
    except FileExistsError:
        try:
            return path.read_text(encoding="utf-8").strip() or new
        except OSError:
            return new
    except OSError:
        # Read-only data dir: fall back to a per-process secret.
        return new
