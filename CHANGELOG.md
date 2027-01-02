# Changelog

All notable changes. The format follows [Keep a Changelog](https://keepachangelog.com/); versions follow
[Semantic Versioning](https://semver.org/).

## 1.12.0-alpha — 2027-01-02

### Added
- Experimental graphical desktop for Alpine VMs: `vm setup gui`, `gui on|off|status`, and a `/gui` page (menu > Desktop)
  in two forms: a very light **phone** desktop (full-screen apps, big menu and bar) and a **pc** desktop (Openbox,
  tint2, rofi). `vm setup gui [phone|pc|all]`, `gui on [phone|pc]`; your screen decides when you don't say. Off by default per VM; closes itself when unused. See `docs/desktop.md`.
- Settings `RCONSOLE_GUI`, `RCONSOLE_GUI_IDLE_MIN`, `RCONSOLE_GUI_MAX`.
- noVNC 1.6.0 vendored in `static/vendor/novnc` (MPL-2.0).

### Changed
- Pre-release tags (`-alpha`, `-beta`, `-rc`) are published as pre-releases and never move `latest`.

## 1.11.1 — 2026-12-31

### Added
- A small library (`vmtools/procfd.c`) for VMs without `/proc/self`, loaded into their programs.

### Fixed
- Interactive windows and login shells find `bun`, `uv`, `cargo` and other user-installed tools again
  (`/etc/profile` was replacing `PATH`). No `export PATH=…` needed.
- Bun in VMs without a PID namespace (no `/proc/self`, e.g. on Render): `bun install -g`, `bun link`,
  `bun pm ls -g`, `bun init`, `bun create`, `bun build` and `bunx` no longer fail with `ENOENT` or
  "An unknown error occurred". Such VMs now load a small helper, `/usr/local/lib/rconsole/procfd.so`, that
  answers these lookups without exposing the host's `/proc`.
- `vm setup bun` makes sure `bunx` exists, and on Alpine installs Node.js: musl Bun cannot run a symlinked
  `node_modules/.bin` script itself in these VMs. **Alpine: run `vm setup bun` once more.**

## 1.11.0 — 2026-12-29

### Added
- Repo storage now also keeps each VM's `/root` and every system file that differs from a fresh install
  (`RCONSOLE_STORAGE_SYSTEM`, on by default; `storage system off` for the old behaviour).
- `rconsole setup-env`: writes a ready-to-deploy `rconsole.env` (every option, secret and pepper).

### Changed
- After a restore, a VM gets its files back over a fresh image; packages are no longer reinstalled.
- Restoring reads small files in 8 MB groups instead of all at once, to use far less memory.
- `backup restore --yes` now brings back files and missing VMs by itself.

## 1.10.3 — 2026-12-27

### Added
- Apps with `lazy_data` that send a file with `File` now fetch its placeholder automatically.

### Changed
- Vendored app library 1.0.3.

## 1.10.2 — 2026-12-27

### Fixed
- Repo storage now covers each app's `data/` folder, on the host and in VMs. Large app files are no longer limited by the 20 MB per-file and 40 MB total snapshot limits.

### Added
- `"lazy_data": true` in `metadata.json`: large data files may be left as placeholders and fetched on first use. Without it, app data is always restored in full.

## 1.10.1 — 2026-12-27

### Added
- Apps can be installed inside a VM. `app install` and Dashboard > Apps install on the system you are on; `--host` or `--vm=<name>` choose another.
- `files` in `metadata.json`: nothing, the data folder, or a list of folders and files that the file manager may open. Vendored app library 1.0.1.

### Changed
- Apps live in `/home/apps/<name>/`. Installed apps are moved there (the files stay on the persistent disk). **Redeploy** to get the `/home/apps` link: `rconsole update` alone cannot create it.
- The file manager does not show an app's files unless the app shares them.
- `app install` follows your current system; before, it always used the host.

## 1.10.0 — 2026-12-26

The first final release of apps.

### Added
- `app uninstall <name>` removes an app and its data; `--keep-data` keeps the data for a later reinstall. Also in Dashboard > Apps.
- The app store is read with the backup repository's token when that repository is on GitHub.
- Vendored app library 1.0.0.

### Changed
- `app remove` is now the same as `app uninstall`: **it deletes the data** unless `--keep-data` is given.

### Fixed
- Data kept after removing an app could not be deleted afterwards.
- Another repository with the same app name could take over kept data.
- Updating a stopped app started it again.

## 1.10.0-alpha1 — 2026-12-26

### Added
- Apps get `RA_APP_WORKSPACE`, the folder the file manager shows.
- An app can ask for a repo-storage placeholder to be fetched (`X-Rconsole-Hydrate` response header).

### Changed
- The app proxy streams uploads and downloads over 1 MB instead of holding them in memory, and waits 120 s (was 30 s).
- `rconsole update` reads versions written like `1.10.0-alpha1`. From 1.10.0-alpha, redeploy once: its updater cannot see this name.
- Vendored app library 1.0.0-alpha1.

## 1.10.0-alpha — 2026-12-26

### Added
- **Apps (ra-apps).** Anyone can publish a GitHub repository `ra-app-<name>` with a `metadata.json`; admins install
  it with `app install` or from Dashboard > Apps, which also lists published apps.
- Apps can serve a page at `/<name>/`, add console commands and run in the background.
- Store: other people's apps need the GitHub topic `rconsole-app`; logos, creator, docs, website and support links, tags, search. It opens from a saved list at once and
  renews in the background, reading only repositories that changed.
- Library for writing apps (1.0.0-alpha): [rconsole-apps](https://github.com/Salehin-07/rconsole-apps), shipped with Rconsole.
- `rconsole update` understands pre-release versions such as `1.10.0-alpha`.
- Setting `RCONSOLE_APPS_TRUSTED`. App code and data are included in backups.

### Changed
- Dashboard > Apps now shows installed apps and the store above the published ports.

## 1.9.0 — 2026-12-23

### Added
- The sidebar and phone menu are grouped: Workloads, Data, AI and Manage.
- Overview shortcuts to services, terminals, published apps and users.

### Changed
- Overview shows CPU, memory, disk and one switchable chart.
- "Repo storage" is now "Storage" and "AI agents (MCP)" is now "MCP".

### Fixed
- A backup destination that is not set up can no longer be chosen.

## 1.8.0 — 2026-12-22

### Added
- Files and backups can go to Google Drive, Dropbox, OneDrive, S3-compatible storage, WebDAV or a folder.
- Cloud accounts are connected on the dashboard by tapping Connect; no tools on your device.
- Dashboard: **Cloud and other storage**, with a connection test; `storage test <service>`.

### Fixed
- Dashboard pages no longer stick on "loading…" when you switch pages while one is still loading.
- New versions of the dashboard are no longer hidden by cached files.
- The word "null" no longer appears in dashboard dialogs and pages.

## 1.7.3 — 2026-12-13

### Added
- A 20 MB output limit for foreground commands run by an AI agent.
- A terminal that floods faster than the browser can read now skips old output and says so.

### Fixed
- **Freezes that only a redeploy cleared.** Terminal output was sent to the browser while holding the terminal's lock. A
  browser that stopped reading (phone in the background, lost network) blocked it, and every reload then hung one more
  server thread. Each browser now has its own sender and is dropped if one send is stuck for 30 s.
- Websockets are pinged, so a browser that vanished no longer keeps its thread for ever.
- A command from an AI agent that printed without end (`yes`, a noisy server) ignored its time limit and used CPU and
  memory until the server stalled. It is now stopped after 20 MB of output or at its time limit.
- A terminal's file descriptor could be closed twice, which can close an unrelated connection.
- A background job printing a very long line or invalid UTF-8 no longer grows memory without limit or hangs.

### Changed
- Agent and MCP commands run at low CPU priority and are the first to be killed if memory runs out.
- At most two MCP commands run at once; others wait up to 20 s.
- Open terminals use much less idle CPU.

## 1.7.2 — 2026-12-12

### Fixed
- **Gemini on the web can connect.** It showed "The Google redirect URL was rejected by the server" because it registers
  six return addresses and Rconsole accepted at most five. The limit is now 20.
- Clients that ask for a client secret at registration (`client_secret_post` or `client_secret_basic`) now get one, and
  it is checked at the token step. Public clients such as Claude work as before.
- A long `state` value is no longer cut to 500 characters, which would have broken the way back to the app. Longer
  redirect addresses (up to 1000 characters) are accepted.
- `/mcp` accepts protocol version `2025-11-25`, no longer refuses `initialize` over its version header, and logs why
  it refuses a request (sign-in token refusals are logged too).

### Added
- The approval page names Gemini when the connection returns to Google, and still asks you to approve only a
  connection you started yourself.

## 1.7.1 — 2026-12-10

### Fixed (after first real use)
- **The Allow button did nothing.** The approval page's `form-action 'self'` policy also blocks the redirect back to the
  app after the POST, so browsers cancelled it. The policy is gone.
- Assistants that skip registration or send odd registration data (Gemini, others) are accepted: an unregistered
  `client_id` with a valid return address gets the page, marked as unverified; unknown grant types and a client secret
  (Basic auth or form) are ignored instead of rejected. The page may now be shown inside an embedded window.
- Any account can approve a connection (it acts as that account; a normal account stays in its own VM; Rconsole
  commands stay admin-only). Registration, sign-in and token steps are now logged (`mcpoauth` in the service log) to
  make a failing client easy to spot.

### Added
- **The Claude app and claude.ai can now connect to the MCP server.** They cannot send a header token, so Rconsole
  now speaks the MCP OAuth flow (OAuth 2.1 with PKCE, dynamic client registration, protected-resource and
  authorization-server metadata, refresh tokens). In Claude: Settings → Connectors → Add custom connector → URL
  `https://<your-rconsole>/mcp`; Claude opens a page here where an admin signs in (password again, even when already
  signed in), picks the preset and approvals, and presses **Allow**. ChatGPT, Cursor and other clients with the same
  flow work too. Guide: `docs/mcp.md`.
- Each OAuth connection appears in Dashboard → AI agents (MCP) as a normal token (`Claude oauth`): same presets,
  approvals, hard stops, rate limit and audit; **Turn off** / **Revoke** cut it off at once, refresh included.
- Setting `RCONSOLE_MCP_OAUTH` (default on, also in Dashboard → Settings) turns the sign-in addresses off; header
  tokens keep working either way.

### Security
- Only an admin can approve, and the approval page demands the password every time. It cannot be framed, shows where
  the app will be sent back to and warns in red when that is not claude.ai / claude.com, and never redirects to an
  unregistered address.
- Authorization codes last 2 minutes and work once (a replayed code revokes what it issued). Access tokens last an
  hour; refresh tokens last 30 days, rotate on every use, and a replaced one seen again revokes the connection.
  Registration is rate limited and gives a client nothing without an admin's approval.

### Changed
- `/mcp` answers 401 with `WWW-Authenticate: Bearer ... resource_metadata=...` (when OAuth is on) so clients find the
  sign-in; an access token that merely ran out is not counted as a failed guess.

## 1.7.0 — 2026-12-10

### Added
- **MCP server** (`/mcp`, Streamable HTTP) so Claude Code, Codex, OpenCode and any MCP client can work inside Rconsole:
  run commands, read / write / edit / search files and, optionally, use Rconsole's own commands (`service`, `expose`,
  `vm`, ...). Off by default (`RCONSOLE_MCP`); guide in `docs/mcp.md`.
- **Tokens** (`rcm_<id>.<secret>`): header only, hashed at rest, shown once, expiry, IP allow-list, rate limit,
  on/off and revoke; presets `read` / `edit` / `full`; bound to one account (a normal account stays in its own VM);
  optionally pinned to the host or one VM.
- **Approvals**: commands that change anything (and with `all`, file writes) wait for **Approve** in the dashboard or
  `sudo mcp approve`; an approval is for that exact call, once. Commands that look like they read the server's own
  secrets always ask.
- **Dashboard → AI agents (MCP)**: switch, token list with risk labels, new-token dialog with copy-paste setup for
  Claude Code / OpenCode / Codex, waiting approvals, latest calls. Calls also appear in Activity.
- `sudo mcp` command (`on|off|new|list|revoke|pending|approve|deny`); settings `RCONSOLE_MCP` and
  `RCONSOLE_MCP_APPROVAL_WAIT` (also editable in Dashboard → Settings).

### Fixed
- Creating an MCP token pinned to a VM failed with "target must be auto, host or vm:<name>" (the dashboard sent
  `vm:vm:<name>`); the VM list now holds plain names, and the server checks the VM exists for that account.
- MCP tokens vanished after a restart on hosts with a wiped disk: every token change is now backed up at once (not
  on the next schedule), restored tokens take effect immediately, `mcp.json` is restored private, usage counters moved
  to a file that is not backed up (so busy tokens no longer cause endless backups), and the dashboard warns when
  backups are not set up.
- MCP token with target "auto" for an account that has VMs but no default one failed every call; it now uses the
  account's only VM, and with several says how to pin one.

### Changed
- `data/mcp.json` is protected like the other secret files (file tools refuse it) and included in backups; deleting an
  account deletes its tokens.

## 1.6.2 — 2026-12-03

### Added
- A regression test for continuously written files in repo storage (`tests/test_storage.py`).

### Fixed
- **Latency / CPU:** repo storage re-armed its own wake-up whenever any file had been written in the last 2 s, so a
  service that writes continuously (a log, a SQLite file) kept the whole-tree scan running back to back and starved
  the console. Scans are now spaced by at least 3 s (and 10x the cost of the last scan), and every command's "kick"
  is coalesced the same way. A file that never stops changing is stored after 60 s instead of never.
- **Cluster file sync:** the workspace scan no longer runs right after every command on a big tree; its pause between
  scans grows with its cost (40x instead of 20x) and kicked scans respect a cost-based gap.

### Removed
- Dead code and unused declarations (`agent_store.clear_all`, `agent_knowledge.command_names`, unused parameters of
  `cluster.promote` / `clusterunified.sign`, unused `global`/`nonlocal` lines in `gitstore`).

## 1.6.1 — 2026-12-01

### Added
- **Unified cluster mode** (`cluster init --unified`, `RCONSOLE_CLUSTER_MODE=unified`, `cluster mode unified|replicated`).
  The existing mode is unchanged and stays the default; choose per cluster. In unified mode all instances act as one:
  - **One front door.** A member forwards every request (pages, API, uploads, downloads, terminal websockets, apps) to
    the head over a pooled keep-alive connection and returns its answer unchanged; the head sees the real client
    address through an HMAC-signed header. Members answer only `/healthz`, `/static`, node-to-node traffic and public
    apps that live on them. If no head answers, a member shows a self-refreshing 503 page until failover.
  - **The head controls everything.** Accounts, settings, services and exposures are copied head → members only and a
    member's copy is overwritten; the head ignores documents pushed by members. Files still sync both ways.
  - **Compute adds up.** Host services without `--node` are placed (`auto`, with failover) on the node with the most
    free capacity (RAM x CPUs, minus busy CPU; the head keeps a 128 MB reserve); `cluster run auto` and
    `cluster shell auto` do the same for one-off work. The mode is chosen on the head and adopted by members.
  - Tests: `tests/test_cluster_unified.py` (signed header, placement, mode), `tests/test_cluster_unified_live.py`
    (three real processes: forwarding, one login across nodes, placement, head failover) and
    `tests/test_cluster_recovery_live.py` (blank-disk head, typed key vs environment key, backup restore).

### Fixed
- **`cluster join` answered 401 with the right key.** A key typed into `cluster join` / `cluster init` lost to an older
  `RCONSOLE_CLUSTER_KEY` in the environment. It is now pinned for as long as the environment still holds the value it
  held then (change the environment and the environment wins again). A refused key now says so, shows both key
  fingerprints (`cluster` shows this node's), and tells you what to check; a node with no cluster says it was probably
  redeployed without its key.
- **A member could not reconnect after the head was redeployed.** The head came back on a blank disk, founded a new
  cluster and answered 403, and the member never rejoined. A member now re-seeds a head that forgot the cluster
  (roster, epoch, mode, accounts, settings, services), or asks to be added again if the head has an older roster.
- **The cluster was not restored from the backup repository.** On a blank disk the restore looked at the plain branch
  while a clustered node writes `<branch>-<node>`, and it kept a placeholder `cluster.json` instead of restoring the
  real one. Restore now tries every branch the node may have used and replaces a placeholder, so the node remembers
  its cluster (key, roster, mode) after a redeploy.

### Added
- **One backup repository for the whole cluster.** A member without backup settings of its own uses the head's
  repository automatically (sealed by the cluster key, encrypted repos only, each node writes its own branch). This
  holds in both modes, follows a changed token or passphrase, and `cluster` shows where each node backs up.
- A backup is pushed shortly after the cluster's own state changes (init, join, promote, mode), so a redeploy right
  after cannot lose it.

### Changed
- The replicated mode (v1.6.0 behaviour) is untouched and remains the default; `cluster` and `cluster init` now show
  the mode, and `cluster run` / `cluster shell` accept `auto` as the node.

## 1.6.0 — 2026-12-01

### Added
- **Cluster: several instances acting as one** (`cluster`, Dashboard > Cluster, [docs/cluster.md](docs/cluster.md)). Join
  two or more instances (three free Render accounts, Render plus a VPS, ...) with one shared key. Open any node and
  see the same accounts, passwords, settings, services, exposed apps and files; memory and CPU add up; a node that
  loses its disk (every Render free redeploy) recovers everything from the others.
  - **No added latency on your own requests.** Every node keeps a full local copy and syncs in the background (per-key
    newest-change-wins for accounts, services, exposures and settings; announcements plus pulled, checksummed content
    for files; heartbeats with digests repair anything missed). Only what you aim at another node costs one hop:
    `cluster run <node> <cmd>`, `cluster shell <node>` (sealed terminal relay), and exposed apps that run elsewhere.
  - **Head and members.** The head owns the roster and decides placement; with three or more nodes a majority promotes
    the best remaining node when the head dies (`cluster promote` for two nodes); the old head steps down on return.
  - **Mixing Render and a VPS.** Nodes carry tags (`render, ephemeral, sleeps` / `vps, persistent, always-on`);
    `service add --node <name|auto> --need <tags> --failover` places work where it fits, and failover moves a service
    from a dead node to a live one. The always-on node's heartbeats keep sleeping Render nodes awake.
  - **Security.** Everything between nodes is AES-256-GCM sealed with keys derived from the cluster key (safe even over
    plain http), bound to path, sender and time, single-use; one-time tokens hop you between nodes already logged in;
    file sync is confined to the repo-storage roots, never follows symlinks, copies no caches, keeps conflict copies.
  - **Console and dashboard.** A Node switcher in the console menu shows each node's latency *from your browser*;
    the Cluster page shows nodes, combined memory/CPU/disk, where services run, join instructions and events.
  - New settings `RCONSOLE_CLUSTER_KEY`, `_JOIN`, `_NAME`, `_ROLE`, `_URL`, `_TAGS`, `_PRIORITY`, `_FAILOVER`, `_FILES`,
    `_FILES_MAX_MB` (all in Dashboard > Settings); backups get one branch per node.
- Tests: `tests/test_cluster.py` (transport, merge rules, placement, file-sync safety) and `tests/test_cluster_live.py`
  (three real nodes: accounts, files, settings, services, app proxy, terminal relay, wiped-node recovery, failover,
  head election, kick/leave).

### Changed
- Inside a cluster the default storage mode is `host` (files stay in step between nodes) and backup / storage branches
  carry the node name; `service list` shows `name@node` and `remote` services; `RCONSOLE_CLUSTER_KEY` is a secret
  (never reaches commands).

### Notes
- Systems (VMs) are per node; a service in a system moves only to a node that has that system. Files above
  `RCONSOLE_CLUSTER_FILES_MAX_MB` and symlinks are not copied. Repo storage and file sync are alternatives (see docs).
- Tested on localhost (separate processes, built-in server and gunicorn); not yet on real Render accounts plus a VPS.

## 1.5.12 — 2026-11-28

### Added
- **A much better Node.js, npm and browser experience** (`vm setup`):
  - `node` now installs the **current LTS from nodejs.org** (checksum-verified; the distro's package is only the fallback,
    because Debian/Ubuntu ship Node 12-18), tunes npm for a small host (global packages in `/root/.npm-global` so a
    restore keeps them, no progress bar, no install-time audit or funding noise, fewer parallel sockets, more retries)
    and installs **pnpm**.
  - `bun`: **Bun**, a JavaScript runtime and very fast package manager (the closest thing Node has to what `uv` did for
    pip). `pnpm` and `bun` are both offered because neither is guaranteed to behave under PRoot on every package.
  - `chromium`: Node.js plus a **headless Chromium that starts inside a VM**. The `chromium` command is a launcher that
    adds the flags a VM needs (`--no-sandbox`, `--disable-dev-shm-usage`, `--no-zygote`; extra ones via
    `CHROMIUM_EXTRA_FLAGS`); `PUPPETEER_EXECUTABLE_PATH`, `CHROME_PATH` and the skip-download variables are set in
    `~/.profile`; the setup ends with a launch self-test. Ubuntu, whose `chromium` is a snap stub, gets Chrome for Testing
    instead (x86-64 only; use a Debian VM on ARM).
  - `video`: `chromium` plus ffmpeg and fonts, for **Remotion** and similar tools (the failure that started this:
    `npx remotion render` found no Chromium). The finishing message shows the exact render command
    (`--browser-executable=/usr/local/bin/chromium --concurrency=1`).
- **Screenshots in the README and the docs site**: a hero image of the terminal, file manager and editor (phone
  screenshots, cropped and framed) and an animated tour, in `docs/img/`.

### Changed
- **One start command in every document: `uv run python serve.py`.** The README said `main.py` while the quick start said
  `serve.py`. `main.py` stays as a plain development entry point; a test now fails if a document recommends it again.
- The tagline and wording say **Linux environments (PRoot)** instead of "virtual machines" (README, docs, code comments,
  the GitHub description and topics): they are not real VMs.
- The README gained a no-Python route: `docker build` straight from the GitHub URL.

## 1.5.11 — 2026-11-25

### Added
- **VM snapshots** (`vm snapshot create | list | restore | delete`): a named, compressed copy of a VM (system files and `/root`,
  with its setup and package records). Restore unpacks next to the VM and switches over only on success, so a failed restore changes
  nothing. Max 5 per VM; the VM is locked while a job runs. Snapshots survive `vm remove`.
- **VM clones** (`vm clone <vm>[@snapshot] <new>`): an independent second VM in seconds, from a VM or from a snapshot. A clone is
  rebuilt from its distro after a fresh deploy (`sandbox._rebuild_one`).
- **Pre-baked templates** (`vm template list | save | bake | use | delete`): freeze a prepared VM, or `bake` one from scratch (distro
  plus `vm setup` profiles, in a scratch VM that is always removed), then start new VMs from it in seconds. Secrets are never copied in;
  admins can make a template `--shared`.
- **Database viewer** in the file manager: `.db`, `.sqlite`, `.sqlite3`, `.db3`, `.s3db`, `.sl3`, `.sqlitedb` open a read-only SQLite
  browser (tables, views, sortable/searchable rows, structure, a `SELECT` box). The engine (`dbview.py`) runs in a resource-limited child
  process, opens the file `mode=ro`, sets `query_only`, uses an authorizer that refuses everything but reads, and stops slow queries.
- **Active Ports**: `vm ports` and a dashboard list of every TCP port each VM listens on, with an **Open in Proxy** switch per port
  (`/api/vm/ports`; same registry as `expose`). Ports are attributed to a VM through its own processes.
- The README title now reads "a fully free, web-based Linux development environment".

### Fixed
- **`rconsole update` no longer needs a token for a public repo.** It stopped with "GitHub refused the request (HTTP 403)" because GitHub's
  anonymous API allows only 60 requests an hour per IP address, which a shared host such as Render uses up. On HTTP 403/429 (no token set)
  the updater now reads the public release feed (`releases.atom`), the raw `CHANGELOG.md` of the tag and the plain
  `releases/download/<tag>/` links, none of which count against that quota; checksums are verified exactly as before. Installations older than
  1.5.11 still need one redeploy (or a token) to get this fix.

### Changed
- **Python 3.15 is now the default**: `python:3.15-slim` in the Dockerfile, `.python-version`, and CI runs the whole suite on 3.15 and on 3.14
  (the supported floor, `requires-python >= 3.14`, is unchanged). The suite passes unchanged on both.
- **Dependencies updated** to their latest releases: gunicorn 27.0.1 (stricter HTTP parsing: a request whose `Transfer-Encoding` does not end in
  `chunked` is now refused; fixes dropped keep-alive requests on the threaded worker we use), certifi 2026.11.20, charset-normalizer 3.5.3, ruff
  0.17.6; `pyproject.toml` now requires `gunicorn>=27.0.1`. `requirements.txt` and `uv.lock` are regenerated.
- `vm doctor` checks the mirror of a clone's base distro; `vm status` shows snapshot counts and the last copy job.
- A new locked state, `working`, is shown while a snapshot, restore or clone runs.

## 1.5.10 — 2026-11-24

### Added
- **`service add … --expose PORT:NAME --public`.** `expose` already took `--public` (open to anyone, no login, admins only); the
  `--expose` option of `service add` now does too, so a supervised app can be published publicly in one command. Normal users
  get the same refusal as with `expose`, `--public` without `--expose` is rejected with a hint, and `service list` marks
  public exposures with `(public)`.
- **Laptop / desktop layout.** The file manager is wider on large screens and **resizable** (drag its left edge, double-click to
  reset; remembered per browser). Wide windows get roomier margins, short windows (landscape phones, small laptops) get tighter bars.
- **File manager keyboard control:** Up / Down / Home / End move the selection (Shift extends it), Enter opens, F2 renames,
  Backspace goes up a folder, Delete deletes, Ctrl/Cmd+A selects all, Esc clears.
- Tabs are keyboard reachable (Enter / Space selects, Delete closes) and a middle-click closes a tab.
- Row actions (download, rename, delete) show on hover or focus on desktop and stay visible on touch; every button has a press state.

### Changed
- `service add` usage, the in-console help, COMMANDS, FEATURES, FREE_HOSTING, the hosting docs and the built-in agent's
  knowledge now describe `--expose PORT:NAME [--public]`. The confirmation line says whether the app is open to anyone or
  needs a login.

### Fixed
- **Double-clicking a folder opened two levels deep.** Both clicks of a double-click opened an item, and the second landed on a
  row of the new folder. The second click is now ignored, and a double-click on a row's blank space never fires right after an open.
- **Hover that stuck on phones and tablets.** Hover highlights now only exist on devices that can really hover; a tap no longer
  leaves a row, tab or button looking "pressed".
- **Light and paper themes had dark buttons and fields.** Console, file manager, editor and dialog controls used fixed dark colours;
  they now follow the theme.
- Tabs had no name limit and a tiny close target; names now truncate with an ellipsis and the close button is a proper target.
- Terminal output is selectable with a text cursor again on every theme.

## 1.5.9 — 2026-11-23

### Added
- **Every VM has its own `/proc`, isolated from all the others.** On hosts without PID namespaces each VM's `/proc` is built
  per VM (`procview.py`) and holds only that VM's own processes plus harmless host-wide files; no VM can see another VM's,
  another user's or the server's processes. Hosts with user namespaces keep the real private `/proc` per VM.

### Fixed
- **All process tools work in every VM, not only Alpine.** `pgrep`, `pkill`, `pidof`, `killall`, `pstree`, `htop`, `ps` and `top`
  each use the system tool when the VM has a real `/proc/self` and otherwise work from the VM's own `/proc` view (`pgrep`
  takes `-f -x -l -a -c -n -o -i -v -d`; `pkill` and `killall` take `-SIGNAL`). `free`, `uptime`, `df`, `mount` and `vmstat` read
  files the built `/proc` provides. **`netstat`** works too: the VM's `/proc/net/{tcp,tcp6,udp,udp6}` are filtered to the sockets
  its own processes hold, so a VM sees its own ports and no one else's (`ss` uses netlink and still lists the whole host;
  nothing on a host without network namespaces can change that).
- **`top` in an Alpine VM printed the same error.** It gets the same fallback: a refreshing list of the VM's own processes with
  uptime, load and memory (`top -b -n 1`, `-d`, `-n` work).
- **`ps` in an Alpine VM printed "Error, do this: mount -t proc proc /proc".** Alpine's busybox `ps` refuses to run without
  `/proc/self`, which a VM without a PID namespace cannot have. Every VM now gets a small `ps` in `/usr/local/bin`: when
  `/proc/self` exists it runs the system `ps`, otherwise it lists the VM's own processes (PID, USER, TIME, COMMAND) from its
  built `/proc`. `ps aux` and `ps` both work; other flags are ignored there.
- **The host shell (`shell`) had no history and no path in its prompt.** The interactive host window ran `sh`, which is
  dash on Debian: no up/down-arrow history, no Ctrl+R, and a bare `$`. It now starts **bash** with a managed rc file
  (`data/host.bashrc`): the prompt is `rconsole@host:<path>$` like the VM windows, up/down walk through earlier commands,
  and history is saved as you go in `~/.bash_history` (or the workspace when the home is not writable), so it survives a
  closed tab and a restart. Your own `~/.bashrc` is still read afterwards, so your prompt settings win. Without bash
  the plain shell still shows the path (through `$ENV`). Commands run with `@host <cmd>` are unchanged.
- **VMs on hosts without PID namespaces (Render and most containers) had almost no `/proc`.** They saw seven files, so
  `ps`, `top`, `pgrep`, `df`, `mount`, `vmstat` and `free` failed or printed nothing. Handing them the real `/proc` is not an
  option (checked: a VM could read `/proc/<other pid>/fd/N` and open a file outside its own root, and read other
  processes' `environ`). So the `/proc` of such a VM is now **built for it** (`procview.py`):
  - the host-wide, harmless files and folders are bound live: `uptime`, `meminfo`, `cpuinfo`, `loadavg`, `version`,
    `stat`, `vmstat`, `diskstats`, `filesystems`, `partitions`, `swaps`, `devices`, `cgroups`, `pressure`, `sys/kernel/*`
    (random, hostname, osrelease, pid_max ...), `sys/vm`, `sys/fs/file-nr`;
  - **the VM's own processes**, and only those, appear as `/proc/<pid>/{stat,status,statm,cmdline,comm}`, refreshed
    every two seconds while the VM is in use, so `ps aux`, `top`, `pgrep` and `pidof` work and show nothing of other
    VMs, other users or the server. They are plain copies, never links into the host;
  - a `mounts` file describes the VM, so `df` and `mount` have something sensible to read.
  The folder is writable by the VM, so every write is defensive (`O_NOFOLLOW`, temp file + rename, anything the VM plants
  is deleted on the next refresh). Tested with a planted symlink at every level: nothing outside the folder is touched.
  Still absent without a PID namespace, because only the kernel can give them out safely: `/proc/self`, `/proc/<pid>/fd`,
  `environ`, `exe`, `cwd`. On a host that allows user namespaces a VM has the real, private `/proc` as before.

### Security
- **The server marks itself non-dumpable** (`procguard.py`, `PR_SET_DUMPABLE=0`) when it starts, in `app.py` and in
  `gunicorn.conf.py`. Any process of the same user may read `/proc/<pid>/environ` and `fd` of another process of that user
  unless it is non-dumpable. The server holds the backup token, the passphrase and the session key, so a VM that is
  given the real `/proc` (`RCONSOLE_USER_VM_PROC=1`, or `RCONSOLE_VM_PIDNS=off` for admins) can no longer read them.
  Programs the server starts are dumpable again, as `exec` resets the flag. Side effect: no core dumps of the server.

## 1.5.8 — 2026-11-22

### Changed
- **New look for the dashboard and the AI agent.** A shared design system (`static/tokens.css`) derives every surface,
  line, text level and accent from the theme colours, so all 17 themes stay coherent; each theme also has its own quiet
  accent. Inter and JetBrains Mono are bundled (no external requests). The agent page now follows what people know from
  Claude, ChatGPT and Gemini: chat list sidebar, one centred reading column, assistant text without bubbles, and a floating
  composer holding the working directory, mode, model and send buttons. Deleting a chat uses an in-page dialog.
  The dashboard has a left sidebar on wide screens (drawer on phones), calmer cards and one control size.
- **Light theme** redrawn: warm paper surfaces, a clay accent, text that meets WCAG AA, and a matching terminal palette.

### Added
- **Built-in `find-skills` skill** (`bundled_skills/`), always available to the agent, lowest priority (your own skill with
  the same name wins). It finds skills and tells the person the `/skills add` command; the agent never installs one itself.

- **Context window detection.** The agent reads each model's window from the provider's model list (`context_length`,
  `context_window`, `max_model_len`, `max_input_tokens` and similar) instead of defaulting to 32k, so 500k and 1M models
  are used in full. Order: dashboard override, provider-reported, well-known table (now incl. gpt-oss, Qwen, Gemma), default.

### Fixed
- Settings fields without help text no longer show the word "null".
- The agent tried to open `/skills` as a folder when `find-skills` said "check `/skills`" (a chat command, not a path);
  the skill now points to the skills catalog and the `skill` tool.
- The jump-to-latest button no longer covers the status line on phones.

## 1.5.7 — 2026-11-22

### Added
- **Agent skills.** Folders with a `SKILL.md`, in the same format OpenCode and Claude Code use. They live in
  `~/.rconsole/skills` or `<project>/.rconsole/skills` (`.claude/skills`, `.agents/skills` and `.opencode/skills` are read
  too). The prompt carries only each skill's name and description; the new `skill` tool loads the full text when a task
  matches, and `/<name>` runs one by hand. `/skills`, `/skills add <owner/repo | github link> [names] [--project]`,
  `/skills new <name>` and `/skills remove <name>` manage them. Installs only download from github.com, refuse unsafe
  paths and oversized archives, and never leave a half-installed skill.
- **The agent knows it runs inside Rconsole.** The system prompt now carries a compact manual (console commands versus shell
  commands, host versus VM, `expose` / `service` / `keepalive` / `storage` / `backup`, free-hosting limits), the live
  environment (Rconsole version, host or VM and which Linux, package manager, working directory and its contents) and
  the name of its maker. The new `rconsole_docs` tool looks up the shipped reference (COMMANDS.md and friends) instead of
  guessing. A test fails when a console command is missing from the manual.
- **Sensible project folders.** In a project folder the agent works right there; from the general landing folder it creates
  a named folder for a new website, bot or app and builds inside it, then reports the path, how to run it and the `expose`
  line.

### Fixed
- **Model browser, dashboard.** "Browse models" used a native `<datalist>`, which phones do not show and which only listed
  matches for what was already typed. It is now a searchable list in a dialog (touch friendly, keyboard navigable, reload
  button, "use this id as typed"). It works with a key or address you typed but have not saved yet.
- **Model browser, agent page.** Providers are a swipeable row of chips instead of a tall list that pushed the models off
  the screen, the keyboard no longer pops up over the list on phones, switching provider while a list loads can no longer
  show the wrong list, and errors say what to do.
- **`/api/agent/models` answered for the wrong provider.** Asking for a provider that was not ready silently listed the
  default provider's models or failed with an unhelpful error. It now lists exactly the provider asked for.
- **"Back to the console".** A proper pill button with an icon (a round arrow on phones, a full-width row at the top of
  the menu) that steps back in history when you came from the console, so it returns instantly exactly as you left it,
  and is a normal link otherwise. The agent page's back link got the same treatment.

### Changed
- **The README is a front page again** (730 lines down to about 70). Nothing was deleted: the long sections moved word for
  word to `docs/` (`about`, `vm`, `console`, `hosting-apps`, `ai-agent`, `troubleshooting`, `testing`) and the documentation
  website builds from those files.

## 1.5.6 — 2026-11-21

### Changed
- **The built-in AI agent is rebuilt from scratch.** The first version (one 800-line file driven by one HTTP request per
  step, with a conversation that lived in the tab) is gone. `sudo agent` now opens a proper agent page (`/agent`):
  - **Streaming and a modern UI.** Text appears as it is written; tool calls are cards with status, timing and live
    command output; edits show a coloured diff with a `+/-` count; markdown, tables and highlighted code blocks with a
    Copy button; a task list, a context meter, a model picker, a mode picker, `/` command and `@file` completion. It works
    on phones (drawer for chats, bottom sheets).
  - **Sessions and history like Claude Code, OpenCode and Codex.** Every chat is saved and listed by day with search;
    continue (`sudo agent -c`), resume (`-r <id>`), rename, branch, delete, export as Markdown. A turn keeps running on the
    server if the connection drops and the page picks it up again from where it stopped (also after a reload).
  - **Better tools.** `read` (ranges, binary-safe), `edit` (exact replace, uniqueness check, "closest text" hint, multi-edit,
    CRLF kept, refuses stale files), `write`, `grep`, `glob`, `ls`, `bash` (persistent `cd`, live output, timeouts, background
    jobs with `bash_output` / `bash_kill`), `web_fetch`, `web_search`, `todo_write`, `ask_user`, and `exit_plan_mode`.
  - **Permission modes.** Plan (read-only, then you approve the plan), Ask, Edit, Auto. Read-only commands never ask;
    "Always allow" remembers a command for the chat. `/undo` restores the files the last turn changed.
  - **Project awareness.** `AGENTS.md` / `CLAUDE.md` are loaded automatically, `/init` writes one, custom slash commands
    come from `.rconsole/commands/*.md`, standing instructions can be set in the dashboard.
  - **Optimised for tiny machines.** File tools touch the filesystem directly (no shell per read or search), one streaming
    request per step, parallel read-only calls (max 4 threads), append-only transcripts, an on-disk chat index, only a few
    chats in memory, size-capped tool results, two-stage context management (stub old output in rare batches so provider
    prompt caches stay valid, then summarise), prompt caching on Anthropic, a limit on chats running at once.
- `sudo agent -p <task>` runs one task in the console and prints the answer; `sudo agent --cli` keeps a plain line-by-line
  session (built on the same engine).

### Added
- **Dashboard → AI agent**: connect providers without touching the environment. Built in: OpenCode Zen, Anthropic, OpenAI,
  **OpenRouter**, **Hugging Face**, Groq, Google Gemini, DeepSeek, Mistral, xAI, Together, Cerebras, Fireworks, NVIDIA NIM,
  Ollama, LM Studio, plus **Add your own** for any OpenAI-compatible server. Per provider: API key (stored in
  `data/agent/providers.json`, mode 0600, write-only: never sent back to the browser), server address, model with **Browse
  models**, **Test**, context window, max output tokens, extra headers and request body, enable/disable, default. Global
  options: starting mode, steps per message, chats at once, summarise threshold, command time limit, standing instructions.
- A key set the old way (`sudo env set ...` or the server environment) still works, including `OPENCODE_MODEL`,
  `OPENAI_BASE_URL` and the like; `sudo env import` knows the new providers' variables (`HF_TOKEN`, ...).
- An **AI agent** link in the console menu (admins).

### Fixed
- Server-sent event streams are no longer gzip-compressed by the response hook, which had to read a stream to its end
  before sending it (nothing would have arrived until the turn finished).

### Security
- The agent's file tools refuse the server's secrets (`secret.key`, `pepper.key`, `users.json`, `settings.json`, stored
  environments, the provider keys); known keys are scrubbed from tool output and error text; `web_fetch` refuses
  cloud-metadata addresses and marks fetched text as untrusted.

## 1.5.5 — 2026-11-19

### Added
- **`--no-rewrite` option** for `expose` and for `service add ... --expose`, for apps that already handle the
  `/name/` prefix themselves and don't want their HTML/CSS touched. `expose list` shows `(no-rewrite)` for those.

### Changed
- **`expose` rewrites root-relative links automatically.** Before, an app that did not know it lived under `/name/`
  needed `expose 8000 name --rewrite` or its CSS/JS links broke. Now root-relative links in HTML and CSS
  (the `href`, `src`, `action` and `poster` attributes, and CSS `url()` values) are fixed for every exposure, no flag needed.
  `--rewrite` is still accepted (it does nothing) so old commands and notes keep working; passing both flags is
  refused. Exposures saved by older versions get rewriting too.
- **`service add ... --expose PORT:NAME` rewrites automatically as well.** It used to create the exposure with
  rewriting off, with no way to turn it on. It now behaves exactly like `expose`.
- **`service add` starts in the directory you are in.** Without `--cwd`, the service now uses your current directory
  (the one the prompt shows) instead of the fixed default, and the confirmation says which one it picked. An explicit
  `--cwd` still wins, and a relative `--cwd` is taken from where you are. If you target a different system than the
  one you are in (for example `--vm debian` while in the host shell), the old default for that system is used.

## 1.5.4 — 2026-11-18

### Added
- **CI now runs every browser-side check on each push.** Until now only `ui_check.js` ran in CI; the dashboard
  (`dashboard_check.js`) and PDF viewer (`pdf_viewer_check.js`) checks were run by hand, which is how the collapsed
  stat cards in 1.5.3 got through. All five `tests/js` checks now run in the "UI checks (jsdom)" step.

### Changed
- **Dependencies refreshed (patch/minor, no behaviour change):** certifi 2026.10.23, urllib3 2.8.0, werkzeug 3.1.9,
  idna 3.20, charset-normalizer 3.5.2, click 8.5.1, markupsafe 3.0.4, markdown 3.11.3, pywinpty 3.1.2 (Windows only).
  `uv.lock` and `requirements.txt` were out of step with each other; both are regenerated from the same resolution
  now. gunicorn stays on 26.x on purpose (the single-worker shutdown behaviour is tuned to it).

## 1.5.3 — 2026-11-15

### Fixed
- **Dashboard overview: the stat cards (CPU, Memory, Disk, Network, Users, Terminals, Jobs, ...) showed nothing.**
  The v1.5.0 redesign added a `.meter` style for thin progress bars (8 px high, content hidden). The overview cards
  used the same class name, so every card was squeezed to 8 px and its text, bar and trend line were clipped away,
  while the charts below (a different class) kept working. The cards are now `.card.stat`, so the two no longer
  collide. `tests/js/dashboard_check.js` also checks that no element carries both `card` and `meter`.

### Added
- **Word, Excel and PowerPoint files open in the file browser viewer.** `.docx` shows as a formatted document,
  `.xlsx` / `.xlsm` / `.xls` as a table with one tab per sheet (first 2000 rows x 60 columns of a sheet), `.pptx` as
  the text of each slide. Everything is parsed in your browser by bundled libraries (mammoth, SheetJS, JSZip;
  `static/vendor/office`, no external requests, nothing converted on the server) and drawn inside a sandboxed iframe
  that cannot run scripts or reach the console. Files over 40 MB and password-protected or damaged files offer a
  download instead. Old binary `.doc` / `.ppt` cannot be previewed, so the viewer offers the download. These files
  are never opened in the code editor.

## 1.5.2 — 2026-11-15

### Changed
- **Repo storage publishes a file only when it is complete and verified.** An upload now goes in three steps:
  (1) every piece is re-read from disk and checked against its id (hash, or MAC + decryption), (2) the pieces are
  pushed first, in their own commits, and the repository is read back to confirm that every piece the new file needs
  is really there, (3) only then is the manifest (the file list) pushed in one small commit. If the upload stops
  anywhere before step 3 (connection lost, server restart, a failed check), nothing refers to the new pieces, so a
  reader or a fresh deploy gets the **previous complete file**, never a half-written one. A file whose pieces did not
  arrive is left out of the manifest and retried by the next sync.
- **Unused pieces are cleaned up by a separate job** instead of in the same push that switches the manifest. A piece
  that is in no manifest entry (a stopped upload, a replaced or deleted file) is removed once it has been unused for
  6 hours; the cleanup runs every 6 hours after a sync. It refuses to delete anything when the stored file list
  cannot be read.

### Added
- `sudo storage gc [--now]`: run the cleanup right away (`--now` skips the 6-hour wait). `storage` status shows how
  many unused pieces are waiting.
- **A PDF viewer that works on very big files.** The file browser's PDF viewer used to show a blank page until the
  whole file had loaded. The new one (bundled pdf.js, no external requests) shows "Opening PDF…" with the download
  progress at once, fetches **byte ranges only** (the start of the file first, then just what the visible pages
  need), draws the pages on screen and the ones next to them (nearest to the middle first), frees pages far away,
  and has a page box (jump to any page, which is fetched first), previous / next page and zoom. A password-protected or
  damaged PDF shows an explanation with "Open in a new tab" / "Download" instead of a blank area.

### Fixed
- A big PDF showed nothing while loading.

## 1.5.1 — 2026-11-13

### Changed
- **No forced `sudo cpass` any more.** Logging in with the factory `ark`/`ark` login no longer locks the console
  (and the terminal socket, file APIs…) until you run `sudo cpass`. The Overview alert and the Account page remind you
  while the factory password is in use. `RCONSOLE_ADMIN_PASSWORD` still sets the first password.
- **The dashboard is for everyone.** The ⚙ menu has a Dashboard link for every user. Admins keep the full dashboard;
  a normal user gets a limited one: their own overview, services (with logs), exposed ports and hosted apps, Linux
  systems, jobs and terminals, all read-only. Admin sections, server metrics, other users and every admin action stay
  admin-only (403).
- **Overall UI refresh:** shared design tokens, one keyboard focus ring, slim theme-aware scrollbars, a calmer login
  card, clearer tab and file-row states, larger touch targets for file rows.

### Added
- **Change your own password from the dashboard** (Dashboard → **Account**, for admins and normal users): current
  password required, wrong guesses are throttled like logins, every change is audited. Same as `sudo cpass`.
- **PDF viewer in the file browser** (next to photos, videos and music). Browsers without an inline PDF viewer (most
  phones) get "Open in a new tab" and "Download" buttons.

### Fixed
- **The file editor never opens compressed or binary files** (archives, images, executables, databases, Office files,
  anything with NUL bytes…): the file manager, `edit` and `fm` say why and offer the download; saving over such a file
  is refused too, so it can't be corrupted. Previously a file the editor failed to load (for example one over the size
  limit) opened as an empty editor, and saving would have overwritten the real file.

## 1.5.0 — 2026-11-12

### Fixed
- **Files over 64 MB could not be uploaded** (the default per-file limit was 64 MB and refused them before any
  splitting). The default is now 1024 MB, and big files are sent in **parts of 24 MB** (each part is retried on its
  own), so no proxy's request-size limit can reject them either. A 103 MB file is stored as three pieces and comes
  back bit-for-bit identical.
- Repo storage pieces default to 48 MB (was 50) so none of them crosses GitHub's 50 MB large-file warning.

### Added
- **Repo storage: your files live in the GitHub repo, the host disk only caches them.** Switch it on in the dashboard
  (**Repo storage**) or with `RCONSOLE_STORAGE=github`. It stores the workspace and each system's `/home`, `/srv`
  and `/data`; `/root`, `/etc`, `/proc`, `/app` and the other system folders stay on the host. Files are cut into
  pieces of at most `RCONSOLE_STORAGE_CHUNK_MB` (default 48, maximum 95: GitHub rejects files over 100 MB) and joined
  again when opened, so any file size works. Identical data is stored once; appending to a log re-sends only its last
  piece. Uploads from the 📁 upload button (files and folders), edits, shell commands and extraction are all synced.
  A restart or a fresh deploy needs only the repo: the folder tree comes back, small files immediately, big files as
  placeholders that are fetched the moment the file manager or a command touches them. The cache is capped
  (`RCONSOLE_STORAGE_CACHE_MB`): the least recently used big files become placeholders again.
  If the repo is not set up (or the mode is `host`) nothing changes at all: files stay on the disk exactly as before.
- **Encrypted or plain, switchable from the dashboard.** Pieces and the file list are AES-256-GCM encrypted (key from
  the backup passphrase) or stored as plain text, your choice; "rewrite everything" converts what is already there.
- **Every environment option is editable from the dashboard** (new **Settings** page): validated, saved in
  `data/settings.json` (private, wins over the environment variable), applied live where possible and marked
  *restart* where not, with a Restart button. Tokens and passphrases are write-only. Settings travel with backups
  (without secrets). The repo, token, passphrase, branch, storage mode and encryption also have their own
  **Repo storage** page with a connection test.
- `storage` command: `storage` (status), `storage get|pin|unpin <path>`, `sudo storage sync|mode|encrypt`.
- New variables: `RCONSOLE_STORAGE`, `_ENCRYPT`, `_BRANCH`, `_CHUNK_MB`, `_CACHE_MB`, `_STUB_MB`, `_INTERVAL`.

### Changed
- **Repo storage is now the default as soon as the repo is set up** (URL, token and, when encrypting, the
  passphrase) and `RCONSOLE_STORAGE` is not set; choosing `host` explicitly still wins. Saving the connection in the
  dashboard switches it on at once.
- **Settings show the value in force**, the real number or text, never an empty box with a faint placeholder; a
  setting changed in the dashboard says what **Reset** will go back to.
- **Dashboard redesign, mobile first.** One design system for every control: the same 44 px touch height, radius,
  border and focus ring for inputs, selects, switches, segmented controls and buttons; real switches instead of
  On/Off dropdowns; custom dialogs (bottom sheets on phones, with Esc and focus handling) instead of the browser's
  confirm/prompt; styled toasts; a **menu button** on phones that opens a drawer with every page instead of a cramped tab strip. **Settings**: collapsible groups with a description each, search, a sticky "N unsaved changes"
  bar (Save / Discard), units next to numbers, help text under each field, saved-secret chips. **Repo storage**: a
  status card that says in words where your files live, four stat tiles with a cache meter, and a guided setup
  (connect, where files live, encryption, maintenance) with a readiness checklist.
- With repo storage on, the workspace is no longer included in backups (it is already in the repo).
- gunicorn's config reads `data/settings.json` too, so a saved port, thread count or log level applies at start.

### Notes
- Repo storage uses plain `git` (partial clones, one push per batch, one commit that replaces the branch, so the repo
  never accumulates history); it works with any git host, not only GitHub.
- A program that opens a big file you did not name on its command line sees a small placeholder text: run
  `storage get <path>` first or `storage pin <path>`. Interactive windows do not fetch automatically.
- On a host without a persistent disk keep `RCONSOLE_BACKUP_URL`, `_TOKEN` and `_PASSPHRASE` as environment
  variables so a blank instance can find the repo; settings typed into the dashboard live on the disk.

## 1.4.3 — 2026-11-10

### Added
- **Music in the 📁 file browser.** Clicking an audio file (`mp3 wav ogg oga opus m4a aac flac weba`) opens it in the
  same viewer as photos and videos, with the browser's audio player (play/pause, seeking, volume) under the song's
  name. ‹ › (or ←/→, swipe) now move through the folder's photos, videos **and** songs; the arrow keys are left to the
  player so they seek. Closing the viewer stops the sound. Nothing autoplays. A format the browser can't play shows a
  message and a download button.
- `/api/media` serves these audio types too: Range requests (so songs seek), `Content-Disposition: inline`, and the
  same sandboxing `Content-Security-Policy`. Other types are still refused with 415.

### Changed
- Tests: the audio endpoint (types, Range, headers), the client/server extension lists staying in sync, and the viewer
  playing and skipping songs (`tests/test_media_shell.py`, `tests/js/ui_check.js`).

## 1.4.2 — 2026-11-10

### Added
- **`shell`** (admins only): opens an interactive window on the **host** shell, like `vm shell` does for a VM. It always
  targets the host, ignores the tab's current system, needs no `sudo`, and refuses normal users (also when
  `RCONSOLE_ALLOW_USER_HOST` is on). The launch is authorized again when the terminal starts.
