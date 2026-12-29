# Repo storage: keep your files in GitHub

Free hosts give you a small disk that is wiped on every deploy. With **repo storage** your files live in your private
GitHub repository and the host's disk only **caches** them. Once the repository, token and passphrase are set it is used automatically (a `host` choice always wins); you can also switch it
in the dashboard (**Storage**) or with `RCONSOLE_STORAGE`.

## What is stored

| Stored in the repo | Stays on the host |
|---|---|
| the **workspace** (the host shell's home, `/home/rconsole`) | `/root`, `/etc`, `/proc`, `/app`, `/usr`, `/var` and the other system folders |
| each Linux system's `/home`, `/srv`, `/data`, `/root` | `__pycache__`, `.cache`, `.npm` caches |
| every system file that differs from a fresh install (with `node_modules` and virtualenvs) | logs, package download caches, `/proc`, `/dev`, `/tmp` |
| each app's `data/` folder, on the host and in VMs ([App data](#app-data)) | app code and packages (they are in [backups](backup.md)) |

## How it works

* **Pieces.** Every file is cut into pieces of at most `RCONSOLE_STORAGE_CHUNK_MB` (default 48, maximum 95) because
  GitHub rejects files over 100 MB. The pieces are joined again when you open the file. There is no limit on the
  number of pieces, so any file size works. Each piece is stored once under its content hash: identical data is not
  duplicated, and appending to a log re-sends only its last piece.
* **An upload that stops halfway.** A file is published in three steps: the pieces are checked on disk, then pushed
  first (nothing refers to them yet), then read back from the repo to confirm every piece is there, and only then is
  the file list (manifest) switched in one small commit. Whatever stops the upload before that last step leaves
  readers, and any fresh deploy, with the **previous complete file**. Pieces that never made it into a manifest are
  removed by a cleanup job once they have been unused for 6 hours (`sudo storage gc` runs it now, `--now` skips the
  wait). The cleanup deletes nothing when the stored file list cannot be read.
* **What triggers a sync.** The upload button (files and folders), the editor, the file manager actions and any
  command that changes a file. Changes are picked up within `RCONSOLE_STORAGE_INTERVAL` seconds (20 by default) and
  again at shutdown.
* **After a restart or a fresh deploy.** Only the repo is needed. The folder tree comes back at once, small files with
  their content, big files (from `RCONSOLE_STORAGE_STUB_MB`, default 4) as small **placeholder files** that say where
  the data is. A placeholder is replaced by the real file the moment the file manager (open, edit, download, preview,
  compress) or a command that names it needs it.
* **Cache.** Above `RCONSOLE_STORAGE_CACHE_MB` (default 1024) the least recently used big files that are safely in the
  repo become placeholders again. `storage pin <path>` keeps a file on the disk for good.
* **Encryption.** On by default: pieces and the list of file names are AES-256-GCM encrypted with a key derived from
  `RCONSOLE_BACKUP_PASSPHRASE`. Turn it off in the dashboard to store everything as plain text. "Rewrite everything"
  converts files that are already stored. **Keep a copy of the passphrase elsewhere.**
* **Fallback.** If the repo is not configured, the passphrase is missing while encryption is on, or the mode is
  `host`, nothing changes: files stay on the host disk exactly as before.

## Setting it up

1. Create a **private** repository and a token with *Contents: read and write* on it.
2. Dashboard → **Storage** → enter the URL, token and passphrase → **Save** → **Test connection**.
3. Choose **GitHub repo** → **Apply** (it is already the default once the URL, token and passphrase are saved, unless you chose the host explicitly). The first upload runs in the background (watch the status card).

The same repository is used by [backups](backup.md) on another branch (`rconsole-backup`; storage uses
`rconsole-storage`). On a host with no persistent disk keep `RCONSOLE_BACKUP_URL`, `RCONSOLE_BACKUP_TOKEN` and
`RCONSOLE_BACKUP_PASSPHRASE` as environment variables, so a blank instance can find the repo.

## Good to know

* A program that opens a big file you did **not** name on its command line sees the placeholder text. Run
  `storage get <path>` first (or `storage pin`). Interactive windows do not fetch automatically.
* `ls -l` and `du` show the placeholder's size for a placeholder; the file manager shows the real size.
* The repo is rewritten as a single commit on every push, so it never accumulates history, but GitHub recommends
  keeping repositories under a few GB.
* Uses plain `git`; it works with any git host.

## Every option from the dashboard

The **Settings** page edits every environment option. Values are saved in `data/settings.json` (private) and win over
the environment variable of the same name; **Reset** returns to it. Most changes apply immediately; the ones that
cannot (port, threads, log level, proxy trust, supervisor) are marked *restart* and the page offers a restart button.
Tokens and passphrases are write-only.

## App data

Each app's `data/` folder is stored too. It is restored in full unless the app sets `"lazy_data": true` in
`metadata.json`. Such an app gets placeholders for large files and asks for one by answering a `GET` with the
header `X-Rconsole-Hydrate: app-data:<path inside data/, URL-quoted>`. Uninstalling an app deletes its stored
data; `--keep-data` keeps it.

Apps built with `rconsole-apps` 1.0.3 send that header themselves when `File` meets a placeholder.

## System files (`RCONSOLE_STORAGE_SYSTEM`, on by default)

When a system is installed, Rconsole lists every file of the fresh image. Afterwards only what is new, changed or
deleted goes to the repo. A restore downloads the image again and lays those differences on top, so no package
manager runs. `/root` and system files are never turned into placeholders, and systems are scanned every two minutes
(at once with `storage sync` and at shutdown).

Good to know:

- The first upload after installing large packages takes a while. Run `storage sync` before redeploying.
- A snapshot taken while a package manager is running can be half finished; let installs end first.
- A rolling distribution (Arch, Kali) may publish a newer image in between. Your changed files still win; run a
  system upgrade if a program complains about library versions.

Turn it off with `storage system off` (or the dashboard). `/root` then goes into the periodic backup again and
packages are reinstalled after a restore, as before 1.11.

## Redeploy with `rconsole setup-env`

`rconsole setup-env` (admins) saves your files and snapshot, then writes `rconsole.env` in the host home with every
option, the session secret and the password pepper. Download it, keep it private and delete it from the server.
On the new deploy, add it as the environment (Render: **Environment > Add from .env**; Docker:
`--env-file rconsole.env`; local: `uv run --env-file rconsole.env serve.py`). Files come back from your repository,
so the file alone is useless without the repo, and it must be re-made if you change the token.
