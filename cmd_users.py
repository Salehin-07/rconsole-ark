"""User administration commands (auth, roles, factory reset)."""
import os
import shutil

import apps
import auth
import commands
import config
import dashboard
import exposure
import gui
import jobs
import services
import sandbox
import state
import termsess


@commands.command("logout")
def cmd_logout(ctx, args):
    # Public: anyone (admin or not) may log themselves out.
    return {"action": "logout", "output": "Logging out. Goodbye."}


@commands.command("suser")
def cmd_suser(ctx, args):
    """List all users and their role (admin/user)."""
    users = auth.list_users()
    if not users:
        return "No users."
    out = ["Users:", ""]
    for name in sorted(users):
        u = auth.get_user(name) or {}
        role = "admin" if u.get("is_admin") else "user"
        me = " (you)" if name == ctx["username"] else ""
        out.append(f"  {name:<20}{role}{me}")
    return "\n".join(out)


@commands.command("auser")
def cmd_auser(ctx, args):
    """Grant admin rights to a user: sudo auser <username>."""
    if not args:
        return "Usage: sudo auser <username>"
    ok, err = auth.set_admin(args[0], True)
    if not ok:
        return f"auser: {err}"
    dashboard.audit(ctx["username"], "user.promote", args[0], "via sudo auser")
    return f"User '{args[0]}' is now an admin."


@commands.command("nauser")
def cmd_nauser(ctx, args):
    """Revoke admin rights from a user: sudo nauser <username>."""
    if not args:
        return "Usage: sudo nauser <username>"
    ok, err = auth.set_admin(args[0], False)
    if not ok:
        return f"nauser: {err}"
    dashboard.audit(ctx["username"], "user.demote", args[0], "via sudo nauser")
    return f"Admin rights removed from '{args[0]}'."


def remove_user(name):
    """Delete an account *and* everything it owns. Returns ``(ok, error)``.

    Shared by ``sudo ruser`` and the admin dashboard so both do exactly the same thing.
    """
    ok, err = auth.delete_user(name)
    if not ok:
        return False, err
    # Don't leave the deleted user's processes, VM or saved state behind (a
    # later account re-using the name would otherwise inherit them).
    _migrate_cleanup(name)
    try:
        import mcpserver
        mcpserver.purge_user(name)           # an agent token must not outlive its account (or pass to a new one)
    except Exception:                        # noqa: BLE001 - never block a deletion
        pass
    return True, None


@commands.command("ruser")
def cmd_ruser(ctx, args):
    """Delete a user: sudo ruser <username>."""
    if not args:
        return "Usage: sudo ruser <username>"
    if sandbox.updating(args[0]):
        return f"ruser: {args[0]}'s system is being updated; try again when it has finished."
    ok, err = remove_user(args[0])
    if not ok:
        return f"ruser: {err}"
    dashboard.audit(ctx["username"], "user.delete", args[0], "via sudo ruser")
    return f"User '{args[0]}' deleted."


def _migrate_user_data(old, new):
    """Move per-user state (tabs, aliases, env) and the VM to the new name."""
    gui.stop(old)
    jobs.kill_all_jobs(old)
    state.kill_all_hosts(old)
    with termsess.SESSIONS_LOCK:
        stale = [k for k in termsess.SESSIONS if k[0] == old]
        dead = [termsess.SESSIONS.pop(k) for k in stale]
    for s in dead:
        try:
            s.kill()
        except Exception:
            pass
    state.rename_user(old, new)
    sandbox.rename_user(old, new)
    exposure.rename_owner(old, new)
    services.rename_owner(old, new)


def _migrate_cleanup(name):
    gui.stop(name)
    jobs.kill_all_jobs(name)
    state.kill_all_hosts(name)
    with termsess.SESSIONS_LOCK:
        dead = [termsess.SESSIONS.pop(k) for k in [k for k in termsess.SESSIONS if k[0] == name]]
    for t in dead:
        try:
            t.kill()
        except Exception:
            pass
    sandbox.reset(name, keep_home=False)
    try:
        import vmsnap
        vmsnap.remove_user(name)             # snapshots and private templates go with the account
    except Exception:
        pass
    state.drop_user(name)
    exposure.remove_owner(name)
    services.remove_owner(name)


@commands.command("rboot")
def cmd_rboot(ctx, args):
    # Hard reset: kill hosted apps + terminal sessions, wipe every user's
    # persisted state, reset in-memory state, and reset users to defaults.
    state.kill_all_hosts_all()
    try:
        for sid in list(state.STATE.keys()):
            try:
                gui.stop(sid)
                jobs.kill_all_jobs(sid)
            except Exception:
                pass
    except Exception:
        pass
    try:
        with termsess.SESSIONS_LOCK:
            sessions = list(termsess.SESSIONS.values())
            termsess.SESSIONS.clear()
        for s in sessions:
            try:
                s.kill()
            except Exception:
                pass
    except Exception:
        pass

    # Remove all persisted per-user state files so nothing respawns later.
    try:
        if config.STATE_DIR.exists():
            for f in config.STATE_DIR.glob("*.json"):
                try:
                    os.remove(f)
                except Exception:
                    pass
        # Per-user VMs and logs too (the shared proot binary and rootfs
        # download cache are kept — they are not user data).
        if config.VM_DIR.exists():
            for d in config.VM_DIR.iterdir():
                if d.is_dir() and d.name not in ("bin", "cache", "tmp"):
                    shutil.rmtree(d, ignore_errors=True)
        shutil.rmtree(config.LOG_DIR, ignore_errors=True)
        exposure.clear()
        services.clear()
        apps.clear()
    except Exception:
        pass

    # Wipe in-memory state for every user.
    try:
        with state.STATE_LOCK:
            state.STATE.clear()
    except Exception:
        pass

    auth.reset_to_defaults()
    return {"output": "*** HARD REBOOT ***\nSystem reinitialized to factory state.",
            "clear": True,
            "update_session": {"username": "ark"}}


@commands.command("muser")
def cmd_muser(ctx, args):
    def routine():
        username = (yield "New username: ").strip()
        if not username:
            return "muser: empty username"
        password = yield "New password: "
        confirm = yield "Confirm password: "
        if password != confirm:
            return "muser: passwords do not match"
        ok, err = auth.create_user(username, password)
        if not ok:
            return f"muser: {err}"
        dashboard.audit(ctx["username"], "user.create", username, "via sudo muser")
        return f"User '{username}' created."
    return routine()


@commands.command("cpass")
def cmd_cpass(ctx, args):
    def routine():
        target = (yield f"Change password for [{ctx['username']}]: ").strip()
        if not target:
            target = ctx["username"]
        new = yield "New password: "
        confirm = yield "Confirm password: "
        if new != confirm:
            return "cpass: passwords do not match"
        ok, err = auth.set_password(target, new)
        if not ok:
            return f"cpass: {err}"
        dashboard.audit(ctx["username"], "user.password", target, "via sudo cpass")
        return {"output": f"Password updated for '{target}'."}
    return routine()


@commands.command("cuser")
def cmd_cuser(ctx, args):
    def routine():
        new = (yield "New username: ").strip()
        if not new:
            return "cuser: empty username"
        old = ctx["username"]
        if sandbox.updating(old):
            return "cuser: your system is being updated; try again when it has finished."
        ok, err = auth.set_username(old, new)
        if not ok:
            return f"cuser: {err}"
        # Everything is keyed by username: carry the user's saved state and VM
        # across the rename so nothing is silently orphaned.
        _migrate_user_data(old, new)
        return {"output": f"Username changed to '{new}'.",
                "update_session": {"username": new}}
    return routine()
