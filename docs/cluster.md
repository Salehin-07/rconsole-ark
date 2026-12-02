# Cluster: several instances, one console

Join two or more Rconsole instances (three free Render accounts, a Render service and a VPS, ...) into one
**cluster**. Open *any* of them and you see the same accounts, settings, services, exposed apps and files. Their
memory and CPU add up, a free host that sleeps can be kept awake by a host that does not, and a service can move to
another node when its node dies.

```
   Render account 1          Render account 2              your VPS
  ┌───────────────┐         ┌───────────────┐         ┌────────────────┐
  │  alpha (head) │◄───────►│    bravo      │◄───────►│    charlie     │
  │  512 MB, 0.1  │         │  512 MB, 0.1  │         │  4 GB, 2 CPU   │
  └───────────────┘         └───────────────┘         └────────────────┘
        full local copy of accounts, settings, services, apps and files on each
```

## Two modes: replicated and unified

| | **replicated** (default) | **unified** (v1.6.1) |
|---|---|---|
| Open any node's URL | that node serves its own full copy | **the head's console**, whichever address you typed |
| Where config lives | on every node, merged (newest change wins) | **on the head only**, copied one way to members; a member's copy is overwritten |
| Latency | zero extra: the request never leaves the node | one hop member → head for requests that arrive at a member (stream, keep-alive pool); none when you use the head's address |
| Where work runs | where you put it | the head **places it** on the node with the most free capacity |
| Pick it when | nodes are far apart, or any node must keep working alone | you want one machine's worth of address, config and control, with more compute behind it |

Choose at creation: `cluster init --unified`, or `RCONSOLE_CLUSTER_MODE=unified` on the node that founds the
cluster; change later with `cluster mode unified|replicated` (admin, on the head). Members learn the mode from
the head, so only the head needs it.

**What "unified" does**

* **One address.** A member forwards every page, API call, upload, download, terminal (websocket) and app request to
  the head and returns the head's answer unchanged: same login, same files, same apps, same URL path. The head
  sees the real client address (carried in a signed header; only a holder of the cluster key can set it).
  A member itself answers only `/healthz` (so platform health checks and keep-alive still work), `/static`,
  node-to-node traffic and **public** apps that live on that very node.
* **The head controls everything.** Accounts, passwords, settings, services and exposures are copied head → members
  and never back; edit them through any address (you are on the head) and every node follows within seconds.
  Files still sync both ways, because a service on a member writes files the head must see.
* **Compute adds up.** `service add` of a **host** service has no `--node`? It becomes `--node auto --failover`:
  placed on the node with the most free RAM (scaled by CPUs, lowered by busy CPU). The head keeps a 128 MB reserve
  because it carries every request, so it only gets work when the others are fuller. `cluster run auto <cmd>` and
  `cluster shell auto` do the same for one-off commands and terminals; `cluster` shows the combined RAM/CPU/disk.
  Services that run in a system (`--vm`) stay where the system is (systems are per node); give them `--node auto`
  to let them move to a node that has that system.
* **If the head dies.** With three or more nodes a member is promoted automatically and becomes the front door;
  with two, run `cluster promote` on the survivor. While no head answers, a member shows a self-refreshing
  "waking up" page (503). Sessions are signed per node, so after a head change you log in once more, unless every
  node has the same `RCONSOLE_SECRET`.

Trade-offs, honestly: members cost an extra hop for what you open through them (the head's own address is as fast as
ever); the head's 0.1 CPU is the front door, so keep heavy work off it (that is what placement is for); a member that
cannot reach the head cannot serve the console.

## Remembering the cluster

A node keeps its cluster (key, roster, mode, who is head) in `cluster.json`. On hosts without a disk that file
disappears at every redeploy, so Rconsole makes sure the cluster is remembered anyway:

* **Backup repository.** `cluster.json` travels inside the encrypted backup, and a backup is pushed a few seconds after
  anything about the cluster changes. On a blank disk the restore tries the node's own branch
  (`<branch>-<node>`) before the plain one and puts the cluster back before anything starts.
* **One repository for everyone.** If the head has a backup repository (`RCONSOLE_BACKUP_URL` + token +
  passphrase), members that have none of their own use it automatically, in replicated and unified mode alike, each
  writing its own branch. A changed token or passphrase on the head reaches them within a heartbeat; `cluster` shows
  `backup: head's repo`. A node with its own `RCONSOLE_BACKUP_*` keeps it. Only encrypted git repositories are shared.
