"""``gui`` — the experimental graphical desktop of an Alpine VM."""
import commands
import gui

_USAGE = """\
gui [status] [vm]   is the desktop installed and running
gui on [phone|pc] [vm]  turn it on (your screen decides when not said), then open /gui
gui off [vm]        turn it off (frees its memory)
Install it once with: vm setup gui [phone|pc|all] [vm]   (Alpine VMs only, experimental)"""


@commands.command("gui")
def cmd_gui(ctx, args):
    sid = ctx["sid"]
    action = args[0] if args else "status"
    rest = args[1:]
    mode = rest.pop(0) if action == "on" and rest and rest[0] in gui.MODES else None
    if action not in ("status", "on", "off") or len(rest) > 1:
        return _USAGE
    vms = gui.alpine_vms(sid)
    if rest:
        vm = rest[0]
    elif len(vms) == 1:
        vm = vms[0]
    elif not vms:
        return "gui: no Alpine VM yet. Run `vm install alpine`, then `vm setup gui`."
    else:
        return f"gui: choose one of: {', '.join(vms)}  (gui {action} <vm>)"
    try:
        if action == "on":
            mode = gui.start(sid, vm, mode)
            return f"The {mode} desktop of {vm} is starting. Open it at /gui?vm={vm} (menu > Desktop)."
        if action == "off":
            return f"Desktop of {vm} is off." if gui.stop(sid, vm) else f"The desktop of {vm} was not running."
        gui.check(sid, vm)
    except gui.GuiError as e:
        return f"gui: {e}"
    s = gui.status(sid, vm)
    if not s["installed"]:
        return f"{vm}: desktop not installed (run `vm setup gui {vm}`)."
    state = f"{s['mode']} desktop on" if s["running"] else "desktop off"
    return f"{vm}: {state}, installed: {', '.join(s['modes'])}, {s['viewers']} viewer(s)."
