"""Connect Google Drive, Dropbox or OneDrive from the dashboard, without a redirect address.

Google and Microsoft use the OAuth device flow (show a short code, the person enters it on the provider's page, we
poll). Dropbox uses PKCE: its page shows a code that is pasted back. Both work on any install and from any device.
"""
import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import cloudapps
import config
import objstore

LIFETIME = 900
# service -> (setting for the app ID, setting for the secret or None, device-code address, scope)
SERVICES = {
    "gdrive": ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "https://oauth2.googleapis.com/device/code",
               "https://www.googleapis.com/auth/drive.file"),
    "dropbox": ("DROPBOX_APP_KEY", None, None, None),
    "onedrive": ("ONEDRIVE_CLIENT_ID", None, "https://login.microsoftonline.com/common/oauth2/v2.0/devicecode",
                 "Files.ReadWrite offline_access"),
}
HELP = {
    "gdrive": ("https://console.cloud.google.com/apis/credentials",
               "Enable the Drive API, publish the consent screen, create a client of type “TVs and Limited Input devices”."),
    "dropbox": ("https://www.dropbox.com/developers/apps",
                "Create a scoped app with file read and write permission; copy its App key."),
    "onedrive": ("https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade",
                 "Register an app, turn on “Allow public client flows”; copy its Application ID."),
}

_lock = threading.Lock()
_flows = {}                             # (admin, service) -> flow


class ConnectError(Exception):
    pass


def _app(service):
    id_name, secret_name = SERVICES[service][:2]
    client_id = getattr(config, id_name) or getattr(cloudapps, "DEFAULT_" + id_name)
    secret = (getattr(config, secret_name) or getattr(cloudapps, "DEFAULT_" + secret_name)) if secret_name else ""
    return client_id, secret


def catalogue():
    out = []
    for service, spec in SERVICES.items():
        client_id, secret = _app(service)
        ready = bool(client_id and (secret or not spec[1]))
        need = [] if ready else ["client_id"] + (["client_secret"] if spec[1] else [])
        out.append({"id": service, "label": objstore.CLOUDS[service], "need": need,
                    "help_url": HELP[service][0], "help": HELP[service][1]})
    return out


def _post(url, form):
    """``(parsed JSON, True)`` on success, ``(error body, False)`` when the provider says no."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=urllib.parse.urlencode(form).encode()),
                                    timeout=30) as r:
            return json.load(r), True
    except urllib.error.HTTPError as e:
        try:
            return json.load(e), False
        except ValueError:
            return {"error": str(e.code)}, False
    except (OSError, ValueError) as e:
        raise ConnectError(f"could not reach the provider: {e}") from None


def _why(body):
    return str(body.get("error_description") or body.get("error_summary") or body.get("error") or "refused")[:200]


def start(service, actor, client_id="", client_secret=""):
    if service not in SERVICES:
        raise ConnectError("unknown service")
    client_id, client_secret = (client_id or "").strip(), (client_secret or "").strip()
    if client_id:                        # typed into the boxes: remember them
        import settings
        id_name, secret_name = SERVICES[service][:2]
        values = {"RCONSOLE_" + id_name: client_id}
        if secret_name and client_secret:
            values["RCONSOLE_" + secret_name] = client_secret
        ok, msg = settings.set_values(values, actor)[:2]
        if not ok:
            raise ConnectError(msg)
    client_id, client_secret = _app(service)
    _, secret_name, device_url, scope = SERVICES[service]
    if not client_id or (secret_name and not client_secret):
        raise ConnectError("fill in the app details first")
    flow = {"id": client_id, "secret": client_secret, "until": time.time() + LIFETIME}
    if device_url:
        got, ok = _post(device_url, {"client_id": client_id, "scope": scope})
        if not ok or not got.get("device_code"):
            raise ConnectError(f"the provider refused: {_why(got)}")
        flow.update(device=got["device_code"], until=time.time() + int(got.get("expires_in") or LIFETIME))
        answer = {"type": "device", "code": got["user_code"], "interval": max(int(got.get("interval") or 5), 5),
                  "url": got.get("verification_url") or got.get("verification_uri")}
    else:
        flow["verifier"] = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(flow["verifier"].encode()).digest()).decode().rstrip("=")
        answer = {"type": "paste", "url": "https://www.dropbox.com/oauth2/authorize?" + urllib.parse.urlencode({
            "client_id": client_id, "response_type": "code", "token_access_type": "offline",
            "code_challenge": challenge, "code_challenge_method": "S256"})}
    with _lock:
        _flows[(actor, service)] = flow
    return answer


def _flow(service, actor):
    with _lock:
        flow = _flows.get((actor, service))
    if not flow or flow["until"] < time.time():
        raise ConnectError("this sign-in expired; tap Connect again")
    return flow


def finish(service, actor, code=""):
    """Device flow: one poll (``None`` = still waiting). Dropbox: exchange the pasted code."""
    flow = _flow(service, actor)
    form = {"client_id": flow["id"]}
    if flow["secret"]:
        form["client_secret"] = flow["secret"]
    if "device" in flow:
        form.update(device_code=flow["device"], grant_type="urn:ietf:params:oauth:grant-type:device_code")
    else:
        if not (code or "").strip():
            raise ConnectError("paste the code first")
        form.update(code=code.strip(), code_verifier=flow["verifier"], grant_type="authorization_code")
    got, ok = _post(objstore.TOKEN_URLS[service], form)
    if not ok:
        if "device" in flow and got.get("error") in ("authorization_pending", "slow_down"):
            return None
        raise ConnectError(f"not connected: {_why(got)}")
    if not got.get("refresh_token"):
        raise ConnectError("no long-term access was granted; try again")
    with _lock:
        _flows.pop((actor, service), None)
    return _save({"service": service, "client_id": flow["id"], "client_secret": flow["secret"],
                  "refresh_token": got["refresh_token"]}, actor)


def _save(account, actor):
    import gitstore
    import settings
    if not gitstore.release_remote("cloud"):
        raise ConnectError("some files are only in the currently connected account and could not be fetched; "
                           "nothing was changed")
    ok, msg = settings.set_values({"RCONSOLE_CLOUD_ACCOUNT": objstore.pack_account(account)}, actor)[:2]
    if not ok:
        raise ConnectError(msg)
    ok, msg = objstore.selftest("cloud")
    if not ok:
        raise ConnectError(f"signed in, but the storage test failed: {msg}")
    return f"{objstore.CLOUDS[account['service']]} is connected"


def env_lines():
    """For hosts whose disk is wiped on every deploy."""
    if not config.CLOUD_ACCOUNT:
        raise ConnectError("nothing is connected")
    return f"RCONSOLE_CLOUD_ACCOUNT={config.CLOUD_ACCOUNT}"