* **No backup repository?** Give the head `RCONSOLE_CLUSTER_KEY` and the same `RCONSOLE_CLUSTER_NAME` (Render's service
  name is used if you set none). If it comes back blank, the first member that reaches it re-seeds it with the roster,
  accounts, settings and services it holds. Without a key in the environment and without a backup there is nothing to
  recover from: `cluster init` makes a new key.
* **Joining with a key.** The key you pass to `cluster join` wins over an older `RCONSOLE_CLUSTER_KEY` for as long as
  that variable is unchanged. If a node is refused, the message shows both key fingerprints; they must match.

## How it stays fast

**The request path never leaves the node you are on.** Every node keeps a *full local copy* of everything you can
see and syncs it with the others in the background. Reading a file, running a command, opening the dashboard,
logging in: all local, so they are exactly as fast as on a single instance. (Measured on three real nodes: median
latency of file listing, saving a file and running a command is the same with and without a cluster.)

Only things you aim at *another* node cost one network hop, over a pooled keep-alive connection: `cluster run`,
`cluster shell`, and an exposed app that lives on another node. Which node is closest to you is shown in the node
switcher in the console menu (measured from your browser).

## Set it up

You need the **address** of each instance that the *other* instances can reach (Render sets it for you; a VPS needs
`RCONSOLE_CLUSTER_URL`), and one shared **key**.

1. On the first instance (it becomes the **head**), run `cluster init` as an admin. It prints a key and the exact
   variables for the others. Or set `RCONSOLE_CLUSTER_KEY` yourself (at least 24 random characters) and deploy:
   with no `RCONSOLE_CLUSTER_JOIN` it founds the cluster.
2. On every other instance, set two environment variables and deploy:

   ```
   RCONSOLE_CLUSTER_KEY=<the key>
   RCONSOLE_CLUSTER_JOIN=https://my-head.onrender.com
   ```

   (or run `cluster join <url> <key>` in a console). The node joins, **copies the cluster's accounts, settings,
   services and files**, and starts syncing. Anything it held before (a default account, old files that clash) is
   replaced by the cluster's version, except files that exist only on this node, which are kept and shared.
3. Put `RCONSOLE_CLUSTER_JOIN` on **every** node, the first one included (list the others), so a node that loses its
   disk, which happens on every Render free redeploy, recovers everything from the rest. On the first node also set
   `RCONSOLE_CLUSTER_ROLE=head`: it then joins whoever answers, and founds a new cluster only if nobody in the list
   does for 45 seconds.

`cluster` shows the state; the dashboard has a **Cluster** page with the same, plus graphs of each node's memory
and CPU, a button to open any node already logged in, and the join instructions.

### Mixing Render and a VPS

Each node describes itself with **tags**: a Render free service is `render, ephemeral, sleeps`, a VPS is
`vps, persistent, always-on` (adjust with `RCONSOLE_CLUSTER_TAGS`, `name` adds and `-name` removes). Then:

| You want | Say |
|---|---|
| A bot that must never sleep | `service add bot --host --need always-on python bot.py` (runs on a node tagged `always-on`) |
| The roomiest node, whichever it is | `service add job --host --node auto ...` |
| A specific node | `service add site --host --node bravo ...` |
| It to survive its node dying | add `--failover` (implied by `--node auto` and `--need`) |

Without `--node` a service runs **on the node you are on** (no hop). The VPS also keeps the Render nodes awake:
the nodes heartbeat each other every few seconds, and a request is what stops Render's free tier sleeping. A VPS
has no such limits, so heavy or always-on work belongs there; the Render nodes stay useful as extra memory, extra
CPU and as copies of your data.

## What is shared, and how

| Shared | How | Notes |
|---|---|---|
| Accounts, passwords, admin flags | replicated (per key, newest change wins) | one password everywhere; every node adopts the head's password pepper when it joins |
| Settings (dashboard, env overrides) | replicated | except settings that describe one machine: port, threads, public URL, keep-alive, storage mode, `RCONSOLE_CLUSTER_*` |
| Services and exposed apps | replicated; each runs on **one** node (its `node`) | start/stop/remove from any node; `service logs` fetches from the owning node |
| Files | replicated, content pulled on demand | the workspace, and `/home`, `/srv`, `/data` of a system that exists on both nodes |
| Linux systems (rootfs) | **not** shared | install the same system on each node you want to run it on |
| Sessions, terminals, processes | **not** shared | each node has its own; `cluster shell` opens one on another node |
| Backups | one snapshot **per node** (branch `rconsole-backup-<node>`) | so nodes sharing one repo never overwrite each other |

