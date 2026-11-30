"""Reaching *another* node on purpose: ``cluster run``, ``cluster shell`` and apps that live elsewhere.

Everything here is opt-in: a command, a terminal tab or a request only leaves the node you are on when you
named another node (or an exposed app lives on one). Each costs one hop over a pooled, sealed connection.

* ``run_remote``  - one non-interactive command as the same user on a peer (the peer enforces the same
  host/system rules it would for a local command).
* ``relay_pty``   - a terminal tab whose shell runs on a peer. The browser still talks to the node it
  opened; that node relays keystrokes and output over one sealed websocket. The shell itself lives on the peer,
  so closing the browser does not end it.
* ``remote_proxy``- an exposed app whose port is on another node: the request is carried there and the
  answer carried back (see ``app._named_proxy``).
"""
import json
import os
import struct
import threading
import time
from urllib.parse import urlsplit

import clusterio
import cluster


# ------------------------------------------------------------------ run
def run_remote(node, user, cmd, timeout=120):
    p = cluster.get_peer(node)
    if p is None or p.state() == "down":
        return {"error": f"node '{node}' is not available"}
    try:
        r = clusterio.call(cluster.keys(), cluster.my_name(), p.url, "run", {"user": user, "cmd": cmd},
                           timeout=(5, timeout))
        r.read_all()
        return r.meta
    except (clusterio.PeerError, clusterio.ClusterAuthError) as e:
        return {"error": str(e)}


@cluster.op("run")
def _op_run(meta, body, node):
    import auth
    import interp
    import state
    user, cmd = str(meta.get("user") or ""), str(meta.get("cmd") or "")
    if auth.get_user(user) is None:
        raise cluster.OpError("no such user on this node", 404)
    sess = state.get_session(user) or state.new_session(user)
    tab = state.ensure_tab(sess, user, "cluster-run")
    res = interp.process(tab, user, auth.is_admin(user), user, cmd)
    tab["gen"] = None
    if not isinstance(res, dict):
        res = {"output": res}
    if res.get("pty"):
        return {"output": "that command is interactive: use `cluster shell <node>` instead", "cwd": tab["cwd"]}, None
    out = {"output": res.get("output") or "", "cwd": tab["cwd"]}
    if res.get("choice"):
        out["output"] = (out["output"] + "\n" if out["output"] else "") + "(that node needs you to choose a system: `vm use <n>` there)"
    return out, None


# ------------------------------------------------------------------ app proxy
_HOP = {"host", "connection", "keep-alive", "transfer-encoding", "upgrade", "content-length", "te", "trailer"}


def remote_proxy(node, name, rest, request, label):
    """Carry the current Flask ``request`` to ``node`` and return a ``(status, headers, body)`` triple."""
    p = cluster.get_peer(node)
    if p is None or p.state() == "down":
        return 502, [], b"the node this app runs on is not reachable right now"
    meta = {"name": name, "rest": rest, "method": request.method, "qs": request.query_string.decode("latin-1"),
            "headers": [[k, v] for k, v in request.headers.items() if k.lower() not in _HOP],
            "host": request.host, "scheme": request.scheme, "ip": request.remote_addr or ""}
    data = request.get_data()
    try:
        r = clusterio.call(cluster.keys(), cluster.my_name(), p.url, "proxy", meta,
                           clusterio.chunked(data) if data else None, timeout=(5, 60))
        body = r.read_all()
    except (clusterio.PeerError, clusterio.ClusterAuthError) as e:
        return 502, [], f"cluster hop failed: {e}".encode()
    return int(r.meta.get("status") or 502), r.meta.get("headers") or [], body


def make_proxy_op(app):
    """Register the ``proxy`` op, which replays a carried request against this node's own proxy view."""
    import flask

    @cluster.op("proxy")
    def _op_proxy(meta, body, node):
        name = str(meta.get("name") or "")
        rest = str(meta.get("rest") or "")
        data = b"".join(body)
        path = f"/{name}/{rest}"
        with app.test_request_context(path, method=meta.get("method", "GET"), query_string=meta.get("qs", ""),
                                      headers=[tuple(h) for h in meta.get("headers") or []], data=data,
                                      base_url=f"{meta.get('scheme', 'http')}://{meta.get('host', 'localhost')}",
                                      environ_overrides={"REMOTE_ADDR": meta.get("ip") or "127.0.0.1"}):
            flask.g.cluster_local = True
            resp = app.view_functions["proxy_named_rest"](name=name, rest=rest) if rest else \
                app.view_functions["proxy_named"](name=name)
            resp = app.make_response(resp)
            payload = resp.get_data()
            heads = [[k, v] for k, v in resp.headers.items() if k.lower() not in _HOP and k.lower() != "content-encoding"]
            return {"status": resp.status_code, "headers": heads}, clusterio.chunked(payload) if payload else None