- **Photos and videos in the 📁 file browser.** Clicking an image (`png jpg jpeg gif webp bmp ico avif svg`) shows it;
  clicking a video (`mp4 m4v webm ogv mov`) plays it in a player. Previous / next (buttons, ←/→, swipe) move through the
  folder's media, ⬇ downloads, Esc closes. New `/api/media` endpoint: login required, same path confinement as the rest
  of the file browser, whitelisted types only (others get 415), Range requests so videos seek, and a sandboxing
  `Content-Security-Policy` so an SVG can never run scripts. Unplayable codecs get a message and a download button.
- `tests/test_media_shell.py`.

### Changed
- `help` lists `shell`; COMMANDS.md, FEATURES.md, README.md and structure.md describe the new command and the viewer.

### Security
- `/api/media` serves only a fixed list of image and video types with `Content-Security-Policy: sandbox` and no
  script source, so even an SVG opened directly cannot run code with the console's session.

## 1.4.1 — 2026-11-08

### Added
- **Arch Linux as a system** (`vm install arch`, alias `archlinux`; also in `vm install all` and `vm list`). It is a
  rolling release, so there is exactly one release (`arch`). The root filesystem comes from the linuxcontainers mirrors
  (amd64 and arm64) and is verified against the published SHA-256, like Debian.
