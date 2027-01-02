"""``vm setup <profile>`` — install a ready-to-use toolchain inside a VM.

Getting ``pip install psycopg2`` (or Pillow, lxml, mysqlclient, cryptography, …)
to build needs a compiler *and* each library's development headers, and the
package names differ between Alpine, the Debian family and Arch. Profiles bundle the
right set for each:

    tools   everyday utilities (nano, vim, wget, ps, htop, zip, jq, ssh, …)
    build   compilers and build systems (gcc, make, cmake, autotools, pkg-config)
    python  Python 3 + pip + venv + build tools + headers for the usual suspects
            (PostgreSQL, MySQL/MariaDB, SQLite, libffi, OpenSSL, XML, JPEG/PNG, …)
    node    Node.js (current LTS) + npm tuned for small hosts + pnpm
    bun     Bun: an all-in-one JavaScript runtime and a very fast package manager
    chromium  Node.js + a headless Chromium that works inside a VM (Puppeteer, Playwright, Remotion, PDFs)
    video   Render videos from code (Remotion): Node.js, Chromium, ffmpeg and fonts
    rust    Rust + cargo (for wheels that compile from source)
    db      database command-line clients (psql, mysql, redis-cli, sqlite3)
    docker  `docker run` without a daemon (udocker + a docker shim) + the real client for DOCKER_HOST
    udocker the same without the real Docker client
    kali    the command-line Kali toolset (``kali-linux-headless``) — Kali VMs only
    gui     experimental graphical desktop (gui [phone|pc|all]) — Alpine VMs only
    all     tools, build, python, node, rust and db (not bun, chromium, video, docker or kali)

On Arch (``pacman``) the install is always preceded by a full ``pacman -Syu``: Arch does not support
installing against a stale package list. Its ``docker`` profile fetches Docker's static client (Arch
ships no client-only package; the ``docker`` package would pull in the daemon).

``docker`` / ``udocker``: a VM runs under proot, which has no namespaces, cgroups or netfilter, so
a real ``dockerd`` cannot start inside it. These profiles install udocker and a ``docker`` command
(plus ``drun``) that runs images in userspace instead: ``docker run --rm python:3.12 python -c ...``.
In a VM that uses fakechroot (proot cannot nest), so static binaries such as hello-world cannot run;
the host shell runs those. ``docker`` also installs the real client so ``DOCKER_HOST=ssh://...``
can use a remote engine. ``kali`` refuses to run in any other system.

The generated script installs the whole set in one go and, if a single package is
not available on a given release, falls back to installing them one by one and
skips only the missing one — so one odd name can never sink the setup.
"""
import shlex
from pathlib import Path

PROFILES = {
    "tools":  "Everyday tools: nano, vim, wget, curl, git, ps, htop, zip, jq, ssh, …",
    "build":  "Compilers and build systems: gcc, g++, make, cmake, autotools, pkg-config",
    "python": "Python 3, pip, venv + build tools + headers for psycopg2, mysqlclient, "
              "Pillow, lxml, cryptography, …",
    "node":   "Node.js (current LTS), npm tuned for small hosts, and pnpm",
    "bun":    "Bun: JavaScript runtime and a very fast package manager (npm/pnpm alternative)",
    "chromium": "Node.js + headless Chromium that runs inside a VM (Puppeteer, Playwright, Remotion, PDFs)",
    "video":  "Render videos from code (Remotion): Node.js, Chromium, ffmpeg, fonts",
    "rust":   "Rust and cargo",
    "db":     "Database clients: psql, mysql, redis-cli, sqlite3",
    "docker": "`docker run` without a daemon (udocker + a docker shim; static images only on the host shell), "
              "plus the real client for DOCKER_HOST",
    "udocker": "Same as docker, without installing the real Docker client",
    "gui":    "Alpine VM only, experimental: graphical desktop; `gui [phone|pc|all]`, picked from your screen when not said",
    "gui-phone": "Alpine VM only: the very light phone desktop (one app on screen, big menu and bar)",
    "gui-pc": "Alpine VM only: the PC desktop (windows, panel, app search, files, editor, terminal)",
    "gui-all": "Alpine VM only: both the phone and the PC desktop",
    "kali":   "Kali VM only: the command-line Kali toolset (kali-linux-headless — several GB, "
              "a long install)",
    "all":    "tools, build, python, node, rust and db (not bun, chromium, video, docker or kali)",
}
ORDER = ["tools", "build", "python", "node", "rust", "db"]
# Profiles that only make sense on one system (profile -> distro id); anything else is refused.
GUI_PROFILES = ("gui", "gui-phone", "gui-pc", "gui-all")
ONLY_ON = {"kali": "kali", **dict.fromkeys(GUI_PROFILES, "alpine")}

