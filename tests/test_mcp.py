"""MCP server: the endpoint, tokens, presets, approvals, rate limit, audit and the hard stops."""
import json
import os
import time
import unittest

import helpers  # noqa: F401

import app as rapp
import auth
import config
import dashboard
import mcpserver as m
from test_services import Base


class McpBase(Base):
    def setUp(self):
        super().setUp()
        config.MCP = True
        config.MCP_APPROVAL_WAIT = 0
        m.revoke(None)
        m.reload()
        m._throttle._fails.clear()
        m._recent.clear()
        m._pending.clear()
        m._approved.clear()
        m._denied.clear()
        m._calls.clear()
        m._runtime.clear()
        dashboard._audit.clear()
        dashboard._audit_loaded = True
        self.c = rapp.app.test_client()
        self.n = 0

    def tearDown(self):
        config.MCP = False
        m.revoke(None)
        super().tearDown()

    def token(self, **kw):
        f = {"name": kw.pop("name", "t%d" % self.n), "user": "ark", "preset": "read", "approval": "exec",
             "target": "host"}
        f.update(kw)
        self.n += 1
        days = f.pop("days", 30)
        tok, rec = m.create_token("ark", f, days)
        self.assertTrue(tok, rec)
        return tok

    def rpc(self, tok, method, params=None, rid=1, ip="127.0.0.1", **extra):
        body = {"jsonrpc": "2.0", "method": method}
        if rid is not None:
            body["id"] = rid
        if params is not None:
            body["params"] = params
        h = {"Authorization": f"Bearer {tok}"} if tok else {}
        return self.c.post("/mcp", json=body, headers=h, environ_overrides={"REMOTE_ADDR": ip}, **extra)

    def call(self, tok, name, args=None, **kw):
        r = self.rpc(tok, "tools/call", {"name": name, "arguments": args or {}}, **kw)
        self.assertEqual(r.status_code, 200, r.data)
        res = r.get_json()["result"]
        return res["isError"], res["content"][0]["text"]

    def tools(self, tok):
        return {t["name"] for t in self.rpc(tok, "tools/list").get_json()["result"]["tools"]}


class EndpointTests(McpBase):
    def test_off_by_default_answers_404(self):
        config.MCP = False
        tok = self.token()
        self.assertEqual(self.rpc(tok, "ping").status_code, 404)
        self.assertEqual(self.c.get("/mcp").status_code, 404)

    def test_needs_a_valid_token(self):
        self.assertEqual(self.rpc(None, "ping").status_code, 401)
        self.assertEqual(self.rpc("rcm_deadbeef." + "a" * 43, "ping").status_code, 401)
        r = self.rpc("garbage", "ping")
        self.assertEqual(r.status_code, 401)
        self.assertIn("Bearer", r.headers["WWW-Authenticate"])

    def test_a_login_session_is_not_a_token(self):
        a = self.admin()
        r = a.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(r.status_code, 401)

    def test_a_token_in_the_url_is_ignored(self):
        tok = self.token()
        r = self.c.post(f"/mcp?token={tok}", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(r.status_code, 401)

    def test_failed_attempts_are_throttled(self):
        tok = self.token()
        for _ in range(3):
            self.assertEqual(self.rpc("rcm_00000000." + "b" * 43, "ping").status_code, 401)
        self.assertEqual(self.rpc(tok, "ping").status_code, 429)           # even the right token waits

    def test_cross_origin_browser_posts_are_blocked(self):
        tok = self.token()
        r = self.c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                        headers={"Authorization": f"Bearer {tok}", "Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)

    def test_get_and_delete_are_not_offered(self):
        self.assertEqual(self.c.get("/mcp").status_code, 405)
        self.assertEqual(self.c.delete("/mcp").status_code, 405)

    def test_handshake(self):
        tok = self.token()
        r = self.rpc(tok, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}}).get_json()["result"]
        self.assertEqual(r["protocolVersion"], "2025-03-26")
        self.assertEqual(r["serverInfo"]["name"], "rconsole")
        self.assertIn("tools", r["capabilities"])
        newer = self.rpc(tok, "initialize", {"protocolVersion": "2099-01-01"}).get_json()["result"]
        self.assertEqual(newer["protocolVersion"], m.PROTOCOLS[0])
        self.assertEqual(self.rpc(tok, "notifications/initialized", rid=None).status_code, 202)
        self.assertEqual(self.rpc(tok, "ping").get_json()["result"], {})
        self.assertEqual(self.rpc(tok, "no/such").get_json()["error"]["code"], -32601)

    def test_bad_bodies(self):
        tok = self.token()
        h = {"Authorization": f"Bearer {tok}"}
        self.assertEqual(self.c.post("/mcp", data="{nope", headers=h, content_type="application/json").status_code, 400)
        self.assertEqual(self.c.post("/mcp", json={"id": 1}, headers=h).get_json()["error"]["code"], -32600)
        self.assertEqual(self.c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                     headers=dict(h, **{"MCP-Protocol-Version": "1999-01-01"})).status_code, 400)

    def test_batches(self):
        tok = self.token()
        r = self.c.post("/mcp", json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                      {"jsonrpc": "2.0", "method": "notifications/initialized"}],
                        headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual([x["id"] for x in r.get_json()], [1])