- Everything the other systems have works on Arch: `vm shell/run/use/status/doctor/reset/remove`, per-user `/root`,
  `neofetch`/`fetch` (with an Arch logo and the `pacman` package count), `vm setup <profile>` for `tools`, `build`,
  `python`, `node`, `rust`, `db`, `all`, `docker` and `udocker` (Arch package names; the real Docker client comes
  from Docker's static build because Arch has no client-only package), `vm update` (a full `pacman -Syu` with the
  usual lock, snapshot, verify and rollback) and the dependency backup/restore (`pacman -Qqen` is recorded and
  reinstalled after a restore).
- pacman works under proot out of the box: the space check, the download user and the sandbox are switched off (a
  fake root has no real mounts or users), signature checking stays **on**, systemd/udev hooks that cannot run in a VM
  are turned into no-ops, a mirror is written if none is active, and the first `pacman -S` creates the signing keys
  by itself (`/usr/local/bin/pacman` wrapper, the real one stays at `/usr/bin/pacman`).
- `tests/test_arch.py`.

### Fixed
- Arch: `pacman-key` failed with `/dev/fd/63: No such file or directory` on hosts where a VM has no PID namespace of
  its own (bash process substitution needs `/dev/fd` -> `/proc/self/fd`, which the restricted `/proc` lacks). The host
  now creates the signing keys itself, with a fixed command, at `vm install arch` and on `vm update arch` (which also
  repairs a half-made keyring). Inside the VM, `pacman` says to run `vm update arch` instead of printing errors.

