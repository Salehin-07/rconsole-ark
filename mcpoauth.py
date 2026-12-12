"""OAuth 2.1 sign-in for the MCP endpoint, so the Claude app, claude.ai and other clients that cannot send a header
token can connect.

Those clients do not take a token from you. They start from the connector's URL, ask ``/mcp`` who may use it,
discover this server's OAuth endpoints, register themselves, and send you to a page here to sign in and approve.
This is the flow the MCP authorization spec (2025-06-18) describes:

* ``/.well-known/oauth-protected-resource``   RFC 9728: ``/mcp`` is protected, and by whom
* ``/.well-known/oauth-authorization-server`` RFC 8414: where register / authorize / token are
* ``POST /oauth/register``                    RFC 7591: dynamic client registration (public, or with a secret)
* ``GET|POST /oauth/authorize``               sign in, choose what the client may do, approve (PKCE ``S256`` required)
* ``POST /oauth/token``                       code -> access + refresh token; refresh tokens rotate

What this adds to the safety of :mod:`mcpserver`, not instead of it:

* The result of an approval is an ordinary MCP token record (see :func:`mcpserver.oauth_grant`). Presets, approval
  policy, the hard stops, rate limit, audit, the dashboard list, *Turn off* and *Revoke* all apply unchanged.
* Only an **admin** can approve, and has to enter the account password on that page (a login cookie alone is not
  enough to hand a stranger's app the keys). The page cannot be framed, shows where the client will be sent, and
  says so loudly when that is not Claude.
* Authorization codes live two minutes, in memory, and work once; using one twice revokes what it issued.
* Access tokens last an hour. Refresh tokens last 30 days and rotate on every use; a replaced one seen again
  revokes the grant.
* Registration is open (that is how these clients work) but rate limited, and registering gives a client nothing:
  without an admin's approval on this page it has no token.
"""
import base64
import collections
import hashlib
import hmac
import html
import json
import logging
import re
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

import auth
import config
import mcpserver

log = logging.getLogger("mcpoauth")
CODE_TTL = 120
MAX_CLIENTS = 200
CLIENT_IDLE_DAYS = 30
MAX_REDIRECTS = 20                                # Gemini registers 6 (3 Google hosts x /r/ and /a/)
MAX_URI = 1000                                    # its addresses carry a user id and your host name
MAX_STATE = 4096                                  # returned exactly as sent; refused, never cut, when longer
SECRET_METHODS = ("client_secret_post", "client_secret_basic")
SCOPE = "mcp"
_BAD_SCHEMES = {"javascript", "data", "file", "vbscript", "about", "blob", "ftp", "ws", "wss"}
_LOOPBACK = {"localhost", "127.0.0.1", "[::1]", "::1"}
_TRUSTED_HOSTS = {"claude.ai": "Claude", "claude.com": "Claude", "www.claude.ai": "Claude"}
# Named on the page but still warned about: the address alone does not say whose Gemini account is connecting.
_GEMINI_HOSTS = {f"oauth-redirect{x}.googleusercontent.com" for x in ("", "-sandbox", "-test")}
_VERIFIER_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_CLIENT_ID_RE = re.compile(r"^rcc_[A-Za-z0-9_-]{16,40}$")

_lock = threading.RLock()
_clients = None                                   # client id -> {name, redirect_uris, created, last_used}
_codes = {}                                       # sha256(code) -> pending authorization
_spent = {}                                       # sha256(code) -> (token id, expiry): to catch a replayed code
_throttle = auth.LoginThrottle()                  # failed sign-ins on the approval page
_token_throttle = auth.LoginThrottle()            # failed token requests
_reg_calls = {}                                   # ip -> deque of registration times


def enabled():
    return mcpserver.oauth_enabled()


# ----------------------------------------------------------------------------------------------- clients
def _path():
    return Path(config.DATA_DIR) / "mcp_oauth.json"


def _load():
    global _clients
    with _lock:
        if _clients is None:
            try:
                raw = json.loads(_path().read_text(encoding="utf-8"))
                c = raw.get("clients") if isinstance(raw, dict) else None
                _clients = {k: v for k, v in (c or {}).items() if isinstance(v, dict) and v.get("redirect_uris")}
            except (OSError, ValueError):
                _clients = {}
        return _clients