Files: see [what does not travel](#limits) below. If two nodes edit the same file at the same moment, the newest
change wins and the other version is kept next to it as `name.conflict-<node>-<time>`, so no edit is lost. A
deletion beats nothing: if you edited a file that was deleted elsewhere in the meantime, your edit comes back.

## Day to day

```
cluster                          status, mode, combined memory/CPU, warnings
cluster mode [replicated|unified]  show or change the mode (admin, head)
cluster nodes                    one line per node
cluster run bravo <command>      run one command on another node, as you (`auto`: the node with the most room)
cluster shell bravo [host|vm]    a terminal on another node (it lives there: closing the browser does not end it)
cluster sync                     reconcile with every node now
cluster promote                  make this node the head
cluster kick <node>              remove a node (head only)
cluster leave                    leave; this node keeps a standalone copy
```

An exposed app on another node is opened at the same `/name/` address from **any** node: the request is carried to
the node that runs it and the answer carried back.

## When something dies

* **A member goes down** (or sleeps): the others keep working. When it comes back it catches up from them.
  Services marked `--failover` that lived there move to a live node after about a minute and a half, start there from the
  replicated files, and **stay** there when the old node returns.
* **The head goes down**: nothing in your data path notices. With three or more nodes a *majority* agree the head is
  gone and the best node (highest `RCONSOLE_CLUSTER_PRIORITY`, then always-on, then name) becomes head under a new
  epoch; the old head, when it returns, steps down. With **two** nodes no majority exists, so run `cluster promote`
  on the survivor yourself (or set `RCONSOLE_CLUSTER_FAILOVER=manual` to always do it by hand).
* **A node loses its disk** (Render free redeploy): it starts empty, sees it is empty, and *mirrors* a peer instead
  of pushing its blank defaults over your data. Files come back by being pulled from the others.

## Security

* Every node-to-node message is encrypted and authenticated (AES-256-GCM, keys derived from the cluster key with
  HKDF), bound to its path, sender and time, accepted once, with a clock tolerance of 90 seconds. Over plain `http://`
  (a VPS without a domain) nothing but metadata leaks. `cluster` warns about it; put the VPS behind HTTPS
  (see `deploy/Caddyfile`) when you can.
* **The cluster key is a root key.** Whoever holds it can act as an administrator on every node: it never reaches your
  commands; admins see it in Dashboard > Cluster (behind *Reveal*) and with `cluster key`; it is in backups only when
  they are encrypted; `cluster kick` bans a node's identity
  but cannot take the key back: to cut a machine off for good, change the key on the others.
* Moving between nodes in a browser uses a one-time, 60-second token sealed with the key: no password is sent.
* File replication refuses anything outside the same folders repo storage uses, never follows symbolic links and
  never copies caches (`node_modules`, `__pycache__`, `.cache` ...).

## Limits

* Up to **8** nodes. Nodes must keep their clocks within 90 seconds of each other (any NTP does).
* **Systems (VMs) are per node.** A service that runs in a system moves only to a node where that system exists.
* **Files above `RCONSOLE_CLUSTER_FILES_MAX_MB`** (128 by default) are not copied; neither are symbolic links.
  Replicated files cost bandwidth on every node: keep large data out of the workspace, or raise the limit knowing so.
* **Repo storage and file sync are alternatives.** With `RCONSOLE_STORAGE=github` the files already live in the
  repo (one branch per node) and file sync between nodes is paused; the default inside a cluster is file sync.
* The head's `rconsole update` and `vm update` act on one node; update the nodes one after another (mixed versions
  are reported by `cluster` and work as long as the protocol matches).
* A node must be reachable by the others at its public address. A node behind NAT with no public address cannot join.
* Eventual consistency: after a change, other nodes agree in about a second (a few seconds for files). Two people
  changing the same account within that moment: the later change wins.

## Environment variables

See [configuration](configuration.md): `RCONSOLE_CLUSTER_KEY`, `_JOIN`, `_NAME`, `_ROLE`, `_URL`, `_TAGS`,
`_PRIORITY`, `_FAILOVER`, `_FILES`, `_FILES_MAX_MB`. All are also in Dashboard > Settings > Cluster.
