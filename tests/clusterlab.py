"""A tiny lab: real Rconsole nodes as subprocesses on localhost, driven over HTTP.

Used by test_cluster_live.py. Every node is a separate process with its own data directory, exactly like
three separate Render services / VPSes would be (only the network is loopback)."""
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
KEY = "lab-cluster-key-0123456789abcdefghij"
ADMIN = ("ark", "Adm1nPassw0rd")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(fn, timeout=30, every=0.3, what="condition"):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = fn()
            if last:
                return last
        except Exception as e:           # noqa: BLE001 - polling
            last = e
        time.sleep(every)
    raise AssertionError(f"timed out waiting for {what} (last: {last!r})")


class Node:
    def __init__(self, lab, name, join=(), key=KEY, role="auto", env=None):
        self.lab, self.name, self.join, self.key, self.role = lab, name, tuple(join), key, role
        self.extra_env = dict(env or {})
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.data = lab.dir / name / "data"
        self.log = lab.dir / name / "log.txt"
        self.proc = None
        self.http = requests.Session()

    def start(self, wipe=False):
        if wipe:
            shutil.rmtree(self.data, ignore_errors=True)
        self.data.parent.mkdir(parents=True, exist_ok=True)
        env = {"PATH": os.environ["PATH"], "HOME": str(self.lab.dir / "home"), "PORT": str(self.port),
               "RCONSOLE_DATA_DIR": str(self.data), "RCONSOLE_APPS_HOME": str(self.data / "apps-home"), "RCONSOLE_SERVER": "builtin", "RCONSOLE_VM": "0",
               "RCONSOLE_ADMIN_PASSWORD": ADMIN[1], "RCONSOLE_CLUSTER_KEY": self.key,
               "RCONSOLE_CLUSTER_NAME": self.name, "RCONSOLE_CLUSTER_URL": self.url,
               "RCONSOLE_CLUSTER_ROLE": self.role, "RCONSOLE_CLUSTER_JOIN": ",".join(self.join),
               "RCONSOLE_KEEPALIVE": "0", "PYTHONUNBUFFERED": "1", **self.extra_env}
        (self.lab.dir / "home").mkdir(exist_ok=True)
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "tests" / "clusternode.py")], env=env,
                                     stdout=self._open_log(), stderr=subprocess.STDOUT, cwd=ROOT,
                                     start_new_session=True)
        self.http = requests.Session()
        wait_for(lambda: self.healthy(), 40, what=f"{self.name} to start")
        return self

    def _open_log(self):
        if getattr(self, "_logf", None):
            self._logf.close()
        self._logf = open(self.log, "ab")
        return self._logf

    def healthy(self):
        try:
            return requests.get(self.url + "/healthz", timeout=2).ok
        except requests.RequestException:
            return False

    def stop(self, kill=False):
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL if kill else signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
        if getattr(self, "_logf", None):
            self._logf.close()
            self._logf = None

    # --- HTTP helpers
    def login(self, user=ADMIN[0], pw=ADMIN[1]):
        r = self.http.post(self.url + "/login", data={"username": user, "password": pw}, allow_redirects=False,
                           timeout=10)
        return r.status_code == 302

    def run(self, cmd, tab="lab"):
        r = self.http.post(self.url + "/api/run", json={"cmd": cmd, "tab": tab}, timeout=60)
        j = r.json()
        return (j.get("output") or j.get("error") or "") if isinstance(j, dict) else str(j)

    def action(self, action, **data):
        r = self.http.post(self.url + "/api/dashboard/action", json={"action": action, **data}, timeout=30)
        return r.json()

    def users(self):
        r = self.http.get(self.url + "/api/dashboard/data", params={"section": "users"}, timeout=10)
        return r.json()

    def write_file(self, path, text):
        r = self.http.post(self.url + "/api/file", json={"path": path, "content": text}, timeout=20)
        return r

    def read_file(self, path):
        r = self.http.get(self.url + "/api/file", params={"path": path}, timeout=20)
        return r.json().get("content") if r.ok else None

    def status(self):
        r = self.http.get(self.url + "/api/cluster/nodes", timeout=5)
        return r.json()

    def tail_log(self, n=25):
        try:
            return "\n".join(self.log.read_text(errors="replace").splitlines()[-n:])
        except OSError:
            return ""


class Lab:
    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="rclab-"))
        self.nodes = []

    def node(self, name, **kw):
        n = Node(self, name, **kw)
        self.nodes.append(n)
        return n

    def close(self):
        for n in self.nodes:
            n.stop(kill=True)
        shutil.rmtree(self.dir, ignore_errors=True)
