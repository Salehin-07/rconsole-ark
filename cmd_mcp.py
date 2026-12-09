"""``mcp`` - let AI agents (Claude Code, Codex, OpenCode, ...) work in this Rconsole through tokens you control.

::

    sudo mcp                       status: on/off, the address to give the agent, tokens, what waits for approval
    sudo mcp on | off              switch the MCP server on or off (off: /mcp answers 404)
    sudo mcp new <name> [options]  make a token; the secret is shown ONCE
        --user <account>           the account it acts as (default: you). A normal account = confined to its own VM
        --preset read|edit|full    read (default): look and search; edit: also write files; full: also run commands
        --approval off|exec|all    ask you before changes: exec (default) = commands, all = also file writes
        --days 1|7|30|90|365|0     how long it lasts (default 30; 0 = never)
        --target auto|host|vm:<n>  where its commands run (default auto: the account's usual system)
        --console                  also allow the `rconsole` tool (service, expose, vm ... commands)
        --ip <address/range>       only accept it from here (repeat for several)
        --rate <n>                 calls per minute (default 60)
    sudo mcp list                  every token (never the secret)
    sudo mcp revoke <id>|--all     delete a token / every token; it stops working at once
    sudo mcp pending               calls waiting for your approval
    sudo mcp approve <id>          let that one call run (valid for 10 minutes, once)
    sudo mcp deny <id>

The dashboard (Dashboard > AI agents (MCP)) does all of this with buttons and shows the latest calls.
"""
import time

import commands
import dashboard
import mcpserver as m


def _when(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "never"


def _row(t):
    state = "expired" if t["expired"] else ("on" if t["enabled"] else "off")
    return (f"  {t['id']}  {t['name']:<18} {t['user']:<12} {t['preset']:<5} approval={t['approval']:<4} "
            f"target={t['target']:<8} risk={t['risk']:<6} {state}"
            f"{' +console' if t['console'] else ''}  expires {_when(t['expires'])}  used {t['calls']}x")


def _status():
    toks = m.list_tokens()
    pend = m.pending()
    lines = ["MCP server: " + ("ON" if m.enabled() else "off  (turn on: sudo mcp on)"),
             "  address   : <your Rconsole address>/mcp   (header: Authorization: Bearer <token>)",
             f"  tokens    : {len(toks)}",
             f"  waiting   : {len(pend)} call(s) for your approval" + ("  (sudo mcp pending)" if pend else "")]
    if toks:
        lines.append("")
        lines += [_row(t) for t in toks]
    return "\n".join(lines)


def _flag(args, name, default=None, many=False):
    out = []
    i = 0
    while i < len(args):
        if args[i] == name and i + 1 < len(args):
            out.append(args[i + 1])
            i += 2
        else:
            i += 1
    if many:
        return out
    return out[-1] if out else default


@commands.command("mcp")
def cmd_mcp(ctx, args):
    sub = args[0].lower() if args else "status"
    rest = args[1:]
    actor = ctx["username"]
    if sub in ("status", "info"):
        return _status()
    if sub in ("on", "off"):
        import settings
        ok, msg, _r = settings.set_values({"RCONSOLE_MCP": "1" if sub == "on" else "0"}, actor)
        dashboard.audit(actor, "mcp." + sub, "mcp", "via sudo mcp", ok=ok)
        return ("MCP server is " + sub + ".") if ok else f"mcp: {msg}"
    if sub in ("list", "ls"):
        toks = m.list_tokens()
        return "\n".join(_row(t) for t in toks) if toks else "No tokens. Make one: sudo mcp new <name>"
    if sub in ("new", "create", "add"):
        # the first plain word that is not a flag value is the name
        flags = {"--user", "--preset", "--approval", "--days", "--target", "--ip", "--rate"}
        name = next((a for i, a in enumerate(rest) if not a.startswith("--") and (i == 0 or rest[i - 1] not in flags)), None)
        if not name:
            return "usage: sudo mcp new <name> [--user U] [--preset read|edit|full] [--approval off|exec|all] [--days N] [--target T] [--console] [--ip CIDR] [--rate N]"
        fields = {"name": name, "user": _flag(rest, "--user", actor), "preset": _flag(rest, "--preset", "read"),
                  "approval": _flag(rest, "--approval", "exec"), "console": "--console" in rest,
                  "target": _flag(rest, "--target", "auto"), "ips": _flag(rest, "--ip", many=True),
                  "rate": _flag(rest, "--rate", 60)}
        token, res = m.create_token(actor, fields, _flag(rest, "--days", 30))
        dashboard.audit(actor, "mcp.token.create", name, "created via sudo mcp" if token else str(res), ok=bool(token))
        if not token:
            return f"mcp: {res}"
        note = ""
        if res["risk"] == "high":
            note = ("\n  WARNING: risk HIGH (full rights on the host with no approvals). Prefer --approval exec, or an "
                    "account with its own VM.")
        on = "" if m.enabled() else "\n  The MCP server is off: run `sudo mcp on` before an agent can connect."
        return (f"Token '{name}' for {res['user']} ({res['preset']}, approval {res['approval']}, risk {res['risk']}).\n"
                f"  {token}\n"
                "  Copy it now: it is shown only once and cannot be recovered (revoke and make a new one if lost)."
                f"{note}{on}\n"
                "  Claude Code:  claude mcp add --transport http rconsole <address>/mcp --header \"Authorization: Bearer <token>\"")
    if sub in ("revoke", "rm", "delete"):
        if "--all" in rest:
            return f"Revoked {m.revoke(None)} token(s)."
        if not rest:
            return "usage: sudo mcp revoke <id> | --all"
        n = m.revoke(rest[0])
        dashboard.audit(actor, "mcp.token.revoke", rest[0], "via sudo mcp", ok=bool(n))
        return "Token revoked." if n else f"mcp: no token '{rest[0]}'"
    if sub == "pending":
        p = m.pending()
        if not p:
            return "Nothing is waiting for approval."
        return "\n".join(f"  {x['id']}  {x['token']} ({x['user']})  {x['tool']}: {x['summary']}" for x in p) + \
            "\n\nsudo mcp approve <id>  /  sudo mcp deny <id>"
    if sub in ("approve", "deny"):
        if not rest:
            return f"usage: sudo mcp {sub} <id>   (ids: sudo mcp pending)"
        ok, msg = m.decide(rest[0], sub == "approve")
        dashboard.audit(actor, "mcp." + sub, rest[0], msg, ok=ok)
        return msg if ok else f"mcp: {msg}"
    return "usage: sudo mcp [status|on|off|new|list|revoke|pending|approve|deny]  (see: help mcp)"
