"""``gui`` — the experimental graphical desktop of an Alpine VM."""
import commands
import gui

_USAGE = """\
gui [status] [vm]   is the desktop installed and running
gui on [vm]         turn it on, then open /gui
gui off [vm]        turn it off (frees its memory)
Install it once with: vm setup gui <vm>   (Alpine VMs only, experimental)"""


@commands.command("gui")
def cmd_gui(ctx, args):
    sid = ctx["sid"]
    action = args[0] if args else "status"
    if action not in ("status", "on", "off") or len(args) > 2:
        return _USAGE
    vms = gui.alpine_vms(sid)
    if len(args) == 2:
        vm = args[1]
    elif len(vms) == 1:
        vm = vms[0]
    elif not vms:
        return "gui: no Alpine VM yet. Run `vm install alpine`, then `vm setup gui`."
    else:
        return f"gui: choose one of: {', '.join(vms)}  (gui {action} <vm>)"
    try:
        if action == "on":
            gui.start(sid, vm)
            return f"Desktop of {vm} is starting. Open it at /gui?vm={vm} (menu > Desktop)."
        if action == "off":
            return f"Desktop of {vm} is off." if gui.stop(sid, vm) else f"The desktop of {vm} was not running."
        gui.check(sid, vm)
    except gui.GuiError as e:
        return f"gui: {e}"
    s = gui.status(sid, vm)
    if not s["installed"]:
        return f"{vm}: desktop not installed (run `vm setup gui {vm}`)."
    return f"{vm}: desktop {'on' if s['running'] else 'off'}, {s['viewers']} viewer(s)."
