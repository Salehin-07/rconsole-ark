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

## How it runs

A web or background app is a supervised service called `app-<name>`: it restarts if it crashes and is
published like `expose` does (login required, unless installed with `--public`). A command starts one
process on the host. The app's packages are installed into its own folder on first start. Code and data
are part of backups.

## Safety

**An app is not sandboxed.** It runs on the host as the console's user and can do what the console can.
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

`RA_APP_DATA` is private to the app. `RA_APP_WORKSPACE` is the folder the file manager and host shell show: put files there that people should copy in or out.

With repo storage on, a large file there may be a placeholder starting with `#RCONSOLE-REMOTE-FILE`. To get the real file, answer a GET with status 409 and the header `X-Rconsole-Hydrate: <URL-quoted path inside the workspace>`; Rconsole fetches it and repeats the request once.
