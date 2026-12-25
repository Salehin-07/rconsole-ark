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
app remove notes              # add --purge to delete its data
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

## Limits

No WebSockets; a request times out after 30 seconds; the proxy holds each request and response in memory,
so very large files are a problem on small hosts.
