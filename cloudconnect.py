"""Connect a cloud account from the dashboard, with nothing installed on your own device.

Three ways, all ending in an rclone config that this server writes itself:

* ``redirect``  your own OAuth app (required for Google Drive): the provider sends the browser straight back to
                ``<this site>/connect/callback``;
* ``paste``     the provider app built into rclone (Dropbox, OneDrive, Box, pCloud, Yandex): after signing in the
                browser shows a page that cannot load, and you paste its address back into the dashboard;
* ``form``      services that take a password or key (Mega, SFTP, FTP, Azure Blob).
"""
import base64
import json
import os
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import config
import objstore

LIFETIME = 600                          # seconds a sign-in may take
LOCAL = "http://127.0.0.1:53682/"       # where `rclone authorize` listens
REMOTE = "rc"

OAUTH = {
    "drive": {"auth": "https://accounts.google.com/o/oauth2/v2/auth", "token": "https://oauth2.googleapis.com/token",
              "scope": "https://www.googleapis.com/auth/drive.file",   # only files Rconsole itself creates
              "extra": {"access_type": "offline", "prompt": "consent"}, "config": {"scope": "drive.file"}},
    "dropbox": {"auth": "https://www.dropbox.com/oauth2/authorize", "token": "https://api.dropboxapi.com/oauth2/token",
                "extra": {"token_access_type": "offline"}},
    "onedrive": {"auth": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
                 "token": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
                 "scope": "Files.ReadWrite offline_access User.Read"},
}
PASTE = ("dropbox", "onedrive", "box", "pcloud", "yandex")
# field name -> (label, secret, default)
FORMS = {
    "mega": {"user": ("Email", False, ""), "pass": ("Password", True, "")},
    "sftp": {"host": ("Server", False, ""), "port": ("Port", False, "22"), "user": ("User", False, ""),
             "pass": ("Password", True, "")},
    "ftp": {"host": ("Server", False, ""), "port": ("Port", False, "21"), "user": ("User", False, ""),
            "pass": ("Password", True, ""), "explicit_tls": ("Use TLS (true or false)", False, "true")},
    "azureblob": {"account": ("Account name", False, ""), "key": ("Access key", True, ""),
                  "container": ("Container", False, "")},
}
LABELS = {"drive": "Google Drive", "dropbox": "Dropbox", "onedrive": "OneDrive", "box": "Box", "pcloud": "pCloud",
          "yandex": "Yandex Disk", "mega": "Mega", "sftp": "SFTP server", "ftp": "FTP server",
          "azureblob": "Azure Blob"}

_lock = threading.Lock()
_flows = {}                             # state -> redirect flow
_paste = {}                             # the single `rclone authorize` in progress


class ConnectError(Exception):
    pass


def catalogue():
    return [{"id": k, "label": v, "own": k in OAUTH, "paste": k in PASTE,
             "fields": [{"name": n, "label": f[0], "secret": f[1], "default": f[2]} for n, f in FORMS.get(k, {}).items()]}
            for k, v in LABELS.items()]


def redirect_uri(base):
    return base.rstrip("/") + "/connect/callback"


# ------------------------------------------------------------------ redirect (your own app)
def start_redirect(provider, client_id, client_secret, base, actor):
    spec = OAUTH.get(provider)
    client_id, client_secret = (client_id or "").strip(), (client_secret or "").strip()
    if not spec or not client_id or not client_secret:
        raise ConnectError("enter the client ID and client secret of your app")
    state = secrets.token_urlsafe(32)
    query = {"client_id": client_id, "redirect_uri": redirect_uri(base), "response_type": "code", "state": state,
             **spec.get("extra", {})}
    if spec.get("scope"):
        query["scope"] = spec["scope"]
    with _lock:
        for k in [k for k, f in _flows.items() if f["until"] < time.time()]:
            del _flows[k]
        _flows[state] = {"provider": provider, "id": client_id, "secret": client_secret, "actor": actor,
                         "uri": query["redirect_uri"], "until": time.time() + LIFETIME}
    return spec["auth"] + "?" + urllib.parse.urlencode(query)