class TokenTests(McpBase):
    def test_creation_is_admin_only_and_returns_the_secret_once(self):
        body = {"name": "laptop", "user": "ark", "preset": "read", "target": "host", "days": 7}
        self.assertEqual(self.user().post("/api/mcp/tokens", json=body).status_code, 403)
        self.assertEqual(rapp.app.test_client().post("/api/mcp/tokens", json=body).status_code, 403)
        r = self.admin().post("/api/mcp/tokens", json=body)
        d = r.get_json()
        self.assertTrue(d["ok"])
        self.assertRegex(d["token"], r"^rcm_[0-9a-f]{8}\.[A-Za-z0-9_-]{43}$")
        self.assertNotIn("hash", d["record"])
        secret = d["token"].split(".", 1)[1]
        self.assertNotIn(secret, (config.DATA_DIR / "mcp.json").read_text())      # only a hash is stored
        self.assertNotIn(secret, json.dumps(m.list_tokens()))
        self.assertEqual(oct(os.stat(config.DATA_DIR / "mcp.json").st_mode & 0o777), "0o600")
        self.assertEqual(self.rpc(d["token"], "ping").status_code, 200)

    def test_validation(self):
        bad = [({"name": "", "user": "ark"}, "name"), ({"name": "x", "user": "nobody"}, "account"),
               ({"name": "x", "user": "ark", "preset": "root"}, "preset"),
               ({"name": "x", "user": "ark", "approval": "never"}, "approval"),
               ({"name": "x", "user": "ark", "target": "/etc"}, "target"),
               ({"name": "x", "user": "ark", "ips": ["not-an-ip"]}, "IP"),
               ({"name": "x", "user": "alice", "target": "host"}, "host")]
        for fields, word in bad:
            tok, err = m.create_token("ark", fields, 30)
            self.assertIsNone(tok)
            self.assertIn(word, err, fields)
        self.assertIsNone(m.create_token("ark", {"name": "x", "user": "ark"}, 999)[0])
        self.token(name="dup")
        self.assertIn("exists", m.create_token("ark", {"name": "DUP", "user": "ark"}, 30)[1])

    def test_revoke_disable_and_expiry(self):
        tok = self.token()
        tid = tok[4:12]
        self.assertTrue(m.update_token(tid, {"enabled": False})[0])
        self.assertEqual(self.rpc(tok, "ping").status_code, 401)
        m.update_token(tid, {"enabled": True})
        self.assertEqual(self.rpc(tok, "ping").status_code, 200)
        m._load()["tokens"][tid]["expires"] = time.time() - 5
        self.assertEqual(self.rpc(tok, "ping").status_code, 401)
        self.assertTrue(m.update_token(tid, {}, extend_days=7)[0])
        self.assertEqual(self.rpc(tok, "ping").status_code, 200)
        self.assertEqual(m.revoke(tid), 1)
        self.assertEqual(self.rpc(tok, "ping").status_code, 401)

    def test_survives_a_restart(self):
        tok = self.token()
        m.reload()
        self.assertEqual(self.rpc(tok, "ping").status_code, 200)

    def test_ip_allow_list(self):
        tok = self.token(ips=["203.0.113.0/24"])
        self.assertEqual(self.rpc(tok, "ping", ip="203.0.113.9").status_code, 200)
        self.assertEqual(self.rpc(tok, "ping", ip="198.51.100.1").status_code, 401)

    def test_deleting_the_account_removes_its_tokens(self):
        auth.create_user("bob", "longenough1")
        tok, _ = m.create_token("ark", {"name": "bobs", "user": "bob", "target": "auto"}, 30)
        self.assertEqual(self.rpc(tok, "ping").status_code, 200)
        import cmd_users
        cmd_users.remove_user("bob")
        self.assertEqual(self.rpc(tok, "ping").status_code, 401)
        self.assertEqual(m.list_tokens(), [])

    def test_risk_labels(self):
        self.assertEqual(m.risk({"preset": "read", "approval": "exec", "target": "auto", "user": "alice"}), "low")
        self.assertEqual(m.risk({"preset": "full", "approval": "off", "target": "auto", "user": "alice"}), "medium")
        self.assertEqual(m.risk({"preset": "full", "approval": "off", "target": "host", "user": "ark"}), "high")
        self.assertEqual(m.risk({"preset": "read", "approval": "exec", "target": "host", "user": "ark"}), "medium")

    def test_rate_limit(self):
        tok = self.token(rate=2)
        self.assertFalse(self.call(tok, "rconsole_info")[0])
        self.assertFalse(self.call(tok, "rconsole_info")[0])
        err, text = self.call(tok, "rconsole_info")
        self.assertTrue(err)
        self.assertIn("rate limit", text)


