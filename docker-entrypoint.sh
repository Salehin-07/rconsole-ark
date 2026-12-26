#!/bin/sh
# Container entrypoint: make the data volume writable, then drop privileges.
#
# Managed platforms (Render, Fly.io, Railway, ...) mount volumes owned by root, so
# a container hard-wired to an unprivileged user could not write to /data. We
# start as root only long enough to fix that, then run rconsole as `rconsole`
# (uid 10001).
#
# RCONSOLE_RUN_AS_ROOT=1  keep root: admins' *host* shell is then real root in
#                         the container (apt install, etc.). Only sensible for a
#                         single-owner deployment — see DEPLOY.md.
set -e

# `rconsole update` keeps the release it installed in $DATA/update. A redeploy rebuilds the image from
# whatever code you deployed, which may be older: `updater.py sync` re-applies the newer release (and
# rolls back a new version that keeps failing to start). Never fatal: the server must still come up.
SYNC="python /app/updater.py sync"

DATA="${RCONSOLE_DATA_DIR:-/data}"
mkdir -p "$DATA"

# The host shell starts in /home/rconsole. Make that the persistent workspace ($DATA/workspace, which is
# what backups include) instead of a throw-away directory inside the image. Whatever the image put in the
# home directory (.bashrc, .profile, ...) is kept. Never fatal.
if [ "$(id -u)" = "0" ] && [ ! -L /home/rconsole ]; then
    mkdir -p "$DATA/workspace"
    if [ -d /home/rconsole ]; then
        cp -an /home/rconsole/. "$DATA/workspace/" 2>/dev/null || true
        rm -rf /home/rconsole
    fi
    ln -s "$DATA/workspace" /home/rconsole 2>/dev/null || echo "[rconsole] could not link /home/rconsole" >&2
fi

# Apps live in /home/apps/<name>. Make that the persistent $DATA/apps (only root can create it in /home);
# anything already in a real /home/apps is moved over, never deleted. Never fatal.
if [ "$(id -u)" = "0" ] && [ ! -L /home/apps ]; then
    mkdir -p "$DATA/apps"
    if [ -d /home/apps ]; then
        for entry in /home/apps/* /home/apps/.[!.]*; do
            [ -e "$entry" ] && [ ! -e "$DATA/apps/${entry##*/}" ] && mv "$entry" "$DATA/apps/"
        done
        rmdir /home/apps 2>/dev/null || true
    fi
    [ -e /home/apps ] || ln -s "$DATA/apps" /home/apps || echo "[rconsole] could not link /home/apps" >&2
    chown 10001:10001 "$DATA/apps" 2>/dev/null || true
fi

if [ "$(id -u)" = "0" ] && [ "${RCONSOLE_RUN_AS_ROOT:-0}" != "1" ]; then
    if [ "$(stat -c %u "$DATA")" != "10001" ]; then
        chown -R 10001:10001 "$DATA"
    fi
    export HOME=/home/rconsole
    setpriv --reuid=10001 --regid=10001 --init-groups $SYNC || echo "[rconsole] update sync skipped" >&2
    exec setpriv --reuid=10001 --regid=10001 --init-groups "$@"
fi

$SYNC || echo "[rconsole] update sync skipped" >&2
exec "$@"