def _http_json(url, data=None, headers=None):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data else None,
                                 headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            body = json.load(e)
            why = body.get("error_description") or body.get("error")
        except (ValueError, AttributeError):
            why = None
        raise ConnectError(f"the provider refused: {why or e.code}") from None
    except (OSError, ValueError) as e:
        raise ConnectError(f"could not reach the provider: {e}") from None


def finish_redirect(state, code, actor):
    with _lock:
        flow = _flows.get(state or "")
        if not flow or flow["until"] < time.time() or flow["actor"] != actor:
            raise ConnectError("this sign-in expired or was not started by you; start it again")
        del _flows[state]                                    # one use
    if not code:
        raise ConnectError("the sign-in was cancelled")
    spec = OAUTH[flow["provider"]]
    got = _http_json(spec["token"], {"code": code, "client_id": flow["id"], "client_secret": flow["secret"],
                                     "redirect_uri": flow["uri"], "grant_type": "authorization_code"})
    if not got.get("access_token") or not got.get("refresh_token"):
        raise ConnectError("no long-term access was granted; remove the app from your account and try again")
    expiry = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + int(got.get("expires_in") or 3600)))
    token = {"access_token": got["access_token"], "token_type": got.get("token_type", "Bearer"),
             "refresh_token": got["refresh_token"], "expiry": expiry}
    values = {"client_id": flow["id"], "client_secret": flow["secret"], **spec.get("config", {})}
    return _save_token(flow["provider"], token, values, actor)


# ------------------------------------------------------------------ paste back (rclone's own app)
def _stop_paste():
    proc = _paste.pop("proc", None)
    if proc and proc.poll() is None:
        proc.kill()
    _paste.clear()