def _save():
    try:
        mcpserver._write_private(_path(), {"version": 1, "clients": _load()})
    except OSError:
        pass                                      # a lost client list only makes the client register again


def reload():
    global _clients
    with _lock:
        _clients = None
        _codes.clear()
        _spent.clear()
        _reg_calls.clear()


def _clean_name(name):
    name = re.sub(r"[\x00-\x1f\x7f<>]", "", str(name or "")).strip()
    return name[:60] or "An MCP client"


def check_redirect(uri):
    """Is this an acceptable redirect URI? Returns an error text or ``None``."""
    if not isinstance(uri, str) or not uri or len(uri) > MAX_URI or any(c in uri for c in " \t\r\n\\"):
        return "redirect_uri must be a URL"
    u = urlsplit(uri)
    if u.fragment:
        return "redirect_uri must not have a fragment"
    scheme = u.scheme.lower()
    if scheme == "https":
        return None if u.hostname else "redirect_uri needs a host"
    if scheme == "http":
        return None if (u.hostname or "").lower() in _LOOPBACK else "http redirect_uri is only allowed for localhost"
    if re.match(r"^[a-z][a-z0-9+.-]*$", scheme) and scheme not in _BAD_SCHEMES:
        return None                               # an app's own scheme (desktop clients)
    return "unsupported redirect_uri scheme"


def register(data, ip):
    """Dynamic client registration. Returns ``(response_dict, status)``."""
    now = time.time()
    with _lock:
        q = _reg_calls.setdefault(ip or "?", collections.deque())
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= 30:
            return {"error": "slow_down", "error_description": "too many registrations; try later"}, 429
        q.append(now)
    if not isinstance(data, dict):
        return {"error": "invalid_client_metadata", "error_description": "send a JSON object"}, 400
    uris = data.get("redirect_uris")
    if not isinstance(uris, list) or not uris or len(uris) > MAX_REDIRECTS:
        return {"error": "invalid_redirect_uri", "error_description": f"1 to {MAX_REDIRECTS} redirect_uris"}, 400
    for u in uris:
        why = check_redirect(u)
        if why:
            return {"error": "invalid_redirect_uri", "error_description": why}, 400
    with _lock:
        cl = _load()
        for cid in [k for k, v in cl.items()
                    if now - max(v.get("last_used", 0), v.get("created", 0)) > CLIENT_IDLE_DAYS * 86400]:
            del cl[cid]                           # never used: forget it
        if len(cl) >= MAX_CLIENTS:
            oldest = min(cl, key=lambda k: max(cl[k].get("last_used", 0), cl[k].get("created", 0)))
            del cl[oldest]
        cid = "rcc_" + secrets.token_urlsafe(18)
        name = _clean_name(data.get("client_name"))
        cl[cid] = {"name": name, "redirect_uris": [str(u) for u in uris], "created": now, "last_used": 0}
        method, extra = data.get("token_endpoint_auth_method"), {}
        if method in SECRET_METHODS:              # web apps with a server side (Gemini) keep a secret
            secret = secrets.token_urlsafe(32)
            cl[cid]["secret_sha"] = _sha(secret)
            extra = {"client_secret": secret, "client_secret_expires_at": 0}
        else:
            method = "none"
        _save()
    return {**extra, "client_id": cid, "client_id_issued_at": int(now), "client_name": name,
            "redirect_uris": cl[cid]["redirect_uris"], "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": method, "scope": SCOPE}, 201


def client(cid):
    return _load().get(cid) if isinstance(cid, str) and _CLIENT_ID_RE.match(cid) else None


# -------------------------------------------------------------------------------------------- metadata
def protected_resource(base):
    return {"resource": base + "/mcp", "authorization_servers": [base], "bearer_methods_supported": ["header"],
            "scopes_supported": [SCOPE], "resource_name": "Rconsole"}


def server_metadata(base):
    return {"issuer": base, "authorization_endpoint": base + "/oauth/authorize", "token_endpoint": base + "/oauth/token",
            "registration_endpoint": base + "/oauth/register", "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none", *SECRET_METHODS],
            "scopes_supported": [SCOPE], "authorization_response_iss_parameter_supported": True,
            "service_documentation": "https://github.com/Salehin-07/rconsole-ark/blob/main/docs/mcp.md"}


