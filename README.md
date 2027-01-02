<p align="center"><img src="static/logo.png" alt="Rconsole logo" width="140"></p>

# Rconsole — a fully free, web-based Linux development environment

> 🌐 **[Documentation website](https://salehin-07.github.io/rconsole-ark/)** ·
> 🆓 **Start here → [FREE_HOSTING.md](FREE_HOSTING.md)** (host on Render's free tier from your phone) ·
> 📦 **Other hosts** → [DEPLOY.md](DEPLOY.md) ·
> 📖 **Every command** → [COMMANDS.md](COMMANDS.md) ·
> ⚙️ **Every setting** → [docs/configuration.md](docs/configuration.md) ·
> 🔒 **Security** → [docs/security.md](docs/security.md) ·
> 🧾 **What's new** → [CHANGELOG.md](CHANGELOG.md) ·
> ⬇️ **Self-host from a release** → [Releases](../../releases)

**Version 1.12.0-alpha** · MIT licensed · made by Md Abu Salehin

**Free to host. Linux environments (PRoot) with a terminal, a file manager and a code editor, in any browser, phone included.**

<p align="center"><img src="docs/img/hero.png" alt="Rconsole on a phone: the terminal, the file manager and the code editor" width="920"></p>

<details>
<summary><b>▶ Animated tour</b> (terminal → file manager → editor)</summary>
<p align="center"><img src="docs/img/demo.gif" alt="Animated tour of the Rconsole terminal, file manager and editor on a phone" width="300"></p>
</details>

Rconsole is a Linux console in your browser that you can host for **free**. Put it on one small web service (Render's
free tier is the reference setup) and you get a terminal, your own Linux systems, a process supervisor and a way to
publish what you run, all usable from a phone. It is built for people with no budget who still want to run a Telegram
bot, a scraper, a queue worker or a website. Why it exists and the long feature list: [docs/about.md](docs/about.md).

## What you get

- **A real terminal** (line-mode commands plus `nano`, `vim`, `top`, ...), a file manager and a code editor, laid out for small screens.
- **Your own Linux systems** (Debian, Ubuntu, Kali, Arch, Alpine): per-user, root inside, no host privileges needed. PRoot-based, not true virtual machines. → [docs/vm.md](docs/vm.md)
- **`service`** keeps bots and workers running (autostart, restart on crash, logs); **`expose`** publishes a web server at `/<name>/`. → [docs/hosting-apps.md](docs/hosting-apps.md)
- **Cluster**: join several instances (more Render accounts, a VPS) into one: same accounts, files and services on every node, combined memory and CPU, failover, no added latency; or the new **unified** mode where every node is the same single console and the head places the work. → [docs/cluster.md](docs/cluster.md)
- **AI agents over MCP**: let the Claude app and claude.ai (sign-in, no token), Claude Code, Codex, OpenCode or any MCP client run commands and edit files here with tokens you control: least privilege, approvals from the dashboard, full audit. → [docs/mcp.md](docs/mcp.md)
- **Free-tier helpers**: a keep-alive ping, encrypted backups to a private git repo with automatic restore, files kept in your GitHub repo, `sudo reboot`. → [docs/backup.md](docs/backup.md), [docs/repo-storage.md](docs/repo-storage.md), and S3, WebDAV, Google Drive and more: [docs/storage-services.md](docs/storage-services.md)
- **An AI agent** (`sudo agent`) that works inside the console: it knows Rconsole, your host or VM and your folders, and learns new tasks from skills. → [docs/ai-agent.md](docs/ai-agent.md)
- **Survives redeploys**: VM files, `/root` and installed packages live in your repo; `rconsole setup-env` gives you the `.env` to deploy it all again. → [docs/repo-storage.md](docs/repo-storage.md)
- **`rconsole update`**: checksum-verified self-update with automatic rollback. → [docs/upgrading.md](docs/upgrading.md)

Be honest about the limits: free instances have about 512 MB RAM, restart when the provider decides, lose their disk unless
you set up backups or repo storage, and the Linux environments are a compatibility layer, not a hard sandbox (one user id,
separate PID namespaces where the host allows it). Designed for one person or a small team (default cap: 10 accounts).

**Apps:** install user-made extensions from GitHub with `app install`, or [write your own](docs/apps.md).

## Quick start

```bash
uv sync                      # create the environment
uv run python serve.py       # http://127.0.0.1:5000   (the one start command, everywhere)
```

No Python or `uv`? Docker is enough: `docker build -t rconsole https://github.com/Salehin-07/rconsole-ark.git && docker run -p 5000:5000 rconsole`.

Log in as **`ark` / `ark`**, then change the password at once (**Dashboard → Account** or `sudo cpass`), or set
`RCONSOLE_ADMIN_PASSWORD` before the first start. Requires Python **>= 3.14** (3.15 recommended) and [`uv`](https://docs.astral.sh/uv/)
(or `pip install -r requirements.txt`); the Linux systems need Linux (proot is fetched automatically on x86-64).
Production server, Docker, Windows notes and the one-command VPS setup: [docs/quick-start.md](docs/quick-start.md),
[docs/about.md](docs/about.md#requirements) and [DEPLOY.md](DEPLOY.md).

## Documentation

| I want to... | Read |
|---|---|
| Run it in five minutes, or deploy it | [docs/quick-start.md](docs/quick-start.md) · [FREE_HOSTING.md](FREE_HOSTING.md) · [DEPLOY.md](DEPLOY.md) |
| Know why it exists and every feature | [docs/about.md](docs/about.md) · [FEATURES.md](FEATURES.md) |
| Use the console and its commands | [docs/console.md](docs/console.md) · [COMMANDS.md](COMMANDS.md) |
| Work with Linux systems (`vm`) | [docs/vm.md](docs/vm.md) |
| Host a bot, worker or website | [docs/hosting-apps.md](docs/hosting-apps.md) |
| Use the AI agent, providers and skills | [docs/ai-agent.md](docs/ai-agent.md) |
| Join several instances into one | [docs/cluster.md](docs/cluster.md) |
| Use a graphical desktop (experimental, Alpine) | [docs/desktop.md](docs/desktop.md) |
| Let an AI agent work here (MCP) | [docs/mcp.md](docs/mcp.md) |
| Back up, restore, keep files in GitHub | [docs/backup.md](docs/backup.md) · [docs/repo-storage.md](docs/repo-storage.md) |
| Change a setting (every environment variable) | [docs/configuration.md](docs/configuration.md) |
| Update or roll back | [docs/upgrading.md](docs/upgrading.md) |
| Understand the design and the security model | [docs/architecture.md](docs/architecture.md) · [docs/security.md](docs/security.md) · [SECURITY.md](SECURITY.md) |
| Fix a problem | [docs/troubleshooting.md](docs/troubleshooting.md) |
| Run the tests (`uv run python -m unittest discover -s tests`) | [docs/testing.md](docs/testing.md) |
| Find a source file | [structure.md](structure.md) |

## License

[MIT](LICENSE) © 2026 Salehin-07 (MD ABU SALEHIN).
