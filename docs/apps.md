# Apps (ra-apps)

Apps add things Rconsole does not have: a web page at `/<name>/`, new console commands, or a background job.
Anyone can write one. A public GitHub repository named `ra-app-<name>` with a `metadata.json` at its top
level is an app. Write it with [rconsole-apps](https://github.com/Salehin-07/rconsole-apps) (the library comes
with Rconsole).

```bash
app store                     # what is published
app install someone/notes     # install (admins); a local folder works too
app list
app logs notes
app update notes              # newest code, data kept
app uninstall notes           # deletes the app and its data
app uninstall notes --keep-data   # keeps the data for a later reinstall
```

The same actions are under Dashboard > Apps.

## Where it is installed

On the system you are on: the host, or the VM you are using. To choose another:

```bash
app install someone/notes --host
app install someone/notes --vm=debian
```

In Dashboard > Apps, pick it next to the search box. A VM needs Python first (`vm setup python`), and its
apps belong to the VM's owner. To move an app, uninstall it with `--keep-data` and install it on the other
system: the data moves with it.

Every app lives in `/home/apps/<name>/` of its system (`code`, `data`, and `site` for packages). On the host
that is a link into the persistent disk.

## The file manager

The app's author decides, with `files` in `metadata.json`, what the built-in file manager can open:

| `files` | The file manager shows |
| --- | --- |
| left out, or `false` | nothing |
| `true` | `data/` |
| `["data/uploads", "data/notes"]` | only those folders or files |

This limits the file manager only. It is not a security boundary against the terminal: an admin's shell can
still read every host app.

## How it runs

A web or background app is a supervised service called `app-<name>`: it restarts if it crashes and is
published like `expose` does (login required, unless installed with `--public`). A command starts one
process on the system the app is installed in. The app's packages are installed into its own folder on first start. Code and data
are part of backups.

## Safety

**An app is not sandboxed.** On the host it runs as the console's user and can do what the console can.
In a VM it runs inside that VM, which is separation, not a security guarantee.
Only admins install apps. Owners not listed in `RCONSOLE_APPS_TRUSTED` need `--yes`, and nothing updates by
itself. An app's page shares the console's origin, so a hostile page could act as whoever opens it.
Users of other VMs can reach an app's local port directly.

## The store

It lists public repositories called `ra-app-*` with a valid `metadata.json`: all of the trusted owners', and
anyone else's that has the GitHub topic **`rconsole-app`**. Trusted owners come first, then stars. Search by name, description, author or tag. A saved list is shown at once; if it is older than ten
minutes it is renewed in the background, and only repositories that changed are read again. **Refresh list**
renews it now.

If backups go to a **GitHub** repository (`RCONSOLE_BACKUP_URL` and `RCONSOLE_BACKUP_TOKEN`), the store is
read with that token, which raises GitHub's rate limit a lot. It is sent only to GitHub, private repositories
are never listed, and if GitHub refuses it the store is read without it.

## Write your own

| | |
| --- | --- |
| [Guide](https://github.com/Salehin-07/rconsole-apps/blob/main/docs/guide.md) | Page, form, upload, command and background job, step by step. |
| [API reference](https://github.com/Salehin-07/rconsole-apps/blob/main/docs/api.md) | Every class, method and argument. |
| [metadata.json](https://github.com/Salehin-07/rconsole-apps/blob/main/docs/metadata.md) | All keys, including `logo_url`, `creator_link` and `docs_link`. |

The smallest app is `metadata.json`:

```json
{"name": "hi", "web": true, "title": "Hi", "logo_url": "logo.png"}
```

and `main.py`:

```python
from rconsole_apps import App

app = App("hi")

@app.get("/")
def home(req):
    return "<h1>Hi</h1>"

app.run()
```

## Limits

The proxy streams uploads and downloads over 1 MB (responses need a `Content-Length`; rewritten HTML/CSS is still buffered). No WebSockets. It gives up if the app is silent for 120 seconds.

## Files the user can see

Keep an app's files in `RA_APP_DATA`, and share what people should copy in or out with `files` (above). The
data folder is backed up, and with repo storage on it is stored in the repo ([details](repo-storage.md#app-data)).

An app may also use `RA_APP_WORKSPACE`, the host shell's folder (a VM's `/root`). With repo storage on, a large file there may be a placeholder starting with `#RCONSOLE-REMOTE-FILE`. To get the real file, answer a GET with status 409 and the header `X-Rconsole-Hydrate: <URL-quoted path inside the workspace>`; Rconsole fetches it and repeats the request once.