# ------------------------------------------------------------------------------------------ authorize
def _sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def validate_request(params):
    """Check an authorization request. Returns ``(clean, error_page_text, redirect_error)``.

    A problem with the client or the redirect URI is shown on a page and never redirected (that would make this
    server an open redirector); every other problem goes back to the client as ``error=...`` in the redirect.
    """
    cid, redirect = params.get("client_id", ""), params.get("redirect_uri", "")
    cl = client(cid)
    if not cl:                                    # some assistants never register: accept them as unverified
        why = check_redirect(redirect) if redirect else "no redirect_uri"
        if not cid or len(cid) > 300 or why:
            return None, f"This app did not register and did not give a usable return address ({why or 'bad client_id'}).", None
        cl = {"name": _who(redirect)[0], "redirect_uris": [redirect], "adhoc": True}
    if not redirect:
        if len(cl["redirect_uris"]) != 1:
            return None, "The app did not say where to return to (redirect_uri).", None
        redirect = cl["redirect_uris"][0]
    if redirect not in cl["redirect_uris"]:
        return None, "The return address does not match what this app registered.", None
    if len(params.get("state", "")) > MAX_STATE:
        return None, "The app sent a state value that is too long.", None
    clean = {"client": cl, "client_id": cid, "redirect_uri": redirect, "state": params.get("state", ""),
             "challenge": params.get("code_challenge", ""), "resource": params.get("resource", "")[:300]}
    if params.get("response_type") != "code":
        return clean, None, ("unsupported_response_type", "response_type must be code")
    if params.get("code_challenge_method") != "S256" or not _CHALLENGE_RE.match(clean["challenge"]):
        return clean, None, ("invalid_request", "PKCE with code_challenge_method=S256 is required")
    if clean["resource"] and clean["resource"].rstrip("/") not in (_base().rstrip("/") + "/mcp", _base().rstrip("/")):
        return clean, None, ("invalid_target", "unknown resource")
    return clean, None, None


def _base():
    from flask import request
    return request.url_root.rstrip("/")


def back_url(clean, **extra):
    u = urlsplit(clean["redirect_uri"])
    q = parse_qsl(u.query, keep_blank_values=True)
    q.extend((k, v) for k, v in extra.items() if v)
    if clean.get("state"):
        q.append(("state", clean["state"]))
    q.append(("iss", _base()))
    return urlunsplit((u.scheme, u.netloc, u.path, urlencode(q), ""))


def _who(uri):
    u = urlsplit(uri)
    host = (u.hostname or "").lower()
    if u.scheme == "https" and host in _TRUSTED_HOSTS:
        return _TRUSTED_HOSTS[host], True
    if u.scheme == "https" and host in _GEMINI_HOSTS:
        return f"Gemini ({host})", False
    return (u.netloc or u.scheme + "://"), False


_CSS = ("body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b0f14;color:#d6e2ef;"
        "font:16px/1.45 system-ui,sans-serif}main{width:min(30rem,calc(100vw - 2rem));padding:1.4rem 0}"
        "h1{font-size:1.25rem;margin:.2rem 0 .8rem}.card{background:#121923;border:1px solid #243041;border-radius:12px;"
        "padding:1.1rem}.warn{border-color:#a8742a;background:#241c0f}.who{font-weight:600;word-break:break-all}"
        "label{display:block;margin:.8rem 0 .25rem;font-size:.9rem;opacity:.85}input[type=text],input[type=password],select"
        "{width:100%;box-sizing:border-box;padding:.6rem;border-radius:8px;border:1px solid #2c3a4e;background:#0b0f14;"
        "color:inherit;font:inherit}.opt{display:flex;gap:.5rem;align-items:flex-start;margin:.35rem 0}"
        ".opt input{margin-top:.3rem}.row{display:flex;gap:.6rem;margin-top:1.1rem}button{flex:1;padding:.75rem;"
        "border-radius:8px;border:1px solid #2c3a4e;background:#1a2331;color:inherit;font:inherit;cursor:pointer}"
        "button.go{background:#2f6fed;border-color:#2f6fed;color:#fff}small,.dim{opacity:.7}.err{color:#ff8a80}")