# ---- package sets -----------------------------------------------------------
_DEBIAN = {
    "base":   "ca-certificates curl git pkg-config",
    "tools":  "nano vim-tiny less wget curl git procps htop unzip zip xz-utils bzip2 "
              "file tree jq rsync openssh-client iputils-ping dnsutils net-tools locales",
    "build":  "build-essential make cmake autoconf automake libtool pkg-config gdb",
    "python": "python3 python3-pip python3-venv python3-dev python3-setuptools "
              "python3-wheel libpq-dev default-libmysqlclient-dev libsqlite3-dev "
              "libffi-dev libssl-dev libxml2-dev libxslt1-dev zlib1g-dev libjpeg-dev "
              "libpng-dev libfreetype6-dev libwebp-dev libyaml-dev libldap2-dev "
              "libsasl2-dev libcurl4-openssl-dev libbz2-dev liblzma-dev libreadline-dev",
    # Node itself comes from nodejs.org (the distro's is years old, Ubuntu 22.04 ships Node 12); the
    # distro package is only the fallback inside the script. xz-utils unpacks the official tarball.
    "node":   "ca-certificates curl xz-utils",
    "bun":    "bash curl unzip ca-certificates",
    "chromium": "fonts-liberation fonts-noto-color-emoji unzip",
    "video":  "ffmpeg fonts-liberation fonts-noto-color-emoji",
    "rust":   "rustc cargo",
    "db":     "postgresql-client default-mysql-client redis-tools sqlite3",
    # Real client only (never docker.io / docker-engine: they pull in dockerd, containerd, runc and
    # iptables, ~300 MB that can never run under proot) + what udocker needs.
    "docker": "docker-cli docker-compose docker-buildx python3 python3-pip tar curl",
    "udocker": "python3 python3-pip tar curl",
    "kali":   "kali-defaults wget nano vim-tiny less procps net-tools iputils-ping dnsutils "
              "python3 python3-pip wordlists",
}
_ALPINE = {
    "gui-phone": "tigervnc openbox tint2 rofi xterm nnn nano xdotool xsetroot font-dejavu",
    "gui-pc": "tigervnc openbox tint2 rofi pcmanfm lxterminal mousepad font-dejavu adwaita-icon-theme",
    "base":   "ca-certificates curl git pkgconf",
    "tools":  "nano vim less wget curl git procps htop unzip zip xz bzip2 file tree jq "
              "rsync openssh-client iputils bind-tools net-tools",
    "build":  "build-base make cmake autoconf automake libtool pkgconf linux-headers gdb",
    "python": "python3 py3-pip py3-setuptools py3-wheel python3-dev postgresql-dev "
              "mariadb-dev sqlite-dev libffi-dev openssl-dev libxml2-dev libxslt-dev "
              "zlib-dev jpeg-dev libpng-dev freetype-dev libwebp-dev yaml-dev "
              "openldap-dev cyrus-sasl-dev curl-dev bzip2-dev xz-dev readline-dev",
    "node":   "nodejs npm",
    # nodejs: runs node_modules/.bin scripts (bunx, bun create); musl Bun cannot without /proc/self
    "bun":    "bash curl unzip libgcc libstdc++ ca-certificates nodejs",
    "chromium": "chromium nss freetype harfbuzz font-noto font-noto-emoji ttf-freefont",
    "video":  "ffmpeg font-noto font-noto-emoji",
    "rust":   "rust cargo",
    "db":     "postgresql-client mariadb-client redis sqlite",
    # findutils: udocker's layer fix-up needs GNU find; busybox find fails with "while modifying attributes of image layer"
    "docker": "docker-cli docker-cli-compose docker-cli-buildx python3 py3-pip tar findutils curl",
    "udocker": "python3 py3-pip tar findutils curl",
}
_ARCH = {
    "base":   "ca-certificates curl git pkgconf",
    "tools":  "nano vim less wget curl git procps-ng htop unzip zip xz bzip2 file tree jq "
              "rsync openssh iputils bind net-tools",
    "build":  "base-devel cmake gdb",
    "python": "python python-pip python-setuptools python-wheel postgresql-libs mariadb-libs "
              "sqlite libffi openssl libxml2 libxslt zlib libjpeg-turbo libpng freetype2 "
              "libwebp libyaml libldap libsasl curl bzip2 xz readline",
    "node":   "nodejs npm",
    "bun":    "bash curl unzip",
    "chromium": "chromium noto-fonts noto-fonts-emoji ttf-liberation",
    "video":  "ffmpeg noto-fonts noto-fonts-emoji",
    "rust":   "rust",
    "db":     "postgresql mariadb-clients redis sqlite",
    # No client-only Docker package exists on Arch (`docker` includes dockerd, containerd, runc):
    # only what udocker needs; the real client comes from Docker's static build (see below).
    "docker": "python python-pip tar findutils curl",
    "udocker": "python python-pip tar findutils curl",
}
UDOCKER_VERSION = "1.3.17"            # keep in step with the Dockerfile
VMTOOLS = Path(__file__).resolve().parent / "vmtools"
KALI_METAPACKAGE = "kali-linux-headless"
KALI_FALLBACK = "kali-tools-top10"