def start_paste(provider, actor):
    if provider not in PASTE:
        raise ConnectError("this service needs your own app")
    env = {k: v for k, v in os.environ.items() if k not in config.SECRET_ENV_VARS and not k.startswith("RCLONE_")}
    env["RCLONE_CONFIG"] = os.devnull
    with _lock:
        _stop_paste()
        try:
            proc = subprocess.Popen([objstore.rclone_binary(), "authorize", provider, "--auth-no-open-browser"], env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        except (OSError, objstore.ObjError) as e:
            raise ConnectError(str(e)) from None
        lines, ready = [], threading.Event()

        def pump():
            for line in proc.stdout:
                lines.append(line)
                if LOCAL + "auth?" in line:
                    ready.set()
            ready.set()

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        timer = threading.Timer(LIFETIME, proc.kill)
        timer.daemon = True
        timer.start()
        ready.wait(30)
        link = next((w for line in lines for w in line.split() if w.startswith(LOCAL + "auth?")), None)
        if not link:
            proc.kill()
            raise ConnectError("the sign-in helper did not start: " + "".join(lines)[-200:].strip())
        _paste.update(proc=proc, lines=lines, reader=reader, provider=provider, actor=actor)
        return _provider_url(link)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _local_get(url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(url, timeout=60) as r:
            return r.status, r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.headers
    except OSError as e:
        raise ConnectError(f"the sign-in helper is not answering: {e}") from None


def _provider_url(local_link):
    """rclone's link only works on this machine; hand out the address it redirects to."""
    status, headers = _local_get(local_link)
    target = headers.get("Location", "")
    if status not in (302, 303, 307) or not target.startswith("https://"):
        raise ConnectError("the sign-in helper gave no sign-in address")
    return target


def parse_token(output):
    body = output.partition("--->")[2].partition("<---")[0].strip()
    if not body:
        return None
    try:
        if not body.startswith("{"):                     # newer rclone: a base64 blob
            body = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode()
        data = json.loads(body)
        if "token" in data:
            data = json.loads(data["token"])
    except (ValueError, TypeError):
        return None
    return data if data.get("access_token") else None


def finish_paste(address, actor):
    with _lock:
        proc = _paste.get("proc")
        if not proc or proc.poll() is not None or _paste.get("actor") != actor:
            raise ConnectError("this sign-in expired; start it again")
        u = urllib.parse.urlsplit((address or "").strip())
        query = urllib.parse.parse_qs(u.query)
        if u.hostname not in ("127.0.0.1", "localhost") or u.port != 53682 or not (query.get("code") and query.get("state")):
            raise ConnectError("paste the whole address of the page that failed to load (it starts with http://127.0.0.1:53682/)")
        _local_get(LOCAL + "?" + u.query)                # only the query is used: nothing else is fetched
        try:
            proc.wait(60)
        except subprocess.TimeoutExpired:
            raise ConnectError("the provider did not finish the sign-in") from None
        _paste["reader"].join(5)
        provider, token = _paste["provider"], parse_token("".join(_paste["lines"]))
        _stop_paste()
    if not token:
        raise ConnectError("the sign-in failed; start it again")
    return _save_token(provider, token, {}, actor)


# ------------------------------------------------------------------ password / key services
def connect_form(provider, fields, actor):
    spec = FORMS.get(provider)
    if not spec or not isinstance(fields, dict):
        raise ConnectError("unknown service")
    values, folder = {}, "rconsole"
    for name, (label, secret, default) in spec.items():
        v = str(fields.get(name) or default).strip()
        if not v or "\n" in v or "\r" in v:
            raise ConnectError(f"{label} is required")
        if name == "container":
            folder = v.strip("/") + "/rconsole"
            continue
        values[name] = _obscure(v) if name == "pass" else v
    return _save(provider, values, actor, folder)


def _obscure(password):
    r = subprocess.run([objstore.rclone_binary(), "obscure", "-"], input=password, capture_output=True, text=True,
                       timeout=30, env={**os.environ, "RCLONE_CONFIG": os.devnull})
    if r.returncode:
        raise ConnectError("could not prepare the password")
    return r.stdout.strip()


# ------------------------------------------------------------------ saving
def _save_token(provider, token, values, actor):
    values = dict(values, token=json.dumps(token, separators=(",", ":")))
    if provider == "onedrive":
        drive = _http_json("https://graph.microsoft.com/v1.0/me/drive",
                           headers={"Authorization": "Bearer " + token["access_token"]})
        values.update(drive_id=drive.get("id", ""), drive_type=drive.get("driveType", "personal"))
    return _save(provider, values, actor, "rconsole")


def _save(provider, values, actor, folder):
    import gitstore
    import settings
    if not gitstore.release_remote("rclone"):
        raise ConnectError("some files are only in the currently connected account and could not be fetched; "
                           "nothing was changed")
    text = f"[{REMOTE}]\ntype = {provider}\n" + "".join(f"{k} = {v}\n" for k, v in values.items())
    ok, msg = settings.set_values({"RCONSOLE_RCLONE_CONFIG": text, "RCONSOLE_RCLONE_REMOTE": f"{REMOTE}:{folder}"},
                                  actor)[:2]
    if not ok:
        raise ConnectError(msg)
    ok, msg = objstore.selftest("rclone")
    if not ok:
        raise ConnectError(f"signed in, but the storage test failed: {msg}")
    return f"{LABELS[provider]} is connected"


def env_lines():
    """The settings as environment variables, for hosts whose disk is wiped on every deploy."""
    if not config.RCLONE_CONFIG_TEXT:
        raise ConnectError("nothing is connected")
    conf = config.RCLONE_CONFIG_TEXT
    live = config.DATA_DIR / "rclone" / "rclone.conf"       # may hold a newer token than the saved setting
    if live.is_file():
        conf = live.read_text(encoding="utf-8")
    return (f"RCONSOLE_RCLONE_REMOTE={config.RCLONE_REMOTE}\n"
            f"RCONSOLE_RCLONE_CONFIG={base64.b64encode(objstore.parse_rclone_config(conf).encode()).decode()}")
