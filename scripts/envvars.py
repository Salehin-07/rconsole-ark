"""The one authoritative list of every environment variable Rconsole reads.

The configuration tables in README.md, FEATURES.md and the documentation website are *generated* from
``VARS`` by ``scripts/build_docs.py``. ``tests/test_docs.py`` fails when

* the code reads a variable that is not listed here (or this list names one the code never reads),
* a generated table in the docs is out of date,
* any document mentions a variable that does not exist.

So to add, rename or remove a setting: change the code, change this file, run
``python scripts/build_docs.py --write`` and commit the result.
"""

# area, name, default, description, scope
#   scope: all     - read by the server everywhere
#          docker  - read by the Docker image only (Dockerfile / docker-entrypoint.sh)
#          compose - read by deploy/docker-compose*.yml and the Caddyfile only (not by the server)
#          serve   - read by serve.py only
#          vm      - read inside Rconsole VMs by the bundled docker / drun wrappers
AREAS = [
    ("server", "Server"),
    ("login", "Accounts and login"),
    ("systems", "Linux systems (VMs)"),
    ("services", "Services and hosted apps"),
    ("files", "Files"),
    ("keepalive", "Staying awake"),
    ("cluster", "Cluster (several instances as one)"),
    ("backup", "Backups and restore"),
    ("mcp", "MCP server (AI agents)"),
    ("gui", "Desktop (experimental)"),
    ("storage", "Files in your GitHub repo"),
    ("remote", "Other storage services"),
    ("update", "Updating"),
    ("deploy", "Docker Compose files"),
    ("docker", "Docker compatibility layer (inside VMs)"),
]