def _page(body, status=200):
    from flask import Response
    doc = ("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
           f"<title>Rconsole: connect an app</title><style>{_CSS}</style><body><main>{body}</main>")
    r = Response(doc, status, mimetype="text/html")
    # No form-action: browsers apply it to the redirect after the POST too, which blocked the way back to the app.
    # No frame-ancestors: some assistants open the page in an embedded window; approving needs the password anyway.
    r.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "same-origin",
                      "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'"})
    return r


def _error_page(text):
    return _page(f"<div class=card><h1>Can't connect this app</h1><p>{html.escape(text)}</p>"
                 "<p class=dim>Nothing was changed. You can close this page.</p></div>", 400)


def _form(clean, cl, user, error="", form=None):
    e = html.escape
    who, trusted = _who(clean["redirect_uri"])
    name = e(cl["name"])
    form = form or {}
    hidden = "".join(f"<input type=hidden name={k} value=\"{e(v)}\">" for k, v in (
        ("client_id", clean["client_id"]), ("redirect_uri", clean["redirect_uri"]), ("state", clean["state"]),
        ("code_challenge", clean["challenge"]), ("code_challenge_method", "S256"), ("response_type", "code"),
        ("resource", clean["resource"])))
    warn = "" if trusted else (
        "<div class='card warn' style='margin-bottom:.8rem'><b>This is not Claude.</b> Approve only if you started this "
        f"connection from <span class=who>{e(who)}</span> yourself. If someone sent you this link, close the page.</div>")
    login = ("" if user else
             "<label>Username</label><input type=text name=username autocomplete=username required autofocus>"
             "<label>Password</label><input type=password name=password autocomplete=current-password required>")
    if user:
        login = (f"<p class=dim>Signed in as <b>{e(user)}</b>. Enter your password again to approve.</p>"
                 f"<input type=hidden name=username value=\"{e(user)}\">"
                 "<label>Password</label><input type=password name=password autocomplete=current-password required autofocus>")
    sel = form.get("preset", "full")
    appr = form.get("approval", "exec")

    def radio(name, val, label, hint, cur):
        return (f"<label class=opt><input type=radio name={name} value={val}{' checked' if cur == val else ''}>"
                f"<span>{e(label)}<br><small>{e(hint)}</small></span></label>")
    presets = "".join(radio("preset", k, k.capitalize(), v, sel) for k, v in mcpserver.PRESETS.items())
    approvals = "".join(radio("approval", k, {"off": "Never ask", "exec": "Ask before changes (recommended)",
                                               "all": "Ask before every write"}[k], v, appr)
                        for k, v in mcpserver.APPROVALS.items())
    cons = "checked" if form.get("console") else ""
    err = f"<p class=err>{e(error)}</p>" if error else ""
    return _page(
        f"<h1>Let <span class=who>{name}</span> use this Rconsole?</h1>{warn}"
        f"<form method=post class=card>{hidden}{err}"
        f"<p>It will be able to run commands and work with files here as the account you approve with. "
        f"You can switch it off or revoke it any time in <b>Dashboard → AI agents (MCP)</b>.</p>{login}"
        f"<label>What may it do?</label>{presets}"
        f"<label>Approvals</label>{approvals}"
        f"<label class=opt><input type=checkbox name=console value=1 {cons}><span>Also allow Rconsole commands "
        f"(service, expose, vm …; admins only)</span></label>"
        f"<div class=row><button class=go name=decision value=allow type=submit>Allow</button>"
        f"<button name=decision value=deny type=submit formnovalidate>Deny</button></div></form>"
        f"<p class=dim style='margin-top:1rem'>After you approve you are sent back to <span class=who>{e(who)}</span>.</p>")


