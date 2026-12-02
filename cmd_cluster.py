"""``cluster`` — several Rconsole instances acting as one (see cluster.py and docs/cluster.md).

::

    cluster                      status: head, nodes, combined resources
    cluster nodes                one line per node (state, latency, memory, services)
    cluster init [--unified]     make this node the first node of a new cluster (admin); --unified: one front door
    cluster mode [replicated|unified]   show or change how the cluster works (admin, head only)
    cluster join <url> <key>     join the cluster whose head (or any node) is at <url> (admin)
    cluster key                  show the cluster key (admin; whoever has it controls every node)
    cluster leave                leave the cluster; this node keeps its data as a standalone copy (admin)
    cluster promote              make this node the head (admin)
    cluster kick <node>          remove a node (admin, head only)
    cluster run <node|auto> <cmd…>    run one command on another node (auto: the one with the most room), as you
    cluster shell <node|auto> [host|vm|vm:<id>]   interactive terminal on another node
    cluster sync                 reconcile with every node right now
"""

import commands

USAGE = __doc__.split("::", 1)[1].strip("\n")


def _mb(b):
    return "?" if not b else f"{b / 1048576:.0f} MB" if b < 1 << 30 else f"{b / (1 << 30):.1f} GB"


def _ago(s):
    return "now" if s is None or s < 5 else f"{s}s ago" if s < 120 else f"{s // 60}m ago"


def _status():
    import cluster
    st = cluster.status()
    if not st["enabled"]:
        return ("This node is not in a cluster.\n\n"
                "  cluster init            start a new one here (then add nodes with `cluster join`)\n"
                "  cluster join <url> <key>  join an existing one\n\nSee docs/cluster.md.")
    t = st["totals"]
    lines = [f"Cluster · this node: {st['name']}{' (head)' if st['is_head'] else ''} · head: {st['head']} · epoch {st['epoch']}"
             f" · mode: {st.get('mode', 'replicated')}",
             f"  key     : fingerprint {st.get('key_fp', '?')} (every node must show the same)",
             f"  backup  : {st.get('backup', 'none')}",
             f"  nodes   : {t['up']}/{t['nodes']} up",
             f"  memory  : {_mb(t['ram_used'])} used of {_mb(t['ram'])} combined",
             f"  cpu     : {t['cpus']} CPUs combined",
             f"  disk    : {_mb(t['disk_used'])} of {_mb(t['disk'])}",
             f"  services: {t['svc']} running across the cluster",
             f"  data    : {'in step with every node' if st['synced'] else 'catching up'}"]
    f = st.get("files") or {}
    if f.get("enabled"):
        lines.append(f"  files   : {f['files']} tracked, {f['pending']} waiting, {f['fetched']} fetched, {f['conflicts']} conflicts")
    for w in st["warnings"]:
        lines.append(f"  ! {w}")
    return "\n".join(lines) + "\n\n" + _nodes(st)


def _nodes(st=None):
    import cluster
    st = st or cluster.status()
    if not st["enabled"]:
        return "not in a cluster"
    rows = []
    for n in st["nodes"]:
        m = n["metrics"] or {}
        mem = f"{_mb(m.get('mem'))}/{_mb(m.get('mem_total'))}" if m.get("mem_total") else "-"
        rtt = "self" if n["self"] else (f"{n['rtt']} ms" if n["rtt"] is not None else "-")
        role = "head" if n["head"] else "member"
        dot = {"up": "●", "suspect": "◐", "down": "○"}.get(n["state"], "○")
        rows.append(f"{dot} {n['name']:<14} {role:<7} {n['state']:<8} {rtt:<8} mem {mem:<14} svc {m.get('svc', '-'):<3} "
                    f"{','.join(n['tags'])}" + (f"  ! {n['err']}" if n.get("err") and n["state"] != "up" else ""))
    return "\n".join(rows)


def _resolve(name):
    """``auto`` means the node with the most free capacity."""
    if name != "auto":
        return name
    import clusterunified
    return clusterunified.best()