# Profiles whose script needs the build tools too.
_NEEDS = {"python": ("build",), "rust": ("build",), "chromium": ("node",), "video": ("chromium",)}


def expand(profile):
    """Profile -> ordered list of the base profiles it consists of."""
    if profile == "all":
        return list(ORDER)
    out = []
    for dep in _NEEDS.get(profile, ()):
        for part in expand(dep):
            if part not in out:
                out.append(part)
    out.append(profile)
    return out


def check_target(profile, distro_id):
    """``None`` if ``profile`` may run on the system ``distro_id``, else why not."""
    need = ONLY_ON.get(profile)
    if need and distro_id != need:
        return (f"the '{profile}' profile is only for {need.capitalize()} VMs "
                f"(this one is {distro_id or 'unknown'}). Install it with: vm install {need}")
    return None


def packages(profile, family):
    """The package names for ``profile`` on ``family`` (deduplicated, ordered)."""
    table = {"alpine": _ALPINE, "arch": _ARCH}.get(family, _DEBIAN)
    if profile not in table and profile not in PROFILES:
        raise ValueError(f"unknown profile '{profile}'")
    if profile == "kali" and family != "debian":
        raise ValueError("the 'kali' profile needs a Debian-family (Kali) system")
    if profile in GUI_PROFILES and family != "alpine":
        raise ValueError("the 'gui' profile needs an Alpine VM")
    seen, names = set(), []
    # "gui" alone (scripts, templates, recorded setups) means the PC desktop; the console resolves it first.
    parts = {"gui": ["gui-pc"], "gui-all": ["gui-phone", "gui-pc"]}.get(profile) or expand(profile)
    for part in ["base"] + parts:
        for pkg in table[part].split():
            if pkg not in seen:
                seen.add(pkg)
                names.append(pkg)
    return names