VARS = [
    # ---- other storage services
    ("remote", "RCONSOLE_BACKUP_TO", 'auto',
     'Where backups go: `auto` (the git repo, or `RCONSOLE_BACKUP_DIR`), `s3`, `webdav`, `cloud` or `folder`.', "all"),
    ("remote", "RCONSOLE_S3_ENDPOINT", '-',
     'S3-compatible endpoint (R2, B2, MinIO, Wasabi, Spaces, GCS ...). Empty for AWS.', "all"),
    ("remote", "RCONSOLE_S3_BUCKET", '-',
     'Bucket name. Keep it private.', "all"),
    ("remote", "RCONSOLE_S3_REGION", '`us-east-1`',
     'Bucket region (`auto` for Cloudflare R2).', "all"),
    ("remote", "RCONSOLE_S3_ACCESS_KEY", '-',
     'S3 access key.', "all"),
    ("remote", "RCONSOLE_S3_SECRET_KEY", '-',
     'S3 secret key.', "all"),
    ("remote", "RCONSOLE_WEBDAV_URL", '-',
     'WebDAV folder address (Nextcloud, ownCloud ...).', "all"),
    ("remote", "RCONSOLE_WEBDAV_USER", '-',
     'WebDAV user name.', "all"),
    ("remote", "RCONSOLE_WEBDAV_PASSWORD", '-',
     'WebDAV password or app password.', "all"),
    ("remote", "RCONSOLE_CLOUD_ACCOUNT", '-',
     'The connected Google Drive, Dropbox or OneDrive account (set by Connect).', "all"),
    ("remote", "RCONSOLE_GOOGLE_CLIENT_ID", '-',
     'Google app ID (TVs and Limited Input devices), if not built in.', "all"),
    ("remote", "RCONSOLE_GOOGLE_CLIENT_SECRET", '-',
     'Secret of that Google app.', "all"),
    ("remote", "RCONSOLE_ONEDRIVE_CLIENT_ID", '-',
     'Microsoft app ID with public client flows on, if not built in.', "all"),
    ("remote", "RCONSOLE_DROPBOX_APP_KEY", '-',
     'Dropbox app key, if not built in.', "all"),
    ("remote", "RCONSOLE_STORE_DIR", '-',
     'Folder used when files or backups go to `folder`.', "all"),
    ("remote", "RCONSOLE_STORE_PREFIX", '`rconsole`',
     'Folder inside the service that holds everything Rconsole writes.', "all"),
    # ---- server --------------------------------------------------------------------------------
    ("server", "PORT", "`5000`",
     "Port to listen on. Most platforms set it for you.", "all"),
    ("server", "RCONSOLE_DATA_DIR", "`./data` (`/data` in the Docker image; the attached volume on Railway)",
     "Where users, state, secrets, VMs, logs, the workspace and update files live. "
     "**Point it at a persistent disk**, or configure backups.", "all"),
    ("server", "RCONSOLE_THREADS", "`64`",
     "gunicorn threads. Each open terminal holds one for as long as the tab is connected, "
     "so this is roughly the number of terminals.", "all"),
    ("server", "RCONSOLE_LOG_LEVEL", "`info`", "gunicorn log level.", "all"),
    ("server", "RCONSOLE_SERVER", "auto",
     "`serve.py` only: force `gunicorn` or `builtin`. Default: gunicorn where it works, "
     "otherwise the built-in threaded server (Windows).", "serve"),
    ("server", "RCONSOLE_HOST", "`0.0.0.0`",
     "`serve.py` built-in server only: bind address. gunicorn always binds `0.0.0.0`.", "serve"),
    ("server", "RCONSOLE_TRUST_PROXY", "on when a managed platform is detected, else off",
     "Trust `X-Forwarded-*` headers (one proxy hop). Detected platforms: Render, Railway, Fly.io, Koyeb, "
     "Heroku, Google Cloud Run, Azure.", "all"),
    ("server", "RCONSOLE_COOKIE_SECURE", "on when a managed platform is detected, else off",
     "Mark the session cookie `Secure` (HTTPS only). Turn it on yourself behind your own HTTPS proxy.", "all"),
    ("server", "RCONSOLE_ALLOWED_ORIGINS", "-",
     "Extra hostnames the console is served from, comma separated. Normally auto-detected from `Host`, "
     "`X-Forwarded-Host` and the platform hostname; set it only if you see `cross-origin request blocked`.", "all"),
    ("server", "RCONSOLE_PUBLIC_URL", "auto-detected on Render, Railway, Fly.io, Koyeb, Heroku",
     "The site's public URL. The keep-alive pings it.", "all"),
    ("server", "RCONSOLE_RUN_AS_ROOT", "`0`",
     "Docker image only: keep root inside the container so an admin's host shell is real root "
     "(single-owner setups). Default: drop to an unprivileged user.", "docker"),
    # ---- login ---------------------------------------------------------------------------------
    ("login", "RCONSOLE_SECRET", "random, persisted in the data dir",
     "Session signing key. Never passed to user commands or hosted apps.", "all"),
    ("login", "RCONSOLE_PEPPER", "random, persisted in the data dir",
     "Password-hash pepper. Never passed to user commands or hosted apps.", "all"),
    ("login", "RCONSOLE_ADMIN_PASSWORD", "`ark` (a password change is forced)",
     "Initial password of the `ark` admin. Set it before the first start. Never passed to user commands.", "all"),
    ("login", "RCONSOLE_MIN_PASSWORD", "`8`", "Minimum password length (never below 4).", "all"),
    ("login", "RCONSOLE_MAX_USERS", "`10`",
     "Account cap. Rconsole is for one person or a small team.", "all"),
    ("login", "RCONSOLE_METRICS_INTERVAL", "`5`",
     "Seconds between the admin dashboard's CPU, memory, disk and network samples (2-300). One hour of history is kept.", "all"),
    ("login", "RCONSOLE_LOGIN_ATTEMPTS", "`5`", "Failed logins before a lockout starts.", "all"),
    ("login", "RCONSOLE_LOGIN_LOCKOUT", "`30`",
     "Base lockout in seconds; it doubles on each repeat, up to 15 minutes.", "all"),
    # ---- systems -------------------------------------------------------------------------------
    ("systems", "RCONSOLE_VM", "`1`",
     "Enable the Linux systems feature (`vm`). Linux hosts only. (Inside a Linux system Rconsole sets "
     "`RCONSOLE_VM` to that system's *name*, e.g. `debian`: that is output for your scripts, not a setting.)", "all"),
    ("systems", "RCONSOLE_DEFAULT_MODE", "`host`",
     "Where an admin's plain commands run: `host` or `vm`. Non-admins always use `vm`.", "all"),
    ("systems", "RCONSOLE_DEFAULT_SYSTEM", "`debian`",
     "System that `vm install` uses when you name none (`alpine` suits 512 MB instances).", "all"),
    ("systems", "RCONSOLE_ALLOW_USER_HOST", "`0`",
     "Let **non-admins** run commands on the real host. This is remote code execution: leave it off.", "all"),
    ("systems", "RCONSOLE_USER_VM_PROC", "`0`",
     "Bind the host's real `/proc` into VMs that have no PID namespace of their own (gives `/proc/self` and "
     "friends, but `ps`/`top` then show host processes: see the security model). Off by default: such VMs get a "
     "safe, built `/proc` showing only their own processes. VMs with their own PID namespace always see only their "
     "own processes.", "all"),
    ("systems", "RCONSOLE_VM_PIDNS", "`auto`",
     "One PID namespace per VM. `auto`/`on`: use it when the host allows user namespaces and say so in "
     "`vm doctor` when it does not; `off`: never (VMs share the server's PID space).", "all"),
    ("systems", "RCONSOLE_HOST_HOME", "`/home/rconsole`",
     "Where the host shell starts. The Docker image links it to the persistent workspace; if it is missing "
     "or not writable, `<data>/workspace` is used.", "all"),
    ("systems", "RCONSOLE_VM_ROOTFS_URL", "-",
     "Use your own root filesystem tarball for **every** system you install (mirrors, air-gapped hosts, tests). "
     "Default: the catalog's checksum-verified image for the system you pick.", "all"),
    ("systems", "RCONSOLE_VM_ROOTFS_SHA256", "-", "Expected SHA-256 of the override tarball.", "all"),
    ("systems", "RCONSOLE_VM_PROOT", "auto-detect / download",
     "Path to a `proot` binary (5.5.0 or newer).", "all"),
    # ---- services ------------------------------------------------------------------------------
    ("services", "RCONSOLE_SUPERVISOR", "`1`", "Run the `service` supervisor.", "all"),
    # ---- files ---------------------------------------------------------------------------------
    ("files", "RCONSOLE_MAX_UPLOAD_MB", "`1024`", "Largest single file the file browser accepts (big files are sent in parts, so this is not limited by a proxy's request size).", "all"),
    ("files", "RCONSOLE_MAX_EXTRACT_MB", "`2048`",
     "Most an archive may expand to when extracted in the file browser (zip-bomb guard; minimum 16).", "all"),
    # ---- keepalive -----------------------------------------------------------------------------
    ("keepalive", "RCONSOLE_KEEPALIVE", "on on Render, off elsewhere",
     "Ping our own public URL so a free instance is not suspended for inactivity. It cannot prevent "
     "provider restarts, quota limits or maintenance.", "all"),
    ("keepalive", "RCONSOLE_KEEPALIVE_INTERVAL", "`600`", "Seconds between pings (minimum 60).", "all"),
    ("keepalive", "RCONSOLE_KEEPALIVE_EXTRA", "-", "Comma-separated extra URLs to ping as well.", "all"),
    # ---- cluster -------------------------------------------------------------------------------
    ("cluster", "RCONSOLE_CLUSTER_KEY", "-",
     "The shared cluster key. Setting it (or running `cluster init` / `cluster join`) turns clustering on. "
     "Whoever holds it controls every node: treat it like a root password. At least 24 characters.", "all"),
    ("cluster", "RCONSOLE_CLUSTER_JOIN", "-",
     "Comma-separated addresses of nodes to join at start (any node; the head answers). Put it on every node, "
     "including the first, so a node that lost its disk recovers from the others.", "all"),
    ("cluster", "RCONSOLE_CLUSTER_NAME", "service/host name",
     "This node's name in the cluster (a-z, 0-9, `-`, up to 24). Keep it stable across redeploys.", "all"),
    ("cluster", "RCONSOLE_CLUSTER_ROLE", "`auto`",
     "`auto` (no JOIN: found a cluster, JOIN set: join one), `head` or `member`.", "all"),
    ("cluster", "RCONSOLE_CLUSTER_MODE", "`replicated`",
     "`replicated`: every node serves its own full copy. `unified`: the head is the only front door, members forward "
     "every request to it and take all configuration from it, and the head places services on the node with the most "
     "room. Read on the node that founds the cluster; afterwards the head decides (`cluster mode`).", "all"),
    ("cluster", "RCONSOLE_CLUSTER_URL", "the public URL",
     "The address other nodes use to reach this one (Render sets it for you; a VPS needs it).", "all"),
    ("cluster", "RCONSOLE_CLUSTER_TAGS", "detected",
     "Capability tags services can ask for with `--need`. Detected (`render, ephemeral, sleeps` or `vps, persistent, "
     "always-on`); add `name` or remove `-name`.", "all"),
    ("cluster", "RCONSOLE_CLUSTER_PRIORITY", "`100` always-on, else `50`",
     "Who becomes head when the head dies: the highest priority wins.", "all"),
    ("cluster", "RCONSOLE_CLUSTER_FAILOVER", "`auto`",
     "`auto`: with three or more nodes a majority promotes a new head when the head is gone; `manual`: only "
     "`cluster promote`.", "all"),
    ("cluster", "RCONSOLE_CLUSTER_FILES", "`1`", "Keep files in step between nodes.", "all"),
    ("cluster", "RCONSOLE_CLUSTER_FILES_MAX_MB", "`128`",
     "Files above this size are not copied to other nodes.", "all"),
    # ---- backup --------------------------------------------------------------------------------
    ("backup", "RCONSOLE_BACKUP_URL", "-",
     "A **private** git repository that receives the snapshots.", "all"),
    ("backup", "RCONSOLE_BACKUP_TOKEN", "-",
     "Token with write access to that repository only. Not passed to user commands.", "all"),
    ("backup", "RCONSOLE_BACKUP_USER", "`x-access-token`", "Git user name paired with the token.", "all"),
    ("backup", "RCONSOLE_BACKUP_BRANCH", "`rconsole-backup`", "Branch that holds the single snapshot.", "all"),
    ("backup", "RCONSOLE_BACKUP_DIR", "-", "Back up to this folder or mount instead of a git repository.", "all"),
    ("backup", "RCONSOLE_BACKUP_PASSPHRASE", "-",
     "**Required for encrypted backups.** Keep a copy somewhere else: without it a backup cannot be read. "
     "Not passed to user commands.", "all"),
    ("backup", "RCONSOLE_BACKUP_ENCRYPT", "`1`",
     "Encrypt snapshots. Turning it off stores them in plain text.", "all"),
    ("backup", "RCONSOLE_BACKUP_INTERVAL", "`900`",
     "Seconds between backups when something changed (minimum 60).", "all"),
    ("backup", "RCONSOLE_BACKUP_MAX_MB", "`40`",
     "Largest snapshot accepted. Files over 20 MB are always left out.", "all"),
    ("backup", "RCONSOLE_RESTORE_SETUP", "`1`", "Re-run each VM's `vm setup` profiles after a restore.", "all"),
    ("backup", "RCONSOLE_RESTORE_DEPS", "`1`",
     "Reinstall each VM's recorded packages, virtualenvs and Node projects after a restore.", "all"),
    # ---- update --------------------------------------------------------------------------------
    # ---- mcp -----------------------------------------------------------------------------------
    ("services", "RCONSOLE_APPS_TRUSTED", "`Salehin-07`",
     "Comma-separated GitHub owners whose `ra-app-*` repositories install without `--yes`.", "all"),
    ("services", "RCONSOLE_APPS_HOME", "`/home/apps`",
     "Where host apps appear: a link to the apps folder in the data directory.", "all"),
    ("gui", "RCONSOLE_GUI", "`1` (on)",
     "Experimental graphical desktop for Alpine VMs. Nothing runs until a user turns one on. `0` removes it.", "all"),
    ("gui", "RCONSOLE_GUI_IDLE_MIN", "`15`",
     "A desktop with no viewer turns itself off after this many minutes (0 keeps it on).", "all"),
    ("gui", "RCONSOLE_GUI_MAX", "`2`", "Desktops that may run at once on this server.", "all"),
    ("mcp", "RCONSOLE_MCP", "`0` (off)",
     "Switch the MCP server on: AI agents (Claude Code, Codex, OpenCode, ...) can then work here at `/mcp` with a "
     "token you make in Dashboard > AI agents (MCP). Off, `/mcp` answers 404.", "all"),
    ("mcp", "RCONSOLE_MCP_OAUTH", "`1` (on)",
     "Let the Claude app, claude.ai and other clients that cannot send a header token connect by signing in here "
     "(OAuth 2.1) and approving; each connection shows up as a token you can switch off or revoke. Needs "
     "`RCONSOLE_MCP`. `0` turns the sign-in addresses off.", "all"),
    ("mcp", "RCONSOLE_MCP_APPROVAL_WAIT", "`20`",
     "Seconds a call that needs your approval waits for your decision before the agent is told to retry (0 to 120; "
     "0 answers \"pending\" at once).", "all"),
    ("storage", "RCONSOLE_STORAGE", "auto", "`host` keeps files on this disk; `s3`, `webdav`, `cloud` and `folder` use the matching service instead of the repo; `github` keeps your files (workspace and each system's `/home`, `/srv`, `/data`) in the backup repo and uses the disk only as a cache. Left unset it is `github` as soon as the repo, token and passphrase are configured, otherwise `host`; it also falls back to `host` when the repo is not usable. Also switchable in the dashboard.", "all"),
    ("storage", "RCONSOLE_STORAGE_SYSTEM", "`1`", "Also keep each VM's `/root` and every system file that differs from a fresh install in the repo, so a restore needs no package reinstall. `0` keeps them on this disk (packages are then reinstalled after a restore).", "all"),
    ("storage", "RCONSOLE_STORAGE_ENCRYPT", "`1`", "Encrypt file names and contents in the repo (AES-256-GCM, key from `RCONSOLE_BACKUP_PASSPHRASE`). `0` stores them as plain text.", "all"),
    ("storage", "RCONSOLE_STORAGE_BRANCH", "`rconsole-storage`", "Branch of the backup repo that holds the files (must differ from the backup branch).", "all"),
    ("storage", "RCONSOLE_STORAGE_CHUNK_MB", "`48`", "Files are split into pieces of this size before upload (1 to 95; GitHub rejects files over 100 MB).", "all"),
    ("storage", "RCONSOLE_STORAGE_CACHE_MB", "`1024`", "How much of the stored files may sit on the disk; above it, the least recently used big files become placeholders again.", "all"),
    ("storage", "RCONSOLE_STORAGE_STUB_MB", "`4`", "Only files at least this big can become placeholders; smaller files always stay on the disk.", "all"),
    ("storage", "RCONSOLE_STORAGE_INTERVAL", "`20`", "Seconds between looking for changed files to upload (minimum 5).", "all"),
    ("update", "RCONSOLE_UPDATE_REPO", "`Salehin-07/rconsole-ark`",
     "GitHub `owner/repo` that `rconsole update` reads releases from. Point it at your fork.", "all"),
    ("update", "RCONSOLE_UPDATE_TOKEN", "-",
     "Optional GitHub token for `rconsole update` (private forks, rate limits). Not passed to user commands.", "all"),
    ("update", "RCONSOLE_UPDATE_API", "`https://api.github.com`",
     "GitHub API base. Only for tests and GitHub Enterprise mirrors.", "all"),
    # ---- deploy (compose files) ----------------------------------------------------------------
    ("deploy", "RCONSOLE_DOMAIN", "- (required)",
     "`deploy/.env` only: the public hostname Caddy serves and obtains a certificate for. "
     "Also becomes `RCONSOLE_ALLOWED_ORIGINS`. The server itself never reads it.", "compose"),
    ("deploy", "RCONSOLE_VERSION", "`latest`",
     "`deploy/docker-compose.image.yml` only: the image tag to pull from `ghcr.io/salehin-07/rconsole-ark`.",
     "compose"),
    # ---- docker shim (inside VMs) --------------------------------------------------------------
    ("docker", "DRUN_MODE", "`P1` on the host shell, `F1` inside a VM",
     "`drun` / `docker run` wrapper: udocker execution mode (`P1` = proot, `F1` = fakechroot).", "vm"),
    ("docker", "DRUN_PULL_OPTS", "-", "Extra options for the image pull.", "vm"),
    ("docker", "DOCKER_SHIM_LOCAL", "`0` (`drun` sets `1`)",
     "Force the local udocker path even if `DOCKER_HOST` is set.", "vm"),
    ("docker", "DOCKER_HOST", "-",
     "With a real Docker client installed (`vm setup docker`), forwards everything to that daemon.", "vm"),
]