# ------------------------------------------------------------------ sealed websocket (terminal relay)
class Chan:
    """One direction pair of AES-GCM message protection over a websocket."""

    def __init__(self, enc, nonce_hex, send_dir):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self.aes = AESGCM(enc)
        self.aad = f"WS|{nonce_hex}".encode()
        self.tx, self.rx = 0, 0
        self.send_dir, self.recv_dir = send_dir, 1 - send_dir

    @staticmethod
    def _n(d, i):
        return bytes([d]) + b"\0\0\0" + struct.pack(">Q", i)

    def seal(self, text):
        ct = self.aes.encrypt(self._n(self.send_dir, self.tx), text.encode("utf-8", "replace"), self.aad)
        self.tx += 1
        return ct

    def open(self, data):
        if isinstance(data, str):
            data = data.encode("latin-1")
        pt = self.aes.decrypt(self._n(self.recv_dir, self.rx), data, self.aad)
        self.rx += 1
        return pt.decode("utf-8", "replace")


class SealedWS:
    """Makes a sealed websocket look like the plain one ``ptyhost.attach`` expects (``send``/``receive``)."""

    def __init__(self, ws, chan):
        self.ws, self.chan = ws, chan

    def send(self, text):
        self.ws.send(self.chan.seal(text))

    def receive(self, timeout=None):
        data = self.ws.receive(timeout=timeout)
        if data is None:
            return None
        return self.chan.open(data)


def serve_pty(ws, args):
    """Server side of ``/_cluster/pty`` (``args``: the query string values). Runs until the socket closes."""
    import auth
    import ptyhost
    import sandbox
    import state
    keys = cluster.keys()
    try:
        node, nh, ts = clusterio.verify_request(keys, "WS", "/_cluster/pty", {
            "X-RC-Node": args.get("n", ""), "X-RC-Ts": args.get("ts", ""), "X-RC-N": args.get("nh", ""),
            "X-RC-Sig": args.get("sig", "")})
    except clusterio.ClusterAuthError:
        return
    chan = Chan(keys[0], nh, 1)
    sws = SealedWS(ws, chan)
    try:
        first = json.loads(sws.receive(timeout=10) or "{}")
        user, tab_id = str(first["user"]), str(first["tab"])[:64]
        target = str(first.get("target") or ("host" if auth.is_admin(user) else "vm"))
        cols, rows = int(first.get("cols", 80)), int(first.get("rows", 24))
        if auth.get_user(user) is None:
            return sws.send("\r\n\x1b[31m[rconsole] no such user on this node\x1b[0m\r\n")
        sess = state.get_session(user) or state.new_session(user)
        tab = state.ensure_tab(sess, user, tab_id)
        try:
            sandbox.resolve_target(user, target)
        except sandbox.NeedVmChoice:
            return sws.send("\r\n\x1b[31m[rconsole] no system installed here yet: run `vm install` on this node\x1b[0m\r\n")
        except sandbox.SandboxError as e:
            return sws.send(f"\r\n\x1b[31m[rconsole] {e}\x1b[0m\r\n")
        ptyhost.attach(sws, user, f"cl-{tab_id}", f"@{target}", tab["cwd"], cols, rows)
    except (KeyError, ValueError, TypeError):
        return
    except sandbox.SandboxError as e:
        try:
            sws.send(f"\r\n\x1b[31m[rconsole] {e}\x1b[0m\r\n")
        except Exception:
            pass
    except Exception:
        return


def relay_pty(ws, node, user, tab_id, target, cols, rows):
    """Client side: connect the browser's websocket ``ws`` to a shell on ``node``. Blocks until either closes."""
    import simple_websocket
    p = cluster.get_peer(node)
    if p is None or p.state() == "down":
        ws.send(f"\r\n\x1b[31m[rconsole] node '{node}' is not available\x1b[0m\r\n")
        return
    keys = cluster.keys()
    ts = str(int(time.time()))
    nh = os.urandom(12).hex()
    sig = clusterio.sign(keys[1], "WS", "/_cluster/pty", cluster.my_name(), ts, nh)
    u = urlsplit(p.url)
    wsurl = f"{'wss' if u.scheme == 'https' else 'ws'}://{u.netloc}/_cluster/pty"
    from urllib.parse import urlencode
    wsurl += "?" + urlencode({"n": cluster.my_name(), "ts": ts, "nh": nh, "sig": sig})
    try:
        peer = simple_websocket.Client(wsurl)
    except Exception as e:
        ws.send(f"\r\n\x1b[31m[rconsole] cannot reach {node}: {e}\x1b[0m\r\n")
        return
    chan = Chan(keys[0], nh, 0)
    done = threading.Event()

    def up():            # browser -> peer
        try:
            while not done.is_set():
                msg = ws.receive(timeout=0.5)
                if msg is None:
                    continue
                peer.send(chan.seal(msg))
        except Exception:
            pass
        finally:
            done.set()

    try:
        peer.send(chan.seal(json.dumps({"user": user, "tab": tab_id, "target": target, "cols": cols,
                                        "rows": rows})))
        t = threading.Thread(target=up, daemon=True)
        t.start()
        while not done.is_set():
            data = peer.receive(timeout=0.5)
            if data is None:
                continue
            ws.send(chan.open(data))
    except Exception:
        pass
    finally:
        done.set()
        try:
            peer.close()
        except Exception:
            pass