def script(profile, family):
    """A POSIX ``sh`` script that installs ``profile`` on ``family``."""
    if profile not in PROFILES:
        raise ValueError(f"unknown profile '{profile}'")
    if profile == "kali":
        return _kali_script(family)
    pkgs = " ".join(packages(profile, family))
    if family == "alpine":
        refresh = "apk update"
        install = ('inst() {\n'
                   '  apk add --no-cache "$@" || {\n'
                   '    for p in "$@"; do apk add --no-cache "$p" || echo "!! skipped $p (not available)"; done\n'
                   '  }\n}')
    elif family == "arch":
        # Arch has no "install against a stale list": always a full upgrade first.
        refresh = "pacman -Syu --noconfirm"
        install = ('inst() {\n'
                   '  pacman -S --noconfirm --needed "$@" || {\n'
                   '    for p in "$@"; do pacman -S --noconfirm --needed "$p" \\\n'
                   '      || echo "!! skipped $p (not available)"; done\n'
                   '  }\n}')
    else:
        refresh = "apt-get update"
        install = ('inst() {\n'
                   '  apt-get install -y --no-install-recommends "$@" || {\n'
                   '    for p in "$@"; do apt-get install -y --no-install-recommends "$p" \\\n'
                   '      || echo "!! skipped $p (not available on this release)"; done\n'
                   '  }\n}')
    checks = []
    parts = expand(profile)
    if "python" in parts:
        checks += ["python3 --version", "pip --version"]
    if "build" in parts:
        checks += ["gcc --version | head -n 1", "make --version | head -n 1"]
    if "node" in parts:
        checks += ["node --version", "npm --version", "pnpm --version"]
    if "bun" in parts:
        checks += ["bun --version"]
    if "chromium" in parts:
        checks += ["chromium --version"]
    if "video" in parts:
        checks += ["ffmpeg -version | head -n 1"]
    if "rust" in parts:
        checks += ["rustc --version", "cargo --version"]
    if "db" in parts:
        checks += ["psql --version", "redis-cli --version"]
    if "docker" in parts or "udocker" in parts:
        checks += ["docker --version", "udocker --version"]
    check_lines = "\n".join(
        f'{c} 2>/dev/null || echo "(not available: {c.split()[0]})"' for c in checks)
    extra = ""
    for part in parts:
        if part == "node":
            extra += _node_setup(family)
        elif part == "bun":
            extra += _BUN_SETUP
        elif part == "chromium":
            extra += _CHROMIUM_SETUP
        elif part == "video":
            extra += _VIDEO_SETUP
    if profile in GUI_PROFILES:
        closing = 'echo "==> Done. Turn the desktop on with: gui on   (or open menu > Desktop)"'
    elif profile in ("docker", "udocker"):
        closing = _DOCKER_NOTE
        extra = (_DOCKER_REAL_CLIENT if profile == "docker" else "") + _udocker_setup()
    else:
        closing = _CLOSING.get(
            profile, 'echo "==> Done. Try: pip install psycopg2   (builds from source with the headers installed)"')
    return f"""#!/bin/sh
# Generated by `vm setup {profile}` for a {family} system.
export DEBIAN_FRONTEND=noninteractive
echo "==> Setting up '{profile}' ({len(packages(profile, family))} packages) — this takes a few minutes"
{refresh} || {{ echo "!! package index update failed (no network?)"; exit 1; }}
{install}
inst {pkgs}
{extra}echo
echo "==> Installed. Versions:"
{check_lines}
echo
{closing}
"""


# ---- Node.js, pnpm, Bun, Chromium, video -------------------------------------------------------
NODE_MAJOR = 24                       # the LTS line fetched from nodejs.org on Debian-family systems
NODE_MIN = 20                         # anything older is replaced (Remotion, Vite, Next.js need 20+)