def authorize(request, session):
    """Handle GET (show the page) and POST (the decision) of ``/oauth/authorize``."""
    from flask import redirect
    src = request.form if request.method == "POST" else request.args
    clean, page_err, redir_err = validate_request(src)
    log.info("oauth authorize %s client=%s redirect=%s ok=%s", request.method, str(src.get("client_id", ""))[:40],
             str(src.get("redirect_uri", ""))[:120], not (page_err or redir_err))
    if page_err:
        return _error_page(page_err)
    cl = clean["client"]
    if redir_err:
        return redirect(back_url(clean, error=redir_err[0], error_description=redir_err[1]), 302)
    sess_user = session.get("username")
    if sess_user and auth.get_user(sess_user) is None:
        sess_user = None
    if request.method != "POST":
        return _form(clean, cl, sess_user)
    if request.form.get("decision") != "allow":
        return redirect(back_url(clean, error="access_denied", error_description="the owner said no"), 303)
    ip = request.remote_addr or "?"
    username = (sess_user or request.form.get("username", "")).strip()
    form = {"preset": request.form.get("preset", "full"), "approval": request.form.get("approval", "exec"),
            "console": bool(request.form.get("console"))}
    ukey, ikey = (ip, username.lower()), (ip, "*")
    wait = max(_throttle.retry_after(ukey), _throttle.retry_after(ikey))
    if wait:
        return _form(clean, cl, sess_user, f"Too many failed attempts. Try again in {wait}s.", form)
    if not auth.verify(username, request.form.get("password", "")):
        _throttle.failure(ukey)
        _throttle.failure(ikey)
        _audit(username[:32], "mcp.oauth.denied", cl["name"], "wrong password", ip, False)
        return _form(clean, cl, sess_user, "Wrong username or password.", form)
    _throttle.success(ukey)
    _throttle.success(ikey)
    fields = {"preset": form["preset"], "approval": form["approval"],
              "console": form["console"] and auth.is_admin(username), "target": "auto"}
    _, err = mcpserver._clean(dict(fields, name="probe", user=username))
    if err:
        return _form(clean, cl, sess_user, err, form)
    code = secrets.token_urlsafe(32)
    with _lock:
        now = time.time()
        for k in [k for k, v in _codes.items() if v["exp"] < now]:
            del _codes[k]
        for k in [k for k, v in _spent.items() if v[1] < now]:
            del _spent[k]
        _codes[_sha(code)] = dict({k: v for k, v in clean.items() if k != "client"}, user=username, fields=fields, exp=now + CODE_TTL, client_name=cl["name"])
        if not cl.get("adhoc"):
            cl["last_used"] = now
            _save()
    _audit(username, "mcp.oauth.approve", cl["name"], f"{form['preset']}/{form['approval']}", ip, True)
    return redirect(back_url(clean, code=code), 303)


# ----------------------------------------------------------------------------------------------- token
def _oerr(code, text, status=400):
    return {"error": code, "error_description": text}, status


def token(form, ip):
    """``POST /oauth/token``. Returns ``(json_dict, status)``."""
    key = (ip or "?", "oauth")
    wait = _token_throttle.retry_after(key)
    if wait:
        return _oerr("slow_down", f"too many failed requests; try again in {wait}s", 429)
    gt = form.get("grant_type", "")
    log.info("oauth token grant=%s client=%s ip=%s", gt, str(form.get("client_id", ""))[:40], ip)
    cl = client(form.get("client_id", ""))
    if cl and cl.get("secret_sha") and not hmac.compare_digest(cl["secret_sha"], _sha(form.get("client_secret", ""))):
        _token_throttle.failure(key)
        log.warning("oauth token refused: wrong or missing client secret")
        return _oerr("invalid_client", "wrong or missing client secret", 401)
    if gt == "authorization_code":
        res = _from_code(form)
    elif gt == "refresh_token":
        got, rec = mcpserver.oauth_refresh(form.get("refresh_token", ""), form.get("client_id", ""))
        res = (got, rec) if got else (None, _oerr("invalid_grant", "that refresh token is no longer valid"))
    else:
        return _oerr("unsupported_grant_type", "use authorization_code or refresh_token")
    got, rec = res
    if not got:
        _token_throttle.failure(key)
        log.warning("oauth token refused: %s", rec[0].get("error_description"))
        return rec
    _token_throttle.success(key)
    if cl:
        with _lock:
            cl["last_used"] = time.time()         # a client that keeps refreshing is not forgotten
            _save()
    access, refresh, ttl = got
    return {"access_token": access, "token_type": "Bearer", "expires_in": ttl, "refresh_token": refresh,
            "scope": SCOPE}, 200