@commands.command("cluster")
def cmd_cluster(ctx, args):
    import cluster
    sub = args[0].lower() if args else "status"
    rest = args[1:]
    admin = ctx["is_admin"]
    if sub in ("help", "-h", "--help"):
        return USAGE
    if sub in ("status", "info"):
        return _status()
    if sub in ("nodes", "ls", "list"):
        return _nodes()
    if sub in ("init", "join", "key", "leave", "promote", "kick") and not admin:
        return f"cluster {sub}: only admins can do that."
    if sub == "mode":
        import clusterunified
        if not rest:
            return (f"cluster mode: {clusterunified.mode()}\n"
                    "  replicated  every node keeps its own full copy and serves it\n"
                    "  unified     the head is the only front door; members forward to it and take their config from it")
        if not admin:
            return "cluster mode: only admins can change it."
        return f"cluster: {clusterunified.set_mode(rest[0])[1]}"
    if sub == "init":
        uni = "--unified" in rest
        ok, res = cluster.init(mode="unified" if uni else None)
        if not ok:
            return f"cluster: {res}"
        return (f"Cluster created ({'unified' if uni else __import__('clusterunified').mode()} mode); this node ({cluster.my_name()}) is the head.\n\n"
                f"Key (keep it secret: it controls every node):\n  {res}\n\n"
                "Add a node, on the other instance:\n"
                f"  cluster join {cluster.my_url()} {res}\n"
                "or, for a Render service, set these environment variables and deploy:\n"
                f"  RCONSOLE_CLUSTER_KEY={res}\n  RCONSOLE_CLUSTER_JOIN={cluster.my_url()}")
    if sub == "join":
        if len(rest) < 2:
            return "usage: cluster join <url> <key>"
        ok, msg = cluster.join(rest[0], rest[1])
        return f"cluster: {msg}"
    if sub == "key":
        return cluster.key() or "cluster: this node is not in a cluster"
    if sub == "leave":
        return f"cluster: {cluster.leave()[1]}"
    if sub == "promote":
        if not cluster.enabled():
            return "cluster: this node is not in a cluster"
        cluster.promote()
        return f"cluster: {cluster.my_name()} is now the head (epoch {cluster.epoch()})."
    if sub == "kick":
        if not rest:
            return "usage: cluster kick <node>"
        return f"cluster: {cluster.kick(rest[0])[1]}"
    if not cluster.enabled():
        return "cluster: this node is not in a cluster (see `cluster`)"
    if sub == "sync":
        n = 0
        for p in cluster.peer_list():
            p.last_sync = 0
            p.last_fs_sync = 0
            p.wake.set()
            n += 1
        return f"cluster: reconciling with {n} node(s) now; `cluster` shows when data is in step."
    if sub == "run":
        if len(rest) < 2:
            return "usage: cluster run <node> <command…>"
        node, cmd = _resolve(rest[0]), ctx.get("raw", "").split(None, 3)
        cmd = " ".join(cmd[3:]) if len(cmd) > 3 else " ".join(rest[1:])
        if node is None:
            return "cluster: no node is up that can take it"
        if node == cluster.my_name():
            return "cluster: that is this node; just run the command."
        import clusterexec
        r = clusterexec.run_remote(node, ctx["username"], cmd)
        return f"[{node}] " + (r.get("error") and f"error: {r['error']}" or (r.get("output") or "(no output)"))
    if sub == "shell":
        if not rest:
            return "usage: cluster shell <node> [host|vm|vm:<id>]"
        node = _resolve(rest[0])
        if node is None:
            return "cluster: no node is up that can take it"
        if node == cluster.my_name():
            return "cluster: that is this node; use `shell` (admins) or `vm shell`."
        if cluster.get_peer(node) is None:
            return f"cluster: no node called '{node}' (see `cluster nodes`)"
        tgt = rest[1] if len(rest) > 1 else ""
        if tgt and tgt != "host" and not (tgt == "vm" or tgt.startswith("vm:")):
            return "usage: cluster shell <node> [host|vm|vm:<id>]"
        if tgt == "host" and not admin:
            return "cluster: the host shell is for admins; omit it to open your own system there."
        return {"pty": True, "cmd": f"@node:{node}" + (f":{tgt}" if tgt else "")}
    return f"cluster: unknown subcommand '{sub}'\n\n{USAGE}"