_NODE_TARBALL = r"""
# Node.js: the official build from nodejs.org (verified against its SHASUMS256.txt). The distro's
# package is years behind (Ubuntu 22.04: Node 12, Debian 12: Node 18) and is only the fallback.
NEED_NODE=1
if command -v node >/dev/null 2>&1; then
  NV=$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)
  [ "${NV:-0}" -ge __MIN__ ] && NEED_NODE=0
fi
if [ "$NEED_NODE" = 1 ]; then
  case "$(uname -m)" in
    x86_64|amd64) NA=x64 ;; aarch64|arm64) NA=arm64 ;; armv7l|armhf) NA=armv7l ;; *) NA="" ;;
  esac
  NODE_OK=0
  if [ -n "$NA" ]; then
    NB="https://nodejs.org/dist/latest-v__MAJOR__.x"
    NL=$(curl -fsSL "$NB/SHASUMS256.txt" | grep "linux-$NA.tar.xz" | head -n 1)
    NF=${NL##* }; NS=${NL%% *}
    if [ -n "$NF" ] && curl -fsSL -o "/tmp/$NF" "$NB/$NF" && echo "$NS  /tmp/$NF" | sha256sum -c - >/dev/null 2>&1; then
      tar -xJf "/tmp/$NF" -C /usr/local --strip-components=1 --no-same-owner \
        --exclude='*/CHANGELOG.md' --exclude='*/LICENSE' --exclude='*/README.md' && NODE_OK=1
    else
      echo "!! could not download or verify Node.js from nodejs.org"
    fi
    [ -n "$NF" ] && rm -f "/tmp/$NF"
  fi
  if [ "$NODE_OK" != 1 ]; then
    echo "==> falling back to the distro's nodejs package"
    inst nodejs npm
  fi
fi
"""

_NODE_TUNE = r"""
# npm for small hosts: global packages live in /root (so they survive a restore), no progress bar,
# no install-time audit or funding chatter, fewer parallel sockets (less RAM), more retries.
if command -v npm >/dev/null 2>&1; then
  mkdir -p /root/.npm-global
  touch /root/.npmrc
  for kv in "prefix=/root/.npm-global" "fund=false" "audit=false" "update-notifier=false" \
            "progress=false" "fetch-retries=5" "fetch-retry-maxtimeout=60000" "maxsockets=4"; do
    k=${kv%%=*}
    grep -q "^$k=" /root/.npmrc || echo "$kv" >> /root/.npmrc
  done
  echo "==> Installing pnpm (a fast, disk-saving package manager)"
  npm install -g pnpm >/dev/null 2>&1 || echo "!! pnpm could not be installed (try: npm install -g pnpm)"
else
  echo "!! npm is not available after the install"
fi
"""


def _node_setup(family):
    """Shell that makes sure a current Node.js + npm exist, then tunes npm and adds pnpm."""
    head = ""
    if family not in ("alpine", "arch"):        # those distros package a current Node themselves
        head = _NODE_TARBALL.replace("__MIN__", str(NODE_MIN)).replace("__MAJOR__", str(NODE_MAJOR))
    return head + _NODE_TUNE


_BUN_SETUP = r"""
echo "==> Installing Bun (runtime + package manager: 'bun install' is several times faster than npm)"
export BUN_INSTALL=/root/.bun
if [ ! -x /root/.bun/bin/bun ]; then
  curl -fsSL https://bun.sh/install | bash || echo "!! Bun could not be installed (needs a network connection)"
fi
[ -x /root/.bun/bin/bun ] && [ ! -e /root/.bun/bin/bunx ] && ln -s bun /root/.bun/bin/bunx
"""

