# AI agents over MCP

Rconsole can act as an [MCP](https://modelcontextprotocol.io) server. Claude Code, OpenCode, Codex and any other MCP
client can then work **inside your Rconsole**: run commands, read, write, edit and search files and, if you allow it,
use Rconsole's own commands (`service`, `expose`, `vm`). You decide who gets in, what they may do, and you see
everything in **Dashboard → AI agents (MCP)**.

## Set it up in two minutes

1. Switch it on: **Dashboard → AI agents (MCP) → MCP server**, or `sudo mcp on`, or `RCONSOLE_MCP=1`.
   While it is off, `/mcp` answers 404 like any unknown page.
2. Make a token: **New token**, or `sudo mcp new laptop --user agent --preset full`. The secret
   (`rcm_xxxxxxxx.…`) is shown **once**. Only a hash is stored.
3. Give it to the agent. The address is `https://<your-rconsole>/mcp` and the header is
   `Authorization: Bearer <token>`:

```bash
# Claude Code
claude mcp add --transport http rconsole https://your.app/mcp --header "Authorization: Bearer rcm_..."
# Anything that only speaks stdio (for example Claude Desktop): bridge it
npx -y mcp-remote https://your.app/mcp --header "Authorization: Bearer rcm_..."
```

```json
// OpenCode (opencode.json)
{ "mcp": { "rconsole": { "type": "remote", "url": "https://your.app/mcp",
                         "headers": { "Authorization": "Bearer rcm_..." } } } }
```

```toml
# Codex (~/.codex/config.toml)
[mcp_servers.rconsole]
url = "https://your.app/mcp"
http_headers = { Authorization = "Bearer rcm_..." }
```

The agent should call `rconsole_info` first: it says who the token acts as, where commands run and what is allowed.
Web connectors that only support OAuth (the claude.ai website's custom connectors) are not supported in this version;
use a client that can send a header, or the bridge above.

## What a token can do

| Setting | Choices |
|---|---|
| **Account** | The token acts as one account and never as more. A **normal account** runs inside its own VM and cannot see the host. An admin token can reach the host. |
| **Preset** | `read`: list, read, search; only read-only commands run. `edit`: also write and edit files. `full`: also run any command (`bash`, background jobs). |
| **Approval** | `exec` (default): commands that change something wait for your *Approve*. `all`: file writes too. `off`: never ask. |
| **Runs on** | `auto` (the account's usual system), `host`, or one VM (`vm:alpine`). |
| **Rconsole commands** | Optional `rconsole` tool: `service`, `expose`, `unexpose`, `vm`, `jobs`, `jobout`, `jobtail`, `kill`, `storage`, `keepalive`. The same approval rules apply to the ones that change things. |
| **Lasts** | 1, 7, 30 (default), 90, 365 days or never. |
| **More limits** | Only from certain IP addresses or ranges; calls per minute (default 60). |

Tools: `bash`, `bash_output`, `bash_kill`, `read`, `write`, `edit`, `grep`, `glob`, `ls`, `rconsole_docs`,
`rconsole_info` and, if enabled, `rconsole`. There are no web tools (not needed by an agent that already has its
own, and one less way to reach your internal network).

## Approvals

A call that needs approval does not run. The agent is told *approval pending* and the request shows up under **Waiting
for your approval** (also `sudo mcp pending`). **Approve** lets that exact call run once within 10 minutes; the agent
retries the identical call. **Deny** refuses it and stops the same call for two minutes. A call waits up to
`RCONSOLE_MCP_APPROVAL_WAIT` seconds (default 20) for your answer before it returns, so a quick tap on your phone
is enough for most commands.

## Safety, in plain words

- **Off by default**, and the endpoint hides itself (404) while off.
- **Header tokens only**, never in the address (those end up in logs). 256-bit random, hashed at rest, shown once,
  expiring. Wrong guesses are throttled per address. A browser from another website cannot call it.
- **Least privilege**: bind a token to a normal account (`sudo suser agent`) and the worst case is that account's VM.
  The dashboard labels each token low, medium or high risk and asks twice before a *full / never ask / host* token.
- **Always blocked, for every token**: destructive host commands (`rm -rf /`, disk writes, ...), the server's secret
  files and data folder, `sudo`, and any `rconsole` use of accounts, tokens, updates, backups, environment variables,
  the cluster or `mcp` itself. Commands that look like they read the server's secrets always need your approval,
  even with approval `off`. This text check is a second line of defence; the real ones are approval and giving
  the token an account with its own VM.
- **Audited**: every call and refusal is listed with the token's name (commands are shown with obvious secrets
  masked, results are not stored) and goes to the Activity log.
- **Prompt injection**: anything the agent reads (a web page, a file, command output) can contain instructions meant
  to steer it. Approval is the defence that does not depend on the agent noticing.
- **Revoke** one token or all of them at any time; it stops working at once and its waiting requests are dropped.
  Deleting an account deletes its tokens.

## Notes

- Tokens live in `data/mcp.json` (hashes only). With [backups](backup.md) set up, every token change is uploaded to your
  backup repo **immediately**, and a restart on a fresh disk restores the tokens. Without backups, a host whose disk is
  wiped on restart (Render free) loses its tokens; the dashboard warns about it. Usage counters (last used, calls) are
  kept apart and are not backed up.
- In a [cluster](cluster.md) every node answers `/mcp`; tokens are per node (in unified mode members forward to the head).
- Commands run with a 60 s default timeout (600 max). Use `background: true` for servers and watchers, then
  `bash_output`.
- Files an agent wrote through MCP are ordinary files of the account: they follow [repo storage](repo-storage.md)
  and backups like everything else.
- Limits: JSON responses only (no server-sent streams), no sessions, no OAuth.