### Changed
- `vm list` wraps its heading lines to the screen width (the longer Arch line overflowed a 34-column phone).

### Removed
- A Bengali-script alias for Kali (code, docs, tests and wiki). `kali`, `kali-linux` and `kalilinux` still work.

### Notes
- Arch is not tested in a real VM yet: the rootfs download is not reachable from the build sandbox. Everything else is
  covered by tests with faked mirrors.

## 1.4.0 — 2026-11-06

### Added
- **Admin dashboard** at `/dashboard` (admins only). One page to watch the whole instance, live (refreshes every 5 s):
  - *Overview*: CPU, memory, disk and network (container-aware: cgroup limits, so it shows what your plan allows),
    load, process count, users online, running terminals / jobs / services, uptime, **alerts** (CPU or memory
    pegged, disk nearly full, a service stuck in crash backoff, a failed system, backups unconfigured or failing, the
    factory `ark` password still in use) and one hour of history as graphs (5 / 15 / 60 min).
  - *Processes*: every service (restart, stop, start, remove, logs), every job (output, kill), every open terminal
    (close) and the busiest host processes with CPU %, memory and which user / job / terminal they belong to.
  - *Users*: who is online and when they were last seen, per-user terminals, jobs, services, apps and systems;
    **create users, promote and demote admins, reset passwords, stop everything a user runs, delete users** — the web
    counterpart of `sudo muser`, `auser`, `nauser`, `cpass` and `ruser` (they share the same code).
  - *Systems*: every user's Linux systems with state and per-system process list (stop a process), and disk usage by
    area (each system, backups, logs ...), measured in the background.
  - *Apps*: exposed ports with a live "is anything listening?" check, and hosted apps.
  - *Activity*: an **audit trail** of logins (also failed and locked-out ones), logouts, and every account or process
    change made from the dashboard or with `sudo` commands. Kept in memory and in `logs/audit.jsonl` (rotated at 1 MB).
  - *Health*: server facts, backups (with a "Back up now" button), keep-alive and update status.