# Chromium cannot use its own sandbox inside a VM (no user namespaces under proot) and /dev/shm is tiny,
# so the `chromium` command in /usr/local/bin is a small launcher that adds the flags a VM needs.
_CHROMIUM_WRAPPER = """#!/bin/sh
# Managed by rconsole (vm setup chromium): Chromium with the flags a VM needs.
# Add your own with: CHROMIUM_EXTRA_FLAGS="--window-size=1280,720"
for c in /usr/local/lib/rconsole-chromium/chrome /usr/bin/chromium /usr/bin/chromium-browser /usr/lib/chromium/chromium; do
  [ -x "$c" ] && exec "$c" --no-sandbox --disable-dev-shm-usage --no-zygote $CHROMIUM_EXTRA_FLAGS "$@"
done
echo "chromium: no browser found (run: vm setup chromium)" >&2
exit 127
"""

_CHROMIUM_SETUP = r"""
. /etc/os-release 2>/dev/null
if [ "${ID:-}" = ubuntu ]; then
  # On Ubuntu `chromium` is a snap stub that cannot run here: use Google's "Chrome for Testing"
  # build (x86-64 only) plus the libraries it links against.
  echo "==> Ubuntu: fetching Chrome for Testing (Ubuntu's own chromium package is snap-only)"
  inst libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libgbm1 libxkbcommon0 libxcomposite1 \
       libxdamage1 libxfixes3 libxrandr2 libasound2t64 libasound2 libpango-1.0-0 libcairo2 libx11-6 \
       libxext6 libxcb1 libdbus-1-3 libexpat1 libglib2.0-0 libnspr4
  if [ "$(uname -m)" = x86_64 ]; then
    CB=$(npx --yes @puppeteer/browsers install chrome@stable --path /root/.cache/rconsole-chrome 2>&1 | tail -n 1)
    CB=${CB#* }
    if [ -x "$CB" ]; then
      mkdir -p /usr/local/lib/rconsole-chromium
      ln -sf "$CB" /usr/local/lib/rconsole-chromium/chrome
    else
      echo "!! could not download Chrome for Testing; use a Debian VM for browsers (vm install debian)"
    fi
  else
    echo "!! Chrome for Testing has no build for this CPU; use a Debian VM for browsers (vm install debian)"
  fi
elif command -v apt-get >/dev/null 2>&1; then
  inst chromium
fi
cat > /usr/local/bin/chromium <<'CHROMIUM_WRAPPER_EOF'
""" + _CHROMIUM_WRAPPER + r"""CHROMIUM_WRAPPER_EOF
chmod 0755 /usr/local/bin/chromium
touch /root/.profile
if ! grep -q "rconsole chromium" /root/.profile; then
  cat >> /root/.profile <<'PROFILE_BLOCK_EOF'
# >>> rconsole chromium >>>
export CHROME_PATH=/usr/local/bin/chromium
export PUPPETEER_EXECUTABLE_PATH=/usr/local/bin/chromium
export PUPPETEER_SKIP_DOWNLOAD=1
export PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
# <<< rconsole chromium <<<
PROFILE_BLOCK_EOF
fi
if timeout 90 /usr/local/bin/chromium --headless --disable-gpu --dump-dom about:blank 2>/dev/null | grep -q "<html"; then
  echo "==> Chromium launches fine (headless)"
else
  echo "!! Chromium did not start. Run it by hand to see why:  chromium --headless --dump-dom about:blank"
fi
"""

_VIDEO_SETUP = r"""
echo "==> Video tools ready: ffmpeg, fonts, Node.js and Chromium."
"""

_NODE_NOTE = """echo "==> Done. Node.js, npm and pnpm are ready:"
echo "      pnpm install        # faster and lighter than npm install; or: npm install"
echo "      npm install -g <pkg>  # lands in /root/.npm-global, which a backup restore keeps"
echo "      Tight on memory?  NODE_OPTIONS=--max-old-space-size=384 npm run build"
echo "      Want something faster still?  vm setup bun"
"""

_BUN_NOTE = """echo "==> Done. Bun is in /root/.bun/bin (already on your PATH):"
echo "      bun install         # drop-in for npm install, usually several times faster"
echo "      bun run dev         # run a package.json script; bun file.ts runs TypeScript directly"
echo "      If a package misbehaves under bun, pnpm/npm are still there (vm setup node)."
"""

