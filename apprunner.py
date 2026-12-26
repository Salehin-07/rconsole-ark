"""Launch an installed ra-app: ``python apprunner.py <name> [--command <word> args...]``.

Used by the app's supervised service and by its console commands. Installs the app's packages on the
first start (also after a restore on a blank disk), removes the console's own settings and secrets from
the environment, then replaces itself with the app."""
import os
import sys

import apps
import config


def environment(name, rec, site):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("RCONSOLE_") and k not in config.SECRET_ENV_VARS}
    data = apps.host_dir(name) / "data"
    data.mkdir(parents=True, exist_ok=True)
    code = apps.host_dir(name) / "code"
    paths = [str(code), str(apps.SDK_DIR)] + ([str(site)] if site else [])
    env.update(PYTHONPATH=os.pathsep.join(paths), PYTHONUNBUFFERED="1", RA_APP_NAME=name,
               RA_APP_DATA=str(data), RA_APP_WORKSPACE=str(config.WORKSPACE_DIR),
               RA_APP_PREFIX=f"/{name}" if rec["web"] else "")
    if rec.get("port"):
        env.update(RA_APP_PORT=str(rec["port"]), PORT=str(rec["port"]), HOST="127.0.0.1")
    return env


def main(argv):
    if not argv:
        print("usage: apprunner.py <app> [args]", file=sys.stderr)
        return 2
    name, args = argv[0], argv[1:]
    rec = apps.installed().get(name)
    if not rec:
        print(f"app '{name}' is not installed", file=sys.stderr)
        return 127
    if apps.system_of(rec) != apps.HOST:
        print(f"{name} is installed on {apps.system_of(rec)}; run it there", file=sys.stderr)
        return 1
    try:
        site = apps.ensure_deps(name, rec)
    except (apps.AppError, OSError) as e:
        print(f"{name}: {e}", file=sys.stderr)
        return 1
    code = apps.host_dir(name) / "code"
    if args[:1] != ["--command"]:
        os.chdir(code)                 # a command keeps the user's directory, a service starts in the app's
    cmd = [sys.executable, str(code / rec["entry"]), *args]
    env = environment(name, rec, site)
    if os.name == "nt":
        import subprocess
        return subprocess.call(cmd, env=env)
    os.execve(sys.executable, cmd, env)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