# Names that look like settings but are not (internal markers, heredoc delimiters, test hooks).
INTERNAL = {
    "RCONSOLE_PROFILE_LOADED",   # guard variable of the VM profile loader
    "RCONSOLE_DRUN",             # heredoc delimiter in devsetup.py
    "RCONSOLE_DOCKER_SHIM",      # heredoc delimiter in devsetup.py
    "RCONSOLE_BACKUP",           # prefix: updater.py drops every RCONSOLE_BACKUP_* variable from its child processes
    "RCONSOLE_UPDATE",           # prefix: same for RCONSOLE_UPDATE_*
    "RCONSOLE_TEST_BUSYBOX",     # tests only: path of a static busybox for the real-VM tests
}


def names():
    return [v[1] for v in VARS]


def by_area():
    out = []
    for key, title in AREAS:
        rows = [v for v in VARS if v[0] == key]
        if rows:
            out.append((key, title, rows))
    return out


def table(rows):
    lines = ["| Variable | Default | What it does |", "|---|---|---|"]
    for _area, name, default, desc, scope in rows:
        tag = {"docker": " *(Docker image)*", "compose": " *(compose files)*",
               "serve": " *(`serve.py`)*", "vm": " *(inside VMs)*"}.get(scope, "")
        lines.append(f"| `{name}`{tag} | {default} | {desc} |")
    return "\n".join(lines)


def full_reference():
    """Markdown of the complete reference, one table per area."""
    parts = []
    for _key, title, rows in by_area():
        parts.append(f"### {title}\n\n{table(rows)}\n")
    return "\n".join(parts).rstrip() + "\n"