_CHROMIUM_NOTE = """echo "==> Done. The 'chromium' command works in this VM (sandbox off, small /dev/shm handled)."
echo "      chromium --headless --screenshot=/root/page.png --window-size=1280,720 https://example.com"
echo "      Puppeteer / Playwright: no browser download needed; PUPPETEER_EXECUTABLE_PATH and CHROME_PATH are set."
echo "      Playwright: chromium.launch({ executablePath: '/usr/local/bin/chromium' })"
"""

_VIDEO_NOTE = """echo "==> Done. Remotion (and anything else that renders with Chromium + ffmpeg) can run here:"
echo "      npx create-video@latest            # then, inside the project:"
echo "      npx remotion render src/index.ts MyComp out.mp4 \\\\"
echo "          --browser-executable=/usr/local/bin/chromium --concurrency=1"
echo "      (or Config.setBrowserExecutable('/usr/local/bin/chromium') in remotion.config.ts)"
echo "      A free host has about 512 MB RAM: keep --concurrency=1, short clips and small frames; a render"
echo "      that gets 'Killed' ran out of memory and needs a bigger instance."
"""

_CLOSING = {"node": _NODE_NOTE, "bun": _BUN_NOTE, "chromium": _CHROMIUM_NOTE, "video": _VIDEO_NOTE}


# The *real* Docker client (for DOCKER_HOST). Some releases (Debian 12, Ubuntu LTS) have no docker-cli
# package: fall back to Docker's static client and the compose plugin from GitHub. It lives where the
# `docker` shim can find it, never at /usr/local/bin/docker, which belongs to the shim.
_DOCKER_REAL_CLIENT = r"""case "$(uname -m)" in
  x86_64|amd64) A=x86_64; C=x86_64 ;;
  aarch64|arm64) A=aarch64; C=aarch64 ;;
  armv7l|armhf) A=armhf; C=armv7 ;;
  *) A=""; C="" ;;
esac
REAL=""
for c in /usr/bin/docker /usr/local/lib/docker-real/docker; do [ -x "$c" ] && { REAL="$c"; break; }; done
if [ -z "$REAL" ] && [ -n "$A" ]; then
  echo "==> No docker-cli package here: fetching Docker's static client (no daemon)"
  F=$(curl -fsSL "https://download.docker.com/linux/static/stable/$A/" | grep -o 'docker-[0-9][0-9.]*\\.tgz' | sort -uV | tail -n 1)
  if [ -n "$F" ] && curl -fsSL "https://download.docker.com/linux/static/stable/$A/$F" | tar -xz -C /tmp docker/docker; then
    mkdir -p /usr/local/lib/docker-real && install -m 0755 /tmp/docker/docker /usr/local/lib/docker-real/docker
    rm -rf /tmp/docker; REAL=/usr/local/lib/docker-real/docker
  else
    echo "!! could not fetch the Docker client (the docker command still works locally through udocker)"
  fi
fi
if [ -n "$REAL" ] && ! "$REAL" compose version >/dev/null 2>&1 && [ -n "$C" ]; then
  echo "==> Adding the compose plugin"
  mkdir -p /usr/local/lib/docker/cli-plugins
  if curl -fsSL -o /usr/local/lib/docker/cli-plugins/docker-compose "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-$C"; then
    chmod 0755 /usr/local/lib/docker/cli-plugins/docker-compose
  else
    rm -f /usr/local/lib/docker/cli-plugins/docker-compose; echo "!! could not fetch the compose plugin"
  fi
fi
"""