class PresetTests(McpBase):
    def test_tools_follow_the_preset(self):
        read, edit, full = (self.tools(self.token(preset=p)) for p in ("read", "edit", "full"))
        self.assertIn("bash", read)
        self.assertNotIn("write", read)
        self.assertNotIn("edit", read)
        self.assertIn("write", edit)
        self.assertNotIn("bash_kill", edit)
        self.assertIn("bash_kill", full)
        for t in (read, edit, full):
            self.assertNotIn("web_fetch", t)                    # no network tools: not needed, SSRF surface
            self.assertNotIn("rconsole", t)                     # off unless the token asks for it
        self.assertIn("rconsole", self.tools(self.token(preset="full", console=True)))

    def test_a_tool_outside_the_preset_is_refused(self):
        tok = self.token(preset="read")
        r = self.rpc(tok, "tools/call", {"name": "write", "arguments": {"path": "x", "content": "y"}})
        self.assertIn("error", r.get_json())

    def test_tool_annotations(self):
        tools = {t["name"]: t for t in self.rpc(self.token(preset="full"), "tools/list").get_json()["result"]["tools"]}
        self.assertTrue(tools["read"]["annotations"]["readOnlyHint"])
        self.assertFalse(tools["bash"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["bash"]["inputSchema"]["required"])

    def test_read_preset_runs_only_read_only_commands(self):
        tok = self.token(preset="read")
        err, text = self.call(tok, "bash", {"command": "echo hello"})
        self.assertFalse(err, text)
        self.assertIn("hello", text)
        err, text = self.call(tok, "bash", {"command": "touch /tmp/mcp-should-not-exist"})
        self.assertTrue(err)
        self.assertIn("read-only", text)
        self.assertFalse(os.path.exists("/tmp/mcp-should-not-exist"))
        err, text = self.call(tok, "bash", {"command": "echo hi > /tmp/mcp-should-not-exist"})
        self.assertTrue(err)


class ApprovalTests(McpBase):
    def test_a_changing_command_waits_for_approval_and_runs_once(self):
        tok = self.token(preset="full", approval="exec")
        marker = config.DATA_DIR / "workspace" / "mcp-marker"
        cmd = f"touch {marker}"
        err, text = self.call(tok, "bash", {"command": cmd})
        self.assertTrue(err)
        self.assertIn("approval pending", text)
        self.assertFalse(marker.exists())
        pend = m.pending()
        self.assertEqual(len(pend), 1)
        self.assertIn("touch", pend[0]["summary"])
        err, _ = self.call(tok, "bash", {"command": cmd})                    # asking again does not pile up
        self.assertEqual(len(m.pending()), 1)
        self.assertTrue(m.decide(pend[0]["id"], True)[0])
        err, text = self.call(tok, "bash", {"command": cmd})
        self.assertFalse(err, text)
        self.assertTrue(marker.exists())
        marker.unlink()
        err, text = self.call(tok, "bash", {"command": cmd})                 # the approval was for one call
        self.assertTrue(err)
        self.assertFalse(marker.exists())

    def test_approval_is_for_that_exact_call(self):
        tok = self.token(preset="full", approval="exec")
        self.call(tok, "bash", {"command": "touch a"})
        m.decide(m.pending()[0]["id"], True)
        err, text = self.call(tok, "bash", {"command": "touch b"})
        self.assertTrue(err)
        self.assertIn("approval pending", text)

    def test_deny_stops_the_same_call_at_once(self):
        tok = self.token(preset="full")
        self.call(tok, "bash", {"command": "touch d"})
        m.decide(m.pending()[0]["id"], False)
        err, text = self.call(tok, "bash", {"command": "touch d"})
        self.assertTrue(err)
        self.assertIn("denied", text)
        self.assertEqual(m.pending(), [])

    def test_waiting_call_is_released_by_the_decision(self):
        import threading
        config.MCP_APPROVAL_WAIT = 5
        tok = self.token(preset="full")
        marker = config.DATA_DIR / "workspace" / "mcp-waited"
        out = {}
        t = threading.Thread(target=lambda: out.update(r=self.call(tok, "bash", {"command": f"touch {marker}"})))
        t.start()
        for _ in range(100):
            if m.pending():
                break
            time.sleep(0.02)
        m.decide(m.pending()[0]["id"], True)
        t.join(8)
        self.assertFalse(out["r"][0], out["r"])
        self.assertTrue(marker.exists())
        marker.unlink()

    def test_off_never_asks_and_all_also_asks_for_writes(self):
        f = config.DATA_DIR / "workspace" / "mcp-off"
        tok = self.token(preset="full", approval="off")
        self.assertFalse(self.call(tok, "bash", {"command": f"touch {f}"})[0])
        self.assertTrue(f.exists())
        f.unlink()
        tok = self.token(preset="full", approval="all")
        err, text = self.call(tok, "write", {"path": str(f), "content": "x"})
        self.assertIn("approval pending", text)
        tok = self.token(preset="full", approval="exec")
        self.assertFalse(self.call(tok, "write", {"path": str(f), "content": "x"})[0])
        self.assertEqual(f.read_text(), "x")
        f.unlink()

    def test_revoking_clears_waiting_requests(self):
        tok = self.token(preset="full")
        self.call(tok, "bash", {"command": "touch z"})
        self.assertEqual(len(m.pending()), 1)
        m.revoke(tok[4:12])
        self.assertEqual(m.pending(), [])

    def test_dashboard_can_approve(self):
        tok = self.token(preset="full")
        self.call(tok, "bash", {"command": "touch q"})
        pid = m.pending()[0]["id"]
        a = self.admin()
        self.assertEqual(self.user().post("/api/dashboard/action", json={"action": "mcp.approve", "pid": pid}).status_code, 403)
        r = a.post("/api/dashboard/action", json={"action": "mcp.approve", "pid": pid})
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(a.post("/api/dashboard/action", json={"action": "mcp.approve", "pid": pid}).status_code, 400)


class HardStopTests(McpBase):
    def test_destructive_host_commands_are_refused_for_every_token(self):
        tok = self.token(preset="full", approval="off")
        err, text = self.call(tok, "bash", {"command": "rm -rf /"})
        self.assertTrue(err)
        self.assertIn("refused", text)

    def test_server_secrets_stay_out_of_reach(self):
        for p in ("read", "full"):
            tok = self.token(preset=p, approval="exec")
            for path in ("secret.key", "users.json", "mcp.json", "settings.json"):
                err, text = self.call(tok, "read", {"path": str(config.DATA_DIR / path)})
                self.assertTrue(err, path)
                self.assertNotIn("hash", text.lower().replace("off limits", ""))
        tok = self.token(preset="read")
        err, text = self.call(tok, "bash", {"command": f"cat {config.DATA_DIR}/secret.key"})
        self.assertTrue(err)
        self.assertIn("secrets", text)
        err, text = self.call(tok, "bash", {"command": "cat mcp.json"})
        self.assertTrue(err)
        tok = self.token(preset="full", approval="exec")
        err, text = self.call(tok, "bash", {"command": f"cat {config.DATA_DIR}/users.json"})
        self.assertIn("approval pending", text)                                # a person decides, not the agent

    def test_console_tool_allow_list(self):
        c = m.classify_console
        self.assertEqual(c("service list")[0], "read")
        self.assertEqual(c("service")[0], "read")
        self.assertEqual(c("service add bot python bot.py")[0], "exec")
        self.assertEqual(c("expose")[0], "read")
        self.assertEqual(c("expose 8080 site")[0], "exec")
        self.assertEqual(c("vm status")[0], "read")
        self.assertEqual(c("vm run ls")[0], "exec")
        self.assertEqual(c("jobs")[0], "read")
        for bad in ("mcp new x", "sudo service list", "env set A=1", "auser bob", "ruser bob", "rconsole update",
                    "reboot", "backup restore --yes", "cluster init", "vm remove all", "vm reset", "vm shell",
                    "agent", "service list; rm -rf /", "service list | cat", "echo hi", ""):
            self.assertIsNone(c(bad)[0], bad)

    def test_console_tool_runs_and_obeys_the_policy(self):
        tok = self.token(preset="full", console=True, approval="exec")
        err, text = self.call(tok, "rconsole", {"command": "service list"})
        self.assertFalse(err, text)
        err, text = self.call(tok, "rconsole", {"command": "mcp new sneaky --preset full"})
        self.assertTrue(err)
        self.assertIn("not available", text)
        self.assertEqual(m.list_tokens().__len__(), 1)                           # no token was made through MCP
        err, text = self.call(tok, "rconsole", {"command": "service add x sleep 1"})
        self.assertIn("approval pending", text)
        ro = self.token(preset="edit", console=True)
        self.assertFalse(self.call(ro, "rconsole", {"command": "service list"})[0])
        err, text = self.call(ro, "rconsole", {"command": "service add x sleep 1"})
        self.assertTrue(err)
        self.assertIn("read-only", text)


class FileToolTests(McpBase):
    def test_write_read_edit_and_cwd_carry_over(self):
        tok = self.token(preset="edit", approval="exec")
        f = str(config.DATA_DIR / "workspace" / "mcp-file.txt")
        os.makedirs(os.path.dirname(f), exist_ok=True)
        self.assertFalse(self.call(tok, "write", {"path": f, "content": "one\ntwo\n"})[0])
        err, text = self.call(tok, "read", {"path": f})
        self.assertIn("two", text)
        self.assertFalse(self.call(tok, "edit", {"path": f, "old_string": "two", "new_string": "three"})[0])
        with open(f) as fh:
            self.assertEqual(fh.read(), "one\nthree\n")
        self.assertTrue(self.call(tok, "bash", {"command": f"echo x >> {f}"})[0])        # edit preset: no changing shell
        os.unlink(f)

    def test_info_tool(self):
        tok = self.token(preset="read")
        err, text = self.call(tok, "rconsole_info")
        self.assertFalse(err)
        self.assertIn("'ark'", text)
        self.assertIn("host", text)
        self.assertIn("approval", text.lower())


class AuditTests(McpBase):
    def test_calls_and_refusals_are_audited_without_secrets(self):
        tok = self.token(name="ci-bot", preset="read")
        self.call(tok, "bash", {"command": "echo hi"})
        self.call(tok, "bash", {"command": "touch nope"})
        self.call(tok, "bash", {"command": "echo GITHUB_TOKEN=ghp_abcdefghijklmnopqrstuvwxyz0123456789"})
        recent = m.recent()
        self.assertEqual(len(recent), 3)
        self.assertTrue(all(e["token"] == "ci-bot" for e in recent))
        self.assertFalse(recent[1]["ok"])                       # newest first: the refused `touch` is in the middle
        self.assertNotIn("ghp_abcdefghijklmnopqrstuvwxyz", json.dumps(recent))
        events = dashboard.recent_audit(10)
        self.assertTrue(any(e["actor"] == "mcp:ci-bot" and e["action"] == "mcp.bash" for e in events))

    def test_dashboard_section(self):
        tok = self.token(preset="full")
        self.call(tok, "bash", {"command": "touch pend"})
        a = self.admin()
        d = a.get("/api/dashboard/data?section=mcp").get_json()
        self.assertTrue(d["enabled"])
        self.assertEqual(len(d["tokens"]), 1)
        self.assertEqual(len(d["pending"]), 1)
        self.assertNotIn("hash", json.dumps(d))
        self.assertNotIn(tok.split(".", 1)[1], json.dumps(d))
        self.assertEqual(self.user().get("/api/dashboard/data?section=mcp").status_code, 403)
        r = a.post("/api/dashboard/action", json={"action": "mcp.token.revoke", "id": tok[4:12]})
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(self.rpc(tok, "ping").status_code, 401)


class CommandTests(McpBase):
    def run_cmd(self, line):
        import interp
        sess = __import__("state").get_session("ark") or __import__("state").new_session("ark")
        tab = {"id": "t", "name": "t", "cwd": "/", "isTerminal": False, "cmd": "", "history": [], "gen": None, "prompt": None}
        del sess
        out = interp.process(tab, "ark", True, "ark", line)
        return out["output"] if isinstance(out, dict) else out

    def test_needs_sudo(self):
        self.assertIn("requires sudo", self.run_cmd("mcp list"))

    def test_new_list_revoke(self):
        out = self.run_cmd("sudo mcp new demo --preset edit --days 7 --ip 203.0.113.0/24")
        self.assertIn("rcm_", out)
        self.assertIn("only once", out)
        tok = next(w for w in out.split() if w.startswith("rcm_"))
        self.assertEqual(self.rpc(tok, "ping", ip="203.0.113.5").status_code, 200)
        self.assertEqual(self.rpc(tok, "ping", ip="198.51.100.5").status_code, 401)
        self.assertIn("demo", self.run_cmd("sudo mcp list"))
        self.assertNotIn(tok.split(".", 1)[1], self.run_cmd("sudo mcp list"))
        self.assertIn("revoked", self.run_cmd(f"sudo mcp revoke {tok[4:12]}").lower())
        self.assertIn("No tokens", self.run_cmd("sudo mcp list"))

    def test_bad_options_are_explained(self):
        self.assertIn("preset", self.run_cmd("sudo mcp new x --preset root"))
        self.assertIn("usage", self.run_cmd("sudo mcp new"))

    def test_pending_and_approve(self):
        tok = self.token(preset="full")
        self.call(tok, "bash", {"command": "touch cp"})
        pid = m.pending()[0]["id"]
        self.assertIn(pid, self.run_cmd("sudo mcp pending"))
        self.assertIn("approved", self.run_cmd(f"sudo mcp approve {pid}"))


if __name__ == "__main__":
    unittest.main()


class AutoTargetTests(McpBase):
    def test_auto_uses_the_only_vm_when_no_default_is_set(self):
        import sandbox
        from unittest import mock
        with mock.patch.object(sandbox, "resolve", side_effect=sandbox.NeedVmChoice(["alpine"], empty=False)), \
                mock.patch.object(sandbox, "installed_vms", return_value=["alpine"]):
            self.assertEqual(m._auto_target("alice"), "vm:alpine")
        with mock.patch.object(sandbox, "resolve", side_effect=sandbox.NeedVmChoice(["a", "b"], empty=False)), \
                mock.patch.object(sandbox, "installed_vms", return_value=["a", "b"]):
            self.assertIsNone(m._auto_target("alice"))
        with mock.patch.object(sandbox, "resolve", return_value=object()):
            self.assertIsNone(m._auto_target("alice"))


class PersistenceTests(McpBase):
    def test_changes_trigger_an_immediate_backup(self):
        from unittest import mock
        import backup
        calls = []
        with mock.patch.object(backup, "configured", return_value=True), \
                mock.patch.object(backup, "backup_now", side_effect=lambda **k: calls.append(k) or (True, "ok")):
            tok = self.token()
            for _ in range(100):
                if calls:
                    break
                time.sleep(0.02)
            self.assertEqual(calls[0].get("reason"), "mcp")
            n = len(calls)
            m.revoke(tok[4:12])
            for _ in range(100):
                if len(calls) > n:
                    break
                time.sleep(0.02)
            self.assertGreater(len(calls), n)

    def test_no_backup_attempt_when_not_configured(self):
        from unittest import mock
        import backup
        with mock.patch.object(backup, "configured", return_value=False), \
                mock.patch.object(backup, "backup_now") as bn:
            self.token()
            time.sleep(0.1)
            bn.assert_not_called()

    def test_usage_counters_stay_out_of_the_backed_up_file(self):
        tok = self.token()
        self.rpc(tok, "ping")
        self.assertEqual(m.list_tokens()[0]["calls"], 1)
        saved = json.loads((config.DATA_DIR / "mcp.json").read_text())["tokens"][tok[4:12]]
        self.assertNotIn("calls", saved)
        self.assertNotIn("last_used", saved)
        self.assertNotIn("mcp-usage.json", __import__("backup").INCLUDE_TOP)

    def test_restore_brings_tokens_back_private(self):
        import backup
        self.assertIn("mcp.json", backup.INCLUDE_TOP)
        tok = self.token()
        (config.DATA_DIR / "mcp.json").unlink()
        m.reload()
        self.assertEqual(self.rpc(tok, "ping").status_code, 401)
        m.revoke(None)


class VmTargetTests(McpBase):
    def test_vm_target_is_accepted_for_an_installed_vm_only(self):
        from unittest import mock
        import sandbox
        base = {"name": "vmtok", "user": "ark", "preset": "read", "target": "vm:alpine"}
        with mock.patch.object(sandbox, "installed_vms", return_value=["alpine"]):
            tok, rec = m.create_token("ark", base, 30)
            self.assertTrue(tok, rec)
            self.assertEqual(rec["target"], "vm:alpine")
        with mock.patch.object(sandbox, "installed_vms", return_value=["debian"]):
            tok, err = m.create_token("ark", dict(base, name="other"), 30)
            self.assertIsNone(tok)
            self.assertIn("no VM called 'alpine'", err)
            self.assertIn("debian", err)

    def test_dashboard_lists_plain_vm_names(self):
        from unittest import mock
        import sandbox
        with mock.patch.object(sandbox, "installed_vms", return_value=["alpine"]):
            d = dashboard._mcp_view()
        self.assertTrue(all(u["systems"] == ["alpine"] for u in d["users"]))