- **Logout button** next to the theme and system buttons (in the ⚙ menu on phones). It does exactly what the
  `logout` command does (`POST /api/logout`): ends the login, keeps your terminals and data.
- **Dashboard link in the ⚙ menu**, rendered only for admins. The ⚙ button now also shows on wide screens for admins.
- `RCONSOLE_METRICS_INTERVAL` (default 5): seconds between dashboard samples.
- `tests/test_dashboard.py` (access control, every section, every action, audit trail, logout) and jsdom checks
  `tests/js/dashboard_check.js` plus new menu / logout checks in `tests/js/ui_check.js`.

### Design
- Dashboard: cards with a status-coloured top edge and a **trend line** under each meter, graphs with dashed
  gridlines and a **hover / touch readout** of the nearest sample, status pills, alert banners with icons, a pulsing
  live indicator, a pill-style tab bar, focus rings and reduced-motion support. Colours come from the console theme
  variables, so all 17 themes work.
- Dashboard on phones: a **bottom tab bar** with icons, two-column meter cards, every table turns into one labelled
  card per row, dialogs open as bottom sheets, and tap targets are at least 36 px.
- Logout button with a power icon that turns red on hover; in the ⚙ menu it is a full-width outlined button. The
  Dashboard link in the menu is now a highlighted row with an icon, a one-line description and an arrow.

### Changed
- `sudo auser`, `nauser`, `muser`, `cpass` and `ruser` now also write to the audit trail. `ruser` shares its
  implementation with the dashboard (`cmd_users.remove_user`).
- Non-admins get a plain 404 for `/dashboard` and 403 for its API; the page link is never sent to them.
- The dashboard refuses to demote, delete or stop *yourself* (use `sudo nauser` / `ruser`); the last admin was
  already protected.

## 1.3.11 — 2026-11-05

### Added
- Tests for the `journalctl`, `systemd-hwdb` and `udevadm` shims (`JournalctlShimTests`, `HwdbShimTests`).

### Fixed
- **`Setting up systemd` printed `/proc/ is not mounted` and `Failed to update catalog` in Debian, Ubuntu and Kali
  VMs.** systemd's install script runs `journalctl --update-catalog`, which has nothing to do in a VM (no journal, no
  real `/proc` mount). Debian-family VMs now get a `journalctl` shim in `/usr/local/bin` that skips just that call;
  every other `journalctl` command runs the real binary. Existing VMs get it on their next launch.
- **`Setting up udev` printed `Failed to write database /usr/lib/udev/hwdb.bin: Function not implemented`.** The
  hardware database cannot be written under proot and a VM has no hardware to describe. Debian-family VMs now get
  `systemd-hwdb` and `udevadm` shims that skip only `update` / `hwdb --update`; every other call runs the real tool.

## 1.3.10 — 2026-11-05

### Added
- Tests for the `ln` shim, the `/proc` whitelist and the games `PATH` (`KaliLoginNoiseTests`).

### Changed
- **VMs start in `/home`** (new tabs, the interactive window, `vm run`, services without `--cwd`, and the fallback when a
  directory is missing). The host shell is unchanged (`/home/rconsole`), and `$HOME` and `cd ~` inside a VM are still
  `/root`. `/home` is created in VMs that lack it.

### Fixed
- **Kali VM printed errors on start and after every command** (`ln: failed to create symbolic link '/dev/fd': Permission
  denied`, same for `/dev/stdin`, `/dev/stdout`, `/dev/stderr`, and `bash: /proc/sys/kernel/random/uuid: No such file
  or directory`, same for `boot_id`). Kali's login scripts try to re-create the standard `/dev` links (the host's
  `/dev` is read-only here and already has them) and read two kernel files that the restricted `/proc` did not expose.
  VMs now get a small `ln` shim in `/usr/local/bin` that skips those four links when they already exist, and the
  restricted `/proc` now includes `sys/kernel/random/uuid` and `boot_id` (harmless, random values). Existing VMs get
  the shim on their next launch.
- **Programs in `/usr/games` were "command not found" on Debian, Ubuntu and Kali** (`apt install sl` then `sl`).
  Debian's `/etc/profile` resets root's `PATH` without `/usr/games` and `/usr/local/games`; Alpine installs to
  `/usr/bin`, which is why it was unaffected. Both directories are now always on `PATH` (line mode, login shells and
  scripts).

## 1.3.9 — 2026-11-05

### Fixed
- **`RCONSOLE_BACKUP_TOKEN` and `RCONSOLE_BACKUP_PASSPHRASE` reached host child processes.** The docs said server
  secrets never reach user commands, hosted apps or services, but only four secrets were stripped. Both are now removed
  from the environment of every command, terminal, job, service and hosted app on the host shell (VMs never inherited
  the server environment). Backups are unaffected: the backup engine reads them itself.
- **Documentation contradicted the code and itself.** README still described the shared PID namespace removed in
  1.3.8; DEPLOY said the free Render blueprint has a 5 GB disk (only `render.paid.yaml` does); "never sleeps",
  "as many VMs as you like", "services survive redeploys" and "open terminals reconnect" promised more than the
  implementation does; the architecture diagram said Alpine only; `RCONSOLE_VM_ROOTFS_URL` was documented as an
  Alpine-only default; the README listed Python 3.12 as passing though 3.14 is required; the shutdown backup was
  documented as 25 s (it waits about 22 s); Koyeb was listed as a free option for new users; the settings tables
  omitted `RCONSOLE_VM_PIDNS`, `RCONSOLE_RESTORE_DEPS`, `RCONSOLE_UPDATE_API`, `RCONSOLE_LOG_LEVEL`,
  `RCONSOLE_DOMAIN`, `RCONSOLE_VERSION` and the Docker-shim variables, and gave wrong defaults for
  `RCONSOLE_TRUST_PROXY`, `RCONSOLE_COOKIE_SECURE` and `RCONSOLE_USER_VM_PROC`.