def _from_code(form):
    code, verifier = form.get("code", ""), form.get("code_verifier", "")
    h = _sha(code) if code else ""
    with _lock:
        now = time.time()
        item = _codes.pop(h, None)
        spent = _spent.get(h)
    if spent and spent[1] > now:
        mcpserver.revoke(spent[0])                # a code used twice: assume theft, drop what it made
        return None, _oerr("invalid_grant", "that code was already used")
    if not item or item["exp"] < now:
        return None, _oerr("invalid_grant", "unknown or expired code")
    if form.get("client_id") != item["client_id"]:
        return None, _oerr("invalid_grant", "client mismatch")
    if form.get("redirect_uri") and form["redirect_uri"] != item["redirect_uri"]:
        return None, _oerr("invalid_grant", "redirect_uri mismatch")
    if not _VERIFIER_RE.match(verifier):
        return None, _oerr("invalid_grant", "bad code_verifier")
    want = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    if not hmac.compare_digest(want, item["challenge"]):
        return None, _oerr("invalid_grant", "code_verifier does not match")
    got, rec = mcpserver.oauth_grant(item["client_id"], item["client_name"], item["user"], item["fields"])
    if not got:
        return None, _oerr("invalid_grant", str(rec))
    with _lock:
        _spent[h] = (rec["id"], time.time() + 600)
    _audit(item["user"], "mcp.oauth.token", item["client_name"], f"grant {rec['id']}", "", True)
    return got, rec


def _audit(who, action, target, detail, ip, ok):
    try:
        import dashboard
        dashboard.audit(who, action, target, detail, ip=ip, ok=ok)
    except Exception:                             # noqa: BLE001 - the audit never blocks a sign-in
        pass


# -------------------------------------------------------------------------------------------- HTTP
def register_routes(app):
    from flask import Response, jsonify, request, session

    def cors(resp):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, MCP-Protocol-Version"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def gate():
        if not enabled():
            return Response("Not Found", 404, mimetype="text/plain")
        return None

    @app.route("/.well-known/oauth-protected-resource", methods=["GET", "OPTIONS"], endpoint="mcp_oauth_resource")
    @app.route("/.well-known/oauth-protected-resource/mcp", methods=["GET", "OPTIONS"], endpoint="mcp_oauth_resource2")
    def resource_meta():
        return gate() or cors(jsonify(protected_resource(_base())))

    @app.route("/.well-known/oauth-authorization-server", methods=["GET", "OPTIONS"], endpoint="mcp_oauth_meta")
    @app.route("/.well-known/oauth-authorization-server/mcp", methods=["GET", "OPTIONS"], endpoint="mcp_oauth_meta2")
    def as_meta():
        return gate() or cors(jsonify(server_metadata(_base())))

    def not_post():
        return Response("", 405, headers={"Allow": "POST, OPTIONS"})

    @app.route("/oauth/register", methods=["GET", "POST", "OPTIONS"], endpoint="mcp_oauth_register")
    def reg():
        if (r := gate()):
            return r
        if request.method == "GET":
            return not_post()
        if request.method == "OPTIONS":
            return cors(Response("", 204))
        body, status = register(request.get_json(silent=True), request.remote_addr or "")
        log.info("oauth register status=%s %s", status, body.get("error", ""))
        resp = jsonify(body)
        resp.status_code = status
        return cors(resp)

    @app.route("/oauth/authorize", methods=["GET", "POST"], endpoint="mcp_oauth_authorize")
    def authz():
        return gate() or authorize(request, session)

    @app.route("/oauth/token", methods=["GET", "POST", "OPTIONS"], endpoint="mcp_oauth_token")
    def tok():
        if (r := gate()):
            return r
        if request.method == "GET":
            return not_post()
        if request.method == "OPTIONS":
            return cors(Response("", 204))
        data = request.form if request.form else (request.get_json(silent=True) or {})
        data = dict(data)
        basic = request.authorization
        if basic and basic.type == "basic" and basic.username:      # client_secret_basic (RFC 6749 2.3.1)
            data.setdefault("client_id", unquote(basic.username))
            data.setdefault("client_secret", unquote(basic.password or ""))
        body, status = token({k: str(v) for k, v in data.items()}, request.remote_addr or "")
        resp = jsonify(body)
        resp.status_code = status
        resp.headers["Pragma"] = "no-cache"
        return cors(resp)