def _udocker_setup():
    """Shell that installs udocker and the ``docker`` / ``drun`` commands (embedded from ``vmtools/``)."""
    shim = (VMTOOLS / "docker").read_text()
    drun = (VMTOOLS / "drun").read_text()
    if not shim.endswith("\n"):
        shim += "\n"
    if not drun.endswith("\n"):
        drun += "\n"
    return f"""echo "==> Installing udocker {UDOCKER_VERSION} (runs containers without a Docker daemon)"
PIPF=""
python3 -m pip install --help 2>/dev/null | grep -q break-system-packages && PIPF="--break-system-packages"
python3 -m pip install $PIPF "udocker=={UDOCKER_VERSION}" || echo "!! pip could not install udocker"
cat > /usr/local/bin/docker <<'RCONSOLE_DOCKER_SHIM'
{shim}RCONSOLE_DOCKER_SHIM
cat > /usr/local/bin/drun <<'RCONSOLE_DRUN'
{drun}RCONSOLE_DRUN
chmod 0755 /usr/local/bin/docker /usr/local/bin/drun
if command -v udocker >/dev/null 2>&1; then
  udocker --allow-root install || echo "!! could not fetch udocker's helper tools now; the first docker run will retry"
fi
"""


_DOCKER_NOTE = """echo "==> Done. 'docker run' now works without a daemon (udocker):"
echo "      docker run --rm python:3.12-slim python -c 'print(42)'"
echo
echo "In a VM, containers run with fakechroot: normal (dynamically linked) programs work, but STATIC"
echo "images such as hello-world cannot. Run those from the rconsole HOST shell (vm mode host)."
echo "Without a daemon there is no: -d, -p, exec/logs, build, compose. For a real engine:"
echo "      export DOCKER_HOST=ssh://user@your-server     # 'vm setup docker' installs the real client"
"""


def _kali_script(family):
    """The Kali toolset: ``kali-linux-headless`` (all the command-line tools, no desktop)."""
    if family != "debian":
        raise ValueError("the 'kali' profile needs a Debian-family (Kali) system")
    base = " ".join(packages("kali", family))
    return f"""#!/bin/sh
# Generated by `vm setup kali` for a kali system.
export DEBIAN_FRONTEND=noninteractive
echo "==> Setting up Kali: {KALI_METAPACKAGE} (the command-line toolset, no desktop)."
echo "    This is several GB and can take a long while; it keeps going if you leave."
# There is no init system in a VM: never let a package try to start a service.
printf '#!/bin/sh\\nexit 101\\n' > /usr/sbin/policy-rc.d && chmod +x /usr/sbin/policy-rc.d
apt-get update || {{ echo "!! package index update failed (no network?)"; rm -f /usr/sbin/policy-rc.d; exit 1; }}
inst() {{
  apt-get install -y --no-install-recommends "$@" || {{
    for p in "$@"; do apt-get install -y --no-install-recommends "$p" \\
      || echo "!! skipped $p (not available on this release)"; done
  }}
}}
inst {base}
if apt-get install -y {KALI_METAPACKAGE}; then
  echo "==> {KALI_METAPACKAGE} installed."
else
  echo "!! {KALI_METAPACKAGE} could not be installed completely; trying {KALI_FALLBACK} instead"
  apt-get install -y {KALI_FALLBACK} || echo "!! {KALI_FALLBACK} failed too: check the messages above, then re-run"
fi
rm -f /usr/sbin/policy-rc.d
echo
echo "==> Installed. A few of the tools:"
for t in nmap sqlmap hydra john nikto gobuster aircrack-ng msfconsole; do
  command -v "$t" >/dev/null 2>&1 && echo "  ok  $t" || echo "  --  $t (not found)"
done
echo
echo "==> Done. Want more? apt install kali-linux-large   (bigger still: kali-linux-everything)"
echo "    Use these tools only on systems you are authorized to test."
"""


def describe():
    """Human-readable profile list."""
    width = max(len(p) for p in PROFILES)
    return "\n".join(f"  {name:<{width}}  {text}" for name, text in PROFILES.items())


def quoted_path_cmd(path):
    """Shell command that runs the generated script at ``path`` (inside the VM)."""
    return f"sh {shlex.quote(path)}"