### Added
- **Documentation website** (GitHub Pages, <https://salehin-07.github.io/rconsole-ark/>) built from the repository's
  own Markdown by `scripts/build_docs.py`: quick start, guides, command reference, search, dark mode, mobile layout.
  New pages: backups and restore, updating and rollback, configuration, security model, architecture, compatibility.
- `SECURITY.md` (how to report a vulnerability).
- **One authoritative environment-variable list** (`scripts/envvars.py`); the tables in README, FEATURES and the site
  are generated from it, and tests fail when the code, the list or any document disagree.
- Documentation tests for cross-document facts: version, Python version, Render blueprints, backup limits, release
  asset names, per-user limits, secret stripping, broken links.

### Notes
- No restart-sensitive behaviour changed apart from the secret stripping. Host-shell scripts that read
  `RCONSOLE_BACKUP_TOKEN` or `RCONSOLE_BACKUP_PASSPHRASE` from the environment must now get them another way.
- Enable the site once: repository **Settings → Pages → Source: GitHub Actions**.

## 1.3.8 — 2026-11-04

### Fixed
- **VMs shared one PID space.** Every VM of every user ran in the server's PID namespace: an admin's VM listed
  everyone's processes (the server, other users' VMs) and `kill` (even `kill -9 -1`) reached them all. Each VM now
  gets **its own PID namespace** (`unshare --user --pid`, new `pidns.py`, init in `pidns_init.py`): inside a VM
  `ps`, `top`, `kill` and `/proc` show only that VM's processes, with PIDs starting at 1, and `kill -9 -1` only
  reaches that VM. All commands of one VM (terminals, jobs, services, hosted apps) share its namespace, so a
  service started in one terminal is visible from another. The namespace's init reaps zombies and exits when the
  server dies, so nothing is orphaned.
- On a host that forbids user namespaces rconsole still works, without isolation: it says so in `vm doctor`
  (`pid ns:` line), and **admins' VMs no longer get the host's whole `/proc`** (everyone gets only the harmless
  system files, as normal users already did). Use `vm ps` / `vm kill` there. `RCONSOLE_VM_PIDNS=off` restores the
  old behaviour, `on` is the same as `auto` but documents intent.
