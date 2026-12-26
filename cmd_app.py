"""``app`` - install and run ra-apps (GitHub repositories called ra-app-<name>)."""
import apps
import commands
import sandbox
import services

USAGE = """\
app store [word]                 apps published on GitHub          (admins)
app list                         installed apps
app info <name>                  details of one app
app install <name|owner/name|url|folder> [--host|--vm[=name]] [--public] [--yes]   (admins)
                                 installs on the system you are on now, unless you say
app update <name> [--yes]        fetch the newest code, keep data  (admins)
app uninstall <name> [--keep-data]                                  (admins)
                                 remove the app and its data (--keep-data keeps the data)
app start|stop <name>            run or pause a web app            (admins)
app logs <name>                  what the app printed              (admins)

  --host     install on the host
  --vm=NAME  install in your VM called NAME (--vm: the one you use)
  --public   anyone can open the app without logging in
  --yes      install from an owner who is not trusted (apps are NOT sandboxed)"""


def _list():
    items = apps.installed()
    kept = [f"Data kept from {n} (delete: app uninstall {n})" for n in sorted(apps.kept_data())]
    if not items:
        return "\n".join(["No apps installed. See what is available:  app store", *kept])
    out = []
    for name, r in sorted(items.items()):
        where = f"/{name}/" if r["web"] else ", ".join(c["name"] for c in r["commands"]) or "background"
        flags = "" if r["enabled"] else "  (stopped)"
        out.append(f"{r['icon'] or '-'} {name:<20} {r['version']:<8} {apps.system_of(r):<10} {where}{flags}")
    return "\n".join(out + kept)


def _store(word):
    listing, note = apps.store()
    have = apps.installed()
    rows = [a for a in listing if word in f"{a['name']} {a['title']} {a['description']} {' '.join(a.get('tags', []))}".lower()]
    out = [f"{a['name']:<20} {a['owner']}{' ✓' if a['trusted'] else ''}"
           f"{'  [installed]' if a['name'] in have else ''}\n    {a['description'] or a['title']}" for a in rows]
    if note:
        out.append(f"({note})")
    return "\n".join(out) or "No apps found."


def _system(sid, flags):
    """Where ``app install`` goes: what the flags say, else the system the person is on."""
    vm = [f for f in flags if f == "--vm" or f.startswith("--vm=")]
    if len(vm) + ("--host" in flags) > 1:
        raise apps.AppError("use one of --host or --vm")
    if "--host" in flags:
        return apps.HOST
    if vm:
        name = vm[0].partition("=")[2] or sandbox.active_vm(sid)
        if not name:
            raise apps.AppError("say which VM: --vm=<name>")
        return f"vm:{name}"
    current = sandbox.current_target(sid)
    if not current:
        raise apps.AppError("choose a system first, or add --host or --vm=<name>")
    return current


@commands.command("app")
def cmd_app(ctx, args):
    if not args or args[0] in ("help", "-h", "--help"):
        return USAGE
    action, rest = args[0], [a for a in args[1:] if not a.startswith("--")]
    flags = {a for a in args[1:] if a.startswith("--")}
    where = {f for f in flags if f == "--host" or f == "--vm" or f.startswith("--vm=")}
    unknown = flags - where - {"--public", "--yes", "--keep-data", "--purge"}
    if unknown:
        return "app: unknown option " + " ".join(sorted(unknown))
    if where and action != "install":
        return "app: --host and --vm only go with `app install`"
    if action == "list":
        return _list()
    if action == "info":
        rec = apps.installed().get(rest[0]) if rest else None
        if not rec:
            return "usage: app info <installed name>"
        rec = {**rec, "system": apps.system_of(rec), "folder": apps.shown_path(rest[0], rec),
               "files": ", ".join(rec.get("files") or []) or "not shared with the file manager"}
        keys = ("system", "folder", "files", "title", "version", "description", "author", "license", "repo", "commit", "requirements",
                "public", "creator_link", "docs_link", "homepage", "support_link")
        return "\n".join(f"{k:<14}{rec[k]}" for k in keys if rec.get(k) not in (None, "", []))
    if not ctx["is_admin"]:
        return "app: only admins can do that (try: app list)"
    if action == "store":
        return _store(" ".join(rest).lower())
    if len(rest) != 1:
        return USAGE
    name = rest[0]
    if action == "install":
        try:
            system = _system(ctx["sid"], where)
        except apps.AppError as e:
            return f"app: {e}"
        return apps.install(name, ctx["username"], public="--public" in flags, yes="--yes" in flags,
                            system=system)[1]
    if action == "update":
        return apps.update(name, ctx["username"], yes="--yes" in flags)[1]
    if action in ("remove", "uninstall"):
        if "--keep-data" in flags and "--purge" in flags:
            return "app: use either --keep-data or --purge, not both"
        return apps.uninstall(name, keep_data="--keep-data" in flags)[1]
    if action in ("start", "stop"):
        return apps.set_enabled(name, ctx["username"], action == "start")[1]
    if action == "logs":
        return services.logs(apps.service_name(name)) or "(no output yet)"
    return USAGE