- **A restore could start services on a half-built VM.** After a redeploy a VM was marked ready as soon as its system
  was reinstalled, so a service could start before its `vm setup` profiles were back and crash-loop. A VM is now
  **locked in a `restoring` state** (set before the supervisor's first pass) until its system, setups **and
  packages** are back; its services wait, then start by themselves.

### Added
- **Dependency manifest per VM** (`deps.json`, part of every backup, new `vmdeps.py`): before each backup rconsole
  records what is installed in each VM — manually installed system packages (`apk` world / `apt-mark showmanual`),
  `pip` packages of the system Python, global `npm` packages, **every Python virtualenv under `/root` with its
  packages**, and every **Node project** that had a `node_modules` (with its lockfile type). `node_modules` and
  virtualenvs are not in backups, so this list is what brings them back. It is refreshed only when something
  changed (directory mtimes), never while a VM is being restored, and a partial restore never makes it forget
  what could not be reinstalled.
- **Full restore:** after a redeploy each VM is rebuilt, its profiles re-applied, then everything in its manifest
  reinstalled (`apk add`/`apt-get install`, `pip install -r`, `npm install -g`, venvs recreated, `npm ci` / `yarn` /
  `pnpm install` in projects). Failures are per item, logged, and shown by `vm deps`. `RCONSOLE_RESTORE_DEPS=0` skips it.
- `vm ps [name]`, `vm kill <pid> [name] [--9]`, `vm deps [name]` (`capture` / `restore` run it now).
- `vm doctor` and `vm status` show the PID-namespace mode and the `restoring` state.
- Tests: PID isolation between VMs and users, `kill -1` containment, the no-namespace fallback, manifest
  parsing/merge/restore script, and "services wait for a full restore".

### Notes
- The Docker image now installs `util-linux` explicitly (`unshare`, `nsenter`). Docker's default seccomp profile
  blocks user namespaces: on plain Docker add `--security-opt seccomp=unconfined` (or a profile allowing
  `unshare`/`setns`) to get isolation; `vm doctor` tells you which mode you are in. Not verified on Render.
- Not captured: files outside `/root` (`/etc`, `/opt`, `/usr/local`), custom apt repositories, and **host-shell**
  packages (admin host mode). Keep projects under `/root`.

## 1.3.7 — 2026-11-03

### Added
- `RCONSOLE_HOST_HOME` (default `/home/rconsole`): where the host shell starts.
- `tests/test_cwd.py`: default directories, ending a terminal keeps the tab, and a real host shell's directory
  carried back on `exit`.

### Changed
- **Default directories:** the host shell now starts in `/home/rconsole`, a VM in `/root`. In the Docker image
  `/home/rconsole` is linked to the persistent workspace (`<data>/workspace`) by the entrypoint, so what you keep
  there is still part of every backup; where `/home/rconsole` does not exist or is not writable (a plain
  install), the host falls back to `<data>/workspace` as before. `RCONSOLE_HOST_HOME` overrides the path.
  **This needs a redeploy / container restart** (the entrypoint runs at start).
- **File manager:** the always-visible ☑ button next to the new file / folder buttons and the **All** button in the
  selection bar are gone. A **select-all checkbox** now appears at the start of the selection bar once at least one
  item is selected (empty, or ticked when everything is selected; clicking it selects all / none), like other file managers. Ctrl/Cmd+A still works.
- The login logo is smaller (96 px, was 132 px).
- The app is called **Rconsole** in the PWA manifest (installed app name), the home-screen title, the page titles
  and the README.

### Fixed
- **The prompt in a VM's interactive window** no longer shows the server's long host id and a bare `#`. It reads
  `<system>@root:<dir>#` (`ubuntu@root:~#`, `alpine@root:/etc#`), coloured in bash. It comes from a managed
  `~/.rconsole_prompt` that `.bashrc` / `.profile` load (existing VMs get it on their next launch; the old
  per-VM `PS1=` line is retired).
- **Returning from an interactive window no longer resets the directory.** Ending a terminal session used to delete
  the tab on the server, so the next command ran in a new tab in the default directory (and the tab's history was
  lost). The tab is kept now. On the host the directory the shell ended in is carried back too (`cd` inside
  `bash`, then `exit`); inside a VM the console returns to the directory the window was opened from.

## 1.3.6 — 2026-11-02

### Added
- **Select, compress, extract and Properties in the 📁 file manager**, working like a desktop file manager:
  - **Selecting.** Click the blank space of a row to select it (the name still opens the file or folder);
    Ctrl/Cmd+click toggles, Shift+click selects a range, **dragging a rectangle** selects every row it touches
    (Ctrl/Shift+drag adds; it auto-scrolls near the edges), double-click opens. On **phones and tablets** a
    **long-press** selects a row and dragging without lifting sweeps over more rows; after that a tap toggles rows
    and tapping a name selects instead of opening, so nothing opens by accident. A plain tap on blank space does
    nothing while nothing is selected, so scrolling never selects. **Select all** (the ☑ button, or Ctrl/Cmd+A),
    Esc clears the selection (a second Esc closes the browser), and the Delete key deletes it.
  - **A selection bar** with the item count and total size and: **All**, **Compress**, **Extract** (only when
    every selected item is an archive), **Properties** (**only when exactly one item is selected**), **Delete**
    (one confirmation for the whole selection) and ✕.
  - **Compress** to **zip, tar, tar.gz, tar.bz2, tar.xz**, tar.zst (Python 3.14+), **7z**, RAR and the one-file
    **gz, bz2, xz, zst**. Only formats that work on the server are offered; one-file formats are greyed out unless
    exactly one plain file is selected; the default name follows the selection; an existing archive is never
    overwritten (`name (2).zip`). Symlinks are stored as links, never followed.
  - **Extract** zip (also jar, war, ear, apk, whl, egg), tar, tar.gz/bz2/xz, gz, bz2, xz, zst and, through `bsdtar`,
    **7z, RAR (RAR3 and RAR5), CAB, ISO, CPIO, DEB, RPM, LZH, XAR**. *Extract to a new folder* (an archive with
    exactly one top folder becomes that folder, otherwise a folder named after the archive) or *Extract here*
    (never overwrites; skipped entries are counted).
  - **Properties**: type, location, size (folders counted without following links), size on disk, modified /
    accessed / changed, permissions (`-rw-r--r--` and octal), owner and group, link target, MIME type and, for zip
    and tar archives, the number of entries and their unpacked size.
  - Compress and extract run as **background jobs** with a progress bar and a **Cancel** button (temp files are
    removed); one job per user at a time. New endpoints: `GET /api/props`, `POST /api/archive`,
    `GET /api/archive/<id>`, `POST /api/archive/<id>/cancel`, and the `delete_many` action of `/api/fs`.
- `RCONSOLE_MAX_EXTRACT_MB` (default 2048): the most an archive may expand to when extracted (zip-bomb guard).
- `fileops.py` (the engine, standard library only) and `static/files-core.js` (the selection logic, DOM-free), with
  tests: `tests/test_fileops.py` (46), `tests/test_fileman_api.py`, `tests/js/files_check.js` (15) and a larger
  `tests/js/ui_check.js` that drives the real handlers (click, ctrl/shift, rectangle, long-press, dialogs).
- The Docker image now installs `libarchive-tools` (`bsdtar`), which gives 7z creation and 7z / RAR / CAB / ISO
  extraction. **This is a Dockerfile change, so it needs a redeploy**; the self-updater does not install packages.
  Without `bsdtar` those formats are simply not offered (zip, tar and gz/bz2/xz always work).

### Changed
- **New logo everywhere**: favicon, home-screen / PWA icons (including an Android *maskable* icon), the iOS
  touch icon, the login page (it showed ASCII art) and the README. `static/icon.svg` is gone.
- The editor's font-size buttons moved to the **top bar next to Save and Close** and are now just **−** and **+**
  (the size is in their tooltip; it is still remembered and still 16 px minimum on iOS).
- In a file row, the name now only takes the room it needs; the free space to its right is the click target for
  selecting.

### Safety
- **Extraction cannot escape the folder it is given.** Every member is created relative to a directory file
  descriptor with `O_NOFOLLOW`, so the classic *"symlink, then a file below the symlink"* archive writes nothing
  outside. `..`, absolute and Windows drive-letter names are refused; devices, FIFOs and hard links are skipped;
  setuid bits are dropped; files are never overwritten; the expanded size, the entry count (200,000) and the free
  disk space are all checked while writing (zip and gzip bombs stop early). All of it is tested with crafted archives.
- **Confined (VM) users only get `bsdtar` for the external formats**, because it refuses to write through symlinks
  by default; 7-Zip, `unrar`, `unar` and `rar` are used only for the host admin. 7z / RAR creation is refused for
  trees that contain symlinks, since those tools may follow them out of the folder.
- Archives are written to a hidden temp file and renamed into place, so an interrupted job never leaves a
  half-written archive.

### Fixed
- `test_download_and_upload_are_confined_to_the_vm` sat inside the `if __name__ == "__main__":` block of
  `tests/test_app.py`, so it **never ran** under test discovery. It now does (it needs proot, so it is skipped
  where proot is missing, exactly like its neighbours).

### Known limits
- **RAR files cannot be created without WinRAR's proprietary `rar` tool**, so *RAR* only appears in the Compress
  list for an admin who installed `rar`. Extraction works (via `bsdtar`).
- Password-protected archives are not supported (the job says so).
- There is no right-click menu, copy / cut / paste or drag-and-drop of files between folders yet.
- Folder sizes in Properties stop counting after 3 seconds or 500,000 entries and say so.
- Zstandard (`tar.zst`, `.zst`) needs Python 3.14 (the Docker image and CI have it).
- Touch behaviour was tested with simulated touch events (jsdom), not on a real phone. The long-press drag relies on
  the browser letting the page cancel scrolling once the long-press fired, which Chrome and Safari allow.

## 1.3.5 — 2026-11-01

### Added
- **A much smarter file editor** (`edit`, and files opened from the 📁 browser). It now behaves like a small code
  editor instead of a plain text box:
  - **Auto-indent**: Enter keeps the current indentation and adds one level after `{ [ (`, after `:` (Python,
    YAML, Makefile), after `then` / `do` / `else` (shell) and after an opening HTML/XML tag. Enter between a pair
    (`{|}`, `(|)`, `<div>|</div>`) opens an indented block with the closer on its own line. Python dedents after
    `return` / `pass` / `break` / `continue` / `raise`. Markdown lists continue (`-`, `*`, `1.`, `- [ ]`) and an
    empty item ends the list; `/** … */` comments continue with ` * `.
  - **Tabs or spaces, detected per file**: the file's own indentation is detected when it opens (tabs, 2 or 4
    spaces; otherwise a language default: tabs for Go and Makefiles, 2 spaces for JS/TS/JSON/YAML/HTML/CSS and
    friends, 4 for the rest). Tab inserts up to the next tab stop, Shift+Tab outdents, Tab/Shift+Tab on a selection
    (de)indents every line, and Backspace inside the indentation removes a whole level. The status bar shows the
    current style; tap it to cycle 2 spaces → 4 spaces → tabs.
  - **Auto-closing brackets and quotes**: `(` `[` `{` `"` `'` and the backtick are closed as you type, typing the
    closer steps over it, Backspace between a pair removes both, and typing one around a selection wraps it (`*`,
    `_`, `~` too in Markdown). Quotes are not paired after a word character (so `don't` works), Python `f"…"` /
    `r'…'` prefixes and `"""docstrings"""` are understood, apostrophes are not paired in prose/Rust/Lisp-style
    languages, a closer typed on a blank line steps back one level, and `<div>` in HTML/XML adds `</div>` (not for
    void tags such as `<br>`).
  - **Editor shortcuts**: Ctrl/Cmd+`/` toggle comment (~60 languages, block comments for HTML/CSS/Markdown),
    Ctrl/Cmd+`]` / `[` indent / outdent, Alt+↑/↓ move line(s), Alt+Shift+↑/↓ copy line(s), Ctrl/Cmd+Shift+K delete
    line, Ctrl/Cmd+Enter (+Shift) insert line below (above), Ctrl/Cmd+L select line, Ctrl/Cmd+J join lines, smart
    Home (first non-blank ↔ column 0), Ctrl/Cmd+G go to line.
  - **Find and replace** (Ctrl/Cmd+F, Ctrl/Cmd+H, the *Find* button, F3): match case, whole word, regular
    expressions (with `$1` in the replacement), next/previous with wrap-around, a "3 of 12" counter, Replace and
    Replace All. Esc closes the find bar first.
  - **Font size**: **A−** / **A+** in the editor's status bar (9–32 px, 16–32 px on iPhone/iPad where smaller text
    would make iOS zoom the page). The choice is remembered in the browser.
  - **Status bar**: line and column (tap to go to a line), selection size, line count, indentation style. The
    current line is highlighted, and closing the tab with unsaved changes now asks first.
  - **Symbol bar on touch devices**: Tab, outdent, undo, redo, Find, comment toggle and the symbols that are hard to
    reach on a phone keyboard (brackets, quotes, `;` `:` `=` `/` `\` `|` `&` `_` `-` `#` `$` `%` and more). They go
    through the same auto-close logic as typing.
- `static/editor-core.js`: the editor's text logic as a small DOM-free module, with its own tests
  (`tests/js/editor_check.js`, 76 checks) plus end-to-end checks of the real handlers in `tests/js/ui_check.js`.

### Changed
- Edits made by the editor go through the browser's own editing command, so **Ctrl+Z / Ctrl+Y keep working**
  after auto-indent, auto-close, comment toggles and line moves (the old Tab handler overwrote the text and
  wiped the undo history).
- Opening a file puts the cursor at the top-left (it used to be at the end while the view showed the top).
- Editor text, line numbers and highlighting share one font-size setting instead of three fixed values.

### Known limits
- Typing a closer always steps over an identical closer that is already next to the cursor (it does not track
  which ones it inserted itself), there is no multi-cursor and no word wrap, and tab characters are drawn 4 wide.
- Auto-close and auto-indent hook the browser's `beforeinput` event. Browsers do not allow cancelling it during
  IME composition, so on keyboards that compose words (some Android predictive keyboards) a few of the smart
  behaviours may not trigger; plain typing, Tab, the symbol bar and all shortcuts are unaffected.
- A few browsers reserve some shortcuts (e.g. Ctrl+L, Ctrl+J, Ctrl+Shift+K); the same actions are reachable
  with the other keys or, on touch devices, the symbol bar.

## 1.3.4 — 2026-11-01

### Added
- After an Alpine release walk the VM now **records which release it is** (`/etc/alpine-release`,
  `/etc/os-release`), so `vm status`, neofetch and `cat /etc/os-release` show the new release.
- An extra `apk upgrade` pass and a "nothing left to upgrade" check at the end of the walk.

### Fixed
- **`vm update` on Alpine rolled a *successful* release walk back.** All steps ran and the packages were upgraded
  (3.13 → 3.24 in a real VM), but the final check read `/etc/alpine-release`, which in an Alpine rootfs belongs
  to no package, so `apk` never changes it and it still said 3.13.12: "expected Alpine 3.24 but found 3.13.12",
  and the safety net restored the old system. The check is now based on facts that are really true afterwards:
  (1) every repository line points at the target release, (2) `apk upgrade` has nothing left to do (one extra
  pass is tried first; leftovers fail the update and roll it back), and only then (3) the VM is told which
  release it is: `/etc/alpine-release` and `/etc/os-release` (so `vm status`, neofetch and `cat /etc/os-release`
  show the new release) are written inside the VM, following symlinks there. A final "programs still start"
  check closes the update.
- The test double for `apk` now behaves like the real one (it no longer rewrites `/etc/alpine-release` itself),
  which is why the old tests could not see this. New tests: repositories left on another release, packages left
  behind, the identify script run for real against a regular file and a symlinked `os-release`, and the real-proot
  walk using a fake `apk` that never touches the release file.

## 1.3.3 — 2026-11-01

### Added
- **`vm update --stay`**: update the packages only and keep the current release (on any system).
- `vm install alpine:<major.minor.patch>`: exact Alpine releases such as `alpine:3.23.5` (see Fixed).

### Fixed
- **`vm install alpine:3.23.5` / `alpine:3.24.1` failed.** An exact Alpine point release was turned into a branch
  called `v3.23.5`, which does not exist. Exact releases now resolve to their branch's folder and are verified
  against the published `.sha256`. A release that really does not exist says so and suggests `alpine:3.23`.
- **Wrong Alpine numbers now get a useful answer.** Alpine releases are `3.x`; typing `alpine:1.24.1` or `1.22`
  used to say "try `alpine:1.24`" or a raw "not found: <url>". It now says there is no Alpine 1.x, shows the
  valid forms (`alpine:3.24`, `alpine:3.23.5`, `alpine`, `alpine:edge`) and suggests the likely intent (`3.24.1`).
- **`vm install alpine 3.23.5`** (a space instead of a colon) now means Alpine 3.23.5 instead of "unknown system
  '3.23.5'".

### Changed
- **`vm update` now moves an Alpine VM to the latest Alpine release** (e.g. 3.12 → 3.24.3), not just to the newest
  packages of its current release. It walks one release at a time (each release ships the signing keys of the next),
  inside the same lock + snapshot + verify + rollback protection: every step is checked (package database, programs
  still start) and the final release is confirmed. Any failing step, timeout or shutdown restores the original
  system, repositories included. The VM's metadata (`release`, label) follows; a VM installed as plain `alpine`
  keeps following "latest".
- Edge systems and customised repository lists (e.g. `@testing`) are never rewritten: they get packages only and the message says why. If the latest
  release cannot be looked up (no network) the update is refused rather than guessed.
- The start message now says exactly what will happen ("from Alpine 3.12.12 to 3.24.3: 12 release steps"), and for
  Debian, Ubuntu and Kali that the release is kept.
- Tests: the planner, the hop script, the whole walk, a failing/never-starting/wrong-version step, `--stay`,
  customised repositories, and (real proot) a complete walk and a rollback with a fake `apk`.

### Not included
- Release upgrades for Debian, Ubuntu and Kali are not supported in place (Debian needs `full-upgrade` and
  source rewrites, Ubuntu needs `do-release-upgrade`, Kali is rolling). Install the newer release next to the old
  one: `vm install debian:<codename>`, `vm install ubuntu:26.04`.

## 1.3.2 — 2026-11-01

### Added
- **`vm update [name]`: update a VM to the latest packages of its release, safely.** The new module `vmupdate.py`:
  1. **locks** the VM (nothing can start in it: commands, terminals, files, services, `vm run/shell/setup/doctor`
     and `vm remove/reset/install` all answer "being updated") and stops what ran in it;
  2. health-checks the package database (a VM that is already broken is not touched);
  3. refreshes the package lists and counts what is new (nothing new: says so, changes nothing);
  4. takes a **snapshot** of the system files: hard links for the big files (almost no extra disk), real copies
     of `/etc` and the dpkg/apk databases that packages edit in place; needs ~200 MB free and refuses otherwise;
  5. upgrades with no questions and existing config files kept (`apt-get upgrade`, `full-upgrade` on Kali,
     `apk upgrade`; it never removes packages);
  6. **verifies**: programs still start and the package database is consistent;
  7. on success drops the snapshot; on *any* problem (failed command, 1 h timeout, the server shutting down,
     even a crash) **puts the snapshot back**, so the VM is exactly as before. A crash is rolled back by itself at
     the next start, and the VM stays locked until then.
  `/root` is never touched and the update runs without the user's own environment variables.
- **Who and what:** admins must be in the host shell (`vm mode host`). A normal user with a single system has
  everything they run stopped meanwhile (it all lives in it; services restart by themselves afterwards) and may
  omit the name. With several systems only the updating one is locked and stopped, the others keep working, and
  the name is required (a picker offers them). Running terminals/jobs ask for `--yes` first. `vm status`
  shows progress and the last result, `vm update <name> --log` the last run's output.
- Services whose VM is installing or updating now wait quietly (no restart storm) and start when it is usable.
- `tests/test_vmupdate.py` (fake package manager on real files: snapshot, rollback, lock, rules, recovery,
  shutdown) and `tests/test_vmupdate_e2e.py` (a real proot VM with a fake apt-get: success, failure, broken
  database, timeout, lock, environment).

### Changed
- Server shutdown (reboot, self-update, SIGTERM) interrupts a running VM update and rolls it back *before* the
  final backup. Renaming or deleting an account, and `vm remove/reset`, wait while its VM is updating.
- Jobs and terminals remember which VM they run in (needed to stop exactly the right ones).

### Not included
- `vm update` keeps the release (trixie stays trixie). Moving to a newer release is a fresh install next to it,
  e.g. `vm install ubuntu:26.04`.

## 1.3.1 — 2026-10-31

### Added
- **`serve.py`, a launcher with a gunicorn fallback.** `uv run python serve.py` starts gunicorn
  (`gunicorn -c gunicorn.conf.py app:app`) where it works, and otherwise serves the same app with a built-in
  threaded server, so testing on a Windows device no longer fails with a missing gunicorn. The fallback is one
  process, serves the terminal websockets, and on Ctrl+C / Ctrl+Break / SIGTERM runs the same orderly shutdown
  (pause the supervisor, stop children, final backup). `RCONSOLE_SERVER=gunicorn|builtin` forces a server and
  `RCONSOLE_HOST` sets the built-in server's bind address.
- `tests/test_serve.py`: server choice, the gunicorn command, and the fallback (requests answered, shutdown run).

### Changed
- gunicorn is no longer installed on Windows (`sys_platform != 'win32'` in `pyproject.toml`, `uv.lock`,
  `requirements.txt`), because it cannot run there.
- README, FEATURES.md, DEPLOY.md and structure.md describe `serve.py`. Docker, systemd and Render are unchanged:
  they still run gunicorn directly.

## 1.3.0 — 2026-10-31

### Added
- **`rconsole update`**: checks GitHub for a newer release and updates the whole program to it, safely. `--check`
  only reports (everyone), `--yes` skips the question, `--rollback` returns to the previous version, `--force` also
  allows a git checkout or reinstalling the same / a rolled-back version. Admins install; no `sudo` prefix needed.
  - **The console is locked while it runs.** Every request except `/healthz`, static files and the status endpoint
    gets `503` (header `X-Rconsole-Updating`): no command can run, no terminal, file operation, login or hosted app can
    be used, in any tab. Open tabs show a progress screen and reload when it is over (`/api/update/status`).
  - **Safe by construction:** the release's SHA-256 is checked against its `SHA256SUMS` (no checksum, no update); the
    archive is unpacked strictly (no links, `..`, absolute paths; size limits); the new tree must have the right version,
    compile and **import in a separate process** with a throw-away data directory *before* anything is stopped or
    replaced. Failure up to that point changes nothing and stops nothing.
  - **Data stays intact:** only program files are replaced (per file, atomically), after a rollback copy of each is
    saved; `data/`, `.venv`, `.git`, `.env` are never touched, and only files a previous release installed are ever
    removed. Services, jobs and terminals are stopped and a final backup is taken first; then rconsole restarts in
    place and services start again.
  - **Changed Python dependencies** are installed into `<data>/update/site-<version>`, never into the system.
  - **Rollback and boot safety:** `rconsole update --rollback`, `python updater.py rollback` (works with a dead
    server), and an automatic rollback when a new version keeps failing to start (it must stay up ~25 s to count as
    healthy).
  - **Survives container re-creation:** the verified release is kept in `<data>/update/releases`, is part of the
    encrypted backups, and is re-applied at boot (`docker-entrypoint.sh` → `updater.py sync`, or after a restore on a
    blank disk) when the image was rebuilt from older code.
  - `RCONSOLE_UPDATE_REPO` (use your fork) and `RCONSOLE_UPDATE_TOKEN` (private repo / rate limit; never passed to user
    commands) settings.
- **`FEATURES.md`**: documents every feature, area by area.
- `rconsole version`: running version, install directory, last update result, rollback availability.

### Changed
- README, COMMANDS.md, DEPLOY.md, FREE_HOSTING.md and structure.md describe the update; a test now keeps the README
  version, FEATURES.md and the command reference in step with the code.

## 1.2.4 — 2026-10-30

### Added
- **`docker run` now works, without a daemon.** A `docker` command (a shim over udocker) is installed in the image and
  by `vm setup docker` / `vm setup udocker`. It translates `run` (`-e -v -w -u --entrypoint --name --rm --env-file`),
  `pull`, `images`, `ps`, `rm`, `rmi`, `inspect`, `search`, `login`; a run container is removed afterwards unless
  named. On the host shell it uses proot (P1) and runs anything, including static images such as hello-world. Inside a
  VM it uses fakechroot (F1), because proot cannot run inside proot: normal programs work, static binaries cannot,
  and it says so. `-p`, `--restart` and similar are ignored with a warning; `-d`, `exec`, `logs`, `build`, `compose`
  and the like explain that they need a daemon. `DOCKER_HOST` plus a real client forwards everything to that engine.
- `vm setup udocker`: the same as `vm setup docker` without the real Docker client.

### Changed
- `vm setup docker` now installs udocker and the `docker`/`drun` commands as well as the real client (which moved to
  `/usr/local/lib/docker-real` when fetched as a static binary, so it never shadows the shim).
- `drun` is now just `docker run`, always local.
- On Alpine, `vm setup docker`/`udocker` also installs GNU `findutils` (busybox `find` makes udocker print "while
  modifying attributes of image layer" for every layer) and the shim warns if it finds only busybox `find`.

## 1.2.3 — 2026-10-30

### Added
- **`drun`**: run Docker images without a Docker daemon, in the host shell (`drun hello-world`). A Render service
  and every rconsole VM is an unprivileged container, so a daemon can never run there; `drun` wraps udocker
  (proot mode) instead. It handles images that ship no `/etc` or `/root` (hello-world), reuses one container per
  image, and refuses inside a VM (proot cannot nest). Suits command-line images, not `-d`, ports, compose or
  desktops. Installed in the Docker image (`udocker==1.3.17`).

### Changed
- The `vm setup docker` closing note now points at `drun` as the no-engine option.

## 1.2.2 — 2026-10-30

(There is no 1.2.1: its tag was withdrawn before release and cannot be reused; everything from it is here.)

### Added
- **File browser: download.** Every row has a ⬇ button. A file downloads as it is; a **folder downloads as a
  `.zip`** that streams while it is built (constant memory). Symlinks inside a folder are skipped and opened
  with `O_NOFOLLOW`, so a link can never pull in a file from outside the folder or the VM.
- **File browser: upload.** **⬆ Upload files** and **⬆ Upload folder** (keeps the folder's structure). One request
  per file with live progress, three at a time; existing files are replaced only after you confirm once. Names are
  validated (no `..`, absolute or empty parts), writes are atomic, and a symlink at the target is replaced rather
  than written through. Limit per file: `RCONSOLE_MAX_UPLOAD_MB` (default 64).
- **`vm setup docker`** — Docker CLI, compose and buildx, **client only** on every system (never the engine:
  no `dockerd`, containerd, runc or iptables, which cannot run under proot and would waste ~300 MB). Where a
  release has no `docker-cli` package, Docker's static client and the compose plugin are fetched instead. The
  script says why there is no daemon and shows how to use `DOCKER_HOST` with a remote engine.
- **`vm setup kali`** — Kali VMs only (refused anywhere else): the command-line Kali toolset
  (`kali-linux-headless`, no desktop) plus the basics it needs, with a smaller fallback (`kali-tools-top10`).

### Removed
- **`sudo serve`, `sudo gunicorn` and `sudo sprocess`.** `service add … --expose PORT:NAME` (keeps it running) and
  `expose` (publishes something you started) cover them; `service logs <name>` replaces `sprocess`. The unused
  `_static_host.py` and `_wsgi_host.py` helpers went with them. `kprocess` stays.

### Changed
- `vm setup` lists `docker` and `kali`; `vm setup all` still means tools, build, python, node, rust and db; it does not include `docker` or `kali`.

## 1.2.0 — 2026-10-21

rconsole now has a clear purpose: **free hosting for bots, websites and background workers, for one person or a
small team** — on free tiers such as Render's, from a phone. This release adds what that needs. See
[FREE_HOSTING.md](FREE_HOSTING.md).

### Added
- **`service`** — a process supervisor for bots, workers and servers: named commands that **start at boot,
  restart after crashes** (exponential backoff 2 s → 1 min), run on the host or inside a VM, keep logs, and can
  be exposed on the web (`--expose PORT:NAME`). Definitions persist and are backed up.
- **Encrypted backups and automatic restore** (`backup`): snapshots of users, secrets, settings, the workspace,
  services, exposures and every VM's `/root` go — encrypted (Fernet, key from `RCONSOLE_BACKUP_PASSPHRASE`) — to a
  private git repo or a folder, every 15 min when something changed and once at shutdown. A **fresh instance
  restores itself at boot** (before secrets are generated), **rebuilds your VMs** and **re-applies your `vm setup`
  toolchains**, and services start again. The git branch is replaced on each push, so it never grows.
- **Built-in keep-alive** (`keepalive`): pings the site's own public URL so free instances never go to sleep; also
  pings extra URLs. On by default on Render.
- **`reboot`** — restart rconsole in place (final backup, stop everything, reload) without redeploying; `--hard`
  to exit the process.
- **Installable app**: web manifest and icon, so the console can be added to a phone's home screen.
- `RCONSOLE_MAX_USERS` (default 10) keeps it a small-team tool; `RCONSOLE_DEFAULT_SYSTEM` picks the default VM
  system (e.g. `alpine` on 512 MB instances); `RCONSOLE_PUBLIC_URL`.
- `FREE_HOSTING.md` and a free-tier `render.yaml`.

### Changed
- Host-mode commands now start in a persistent **workspace** (`<data>/workspace`), which is part of every backup,
  instead of the application directory.
- `render.yaml` targets Render's **free** plan; the disk-backed variant is `render.paid.yaml`.
- Dependabot updates are grouped into one pull request per ecosystem.

### Fixed
- **Slow shutdown/reload**: an open browser connection held gunicorn's graceful shutdown for the full 30 s timeout
  (and the final backup only ran after that wait). Upstream keep-alive is now off, and shutdown work starts the
  moment SIGTERM arrives. Restarts now take well under a second.
- **Orphaned processes**: stopping or reloading the server left background jobs, services and hosted apps running,
  and an old worker's supervisor could restart them while it was exiting ("address already in use" for the new
  one). Shutdown now pauses the supervisor first, stops everything it started, then takes the final backup.

### Security
- Backups are encrypted by default and refuse to run without a passphrase; tokens, passphrases and URL
  credentials are scrubbed from every message; restore only writes inside the expected folders and never follows
  symlinks or paths outside them.

## 1.1.0 — 2026-10-20

The first release of rconsole as a complete, self-hostable Linux console: private Linux VMs for every user, a
hardened security model, a phone-friendly UI, one-command publishing of your own servers, full documentation and
ready-made deployment files.

### Added
- **Several virtual machines per user** (`vm`): Alpine, Debian (default), Ubuntu and Kali — any number at once, each
  with its own root filesystem and `/root`. Runs under proot, so it needs no host privileges and works on
  locked-down hosts such as Render. `vm list`, `vm install <name>…|all`, `vm shell`, `vm run`, `vm use`, `vm mode`,
  `vm reset`, `vm remove`, `vm doctor`, and `@vm:<name>` one-off prefixes.
- **System picker and target dropdown**: commands that need a system show an inline dropdown (including installing
  another); the tab bar has a permanent dropdown, and the prompt shows where you are.
- **`vm setup <profile>`**: one command to install Python, pip, a compiler and the headers that psycopg2,
  mysqlclient, Pillow, lxml and cryptography need (`python`), plus `build`, `node`, `rust`, `db`, `tools`, `all`.
- **`expose <port> <name>`** (and `unexpose`): publish any server you started — on the host or in a VM — at
  `https://<domain>/<name>/`. Private by default, `--public` for admins, `--rewrite` for apps unaware of the prefix.
- **`neofetch` / `fetch` / `rfetch`** that follow your target (a VM's own system, or rconsole's) and fit phone screens.
- **Phone layout**: the theme button and system dropdown move into a ⚙ settings menu on small screens.
- **✕ close button** on every interactive window.
- `version` command and `/healthz` reports the version.
- **`COMMANDS.md`**: every command documented (a test keeps it complete); `DEPLOY.md` for any platform; MIT license.
- Deployment files: `Dockerfile`, `docker-compose.yml` + Caddy, nginx, Fly.io, Kubernetes, systemd, Render blueprint,
  GitHub Actions CI and a release workflow that publishes archives and a container image.
- Native commands and a native AI agent (`sudo agent`) now work inside the VM you are in.

### Changed
- Debian is the default system for `vm install`.
- Plain commands in a VM always have `~/.local/bin`, `~/.cargo/bin`, `~/.bun/bin`, `~/go/bin` on `PATH`, and read
  `~/.profile` exports, so tools installed with `curl … | sh` (uv, rustup, bun, …) work outside the interactive shell.
- `pip install` works in a VM without `--break-system-packages`; installs never prompt (`DEBIAN_FRONTEND=noninteractive`).
- Configuration is entirely environment-driven (`config.py`); secrets are generated once and persisted.

### Fixed
- **Inline system picker did nothing in a real browser**: a screen-wide click handler re-focused the command box,
  closing the native dropdown the moment it opened.
- Interactive shells had no controlling terminal: `bash: cannot set terminal process group … no job control`, and
  Ctrl+C did nothing in bash-based VMs (Ubuntu, Debian, Kali).
- Ubuntu 26.04: `coreutils: unknown program 'prooted-…'` — old proot builds cannot run its Rust coreutils. rconsole
  now uses a pinned proot 5.5.0 and the install self-test explains the problem instead of leaving a broken VM.
- tzdata's "Please select the geographic area" prompt; apt's "does not have a stable CLI interface" warning.
- Kali: login script failing on `/dev/net/tun` (each VM gets a private writable `/dev/net`) and its banner.
- Pipes and redirects were quoted away (`echo hi | tr …` printed literally); native `echo`/`wc`/… shadowed pipelines.
- A corrupt user file silently recreated the default `ark`/`ark` admin; it is now quarantined.
- Hosted apps lost multiple `Set-Cookie` headers (Django's `csrftoken` + `sessionid`).

### Security
- One authorization choke point (`sandbox.py`) for every command and file access, including the terminal websocket.
  Non-admins can never reach the host; file APIs are confined to the user's VM (no `..`/symlink escapes).
- PBKDF2 hashes with a persisted random pepper (old hashes upgrade on login); login throttling; the factory
  password must be changed; minimum password length.
- Cross-site request protection (Origin / `Sec-Fetch-Site`), secure cookie flags, a distinct session cookie name,
  security headers, server secrets stripped from user processes and hosted apps.
- The VM is a compatibility layer, **not** a hard security boundary — see the README's security model.

## 0.1.0
Initial version: browser console, real PTY terminals, hosted apps, users and the AI agent.
