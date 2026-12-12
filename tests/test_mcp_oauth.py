"""OAuth sign-in for the MCP endpoint (Claude app, claude.ai): discovery, registration, approval page, tokens."""
import base64
import hashlib
import secrets
import time
import unittest
from urllib.parse import parse_qs, urlsplit

import helpers  # noqa: F401

import config
import mcpoauth as o
import mcpserver as m
from test_mcp import McpBase

REDIRECT = "https://claude.ai/api/mcp/auth_callback"


def pkce():
    verifier = secrets.token_urlsafe(48)
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


class OAuthBase(McpBase):
    def setUp(self):
        super().setUp()
        config.MCP_OAUTH = True
        o.reload()
        o._throttle._fails.clear()
        o._token_throttle._fails.clear()
        self._clients_file = o._path()
        self._clients_file.unlink(missing_ok=True)

    def tearDown(self):
        config.MCP_OAUTH = True
        self._clients_file.unlink(missing_ok=True)
        o.reload()
        super().tearDown()

    def register(self, redirect=REDIRECT, name="Claude"):
        r = self.c.post("/oauth/register", json={"client_name": name, "redirect_uris": [redirect]})
        self.assertEqual(r.status_code, 201, r.data)
        return r.get_json()["client_id"]

    def params(self, cid, challenge, **kw):
        p = {"response_type": "code", "client_id": cid, "redirect_uri": REDIRECT, "state": "xyz",
             "code_challenge": challenge, "code_challenge_method": "S256"}
        p.update(kw)
        return p

    def approve(self, cid, challenge, **kw):
        form = dict(self.params(cid, challenge), decision="allow", username="ark", password="adminpass123",
                    preset="full", approval="exec")
        form.update(kw)
        return self.c.post("/oauth/authorize", data=form)

    def code_of(self, resp):
        self.assertEqual(resp.status_code, 303, resp.data)
        q = parse_qs(urlsplit(resp.headers["Location"]).query)
        return q["code"][0], q

    def tokens(self, cid, code, verifier, **kw):
        form = {"grant_type": "authorization_code", "code": code, "client_id": cid, "redirect_uri": REDIRECT,
                "code_verifier": verifier}
        form.update(kw)
        return self.c.post("/oauth/token", data=form)

    def connect(self):
        cid = self.register()
        verifier, challenge = pkce()
        code, _ = self.code_of(self.approve(cid, challenge))
        r = self.tokens(cid, code, verifier)
        self.assertEqual(r.status_code, 200, r.data)
        return cid, r.get_json()


class DiscoveryTests(OAuthBase):
    def test_the_401_points_at_the_metadata(self):
        r = self.rpc(None, "ping")
        self.assertEqual(r.status_code, 401)
        self.assertIn('resource_metadata="http://localhost/.well-known/oauth-protected-resource"',
                      r.headers["WWW-Authenticate"])

    def test_metadata_documents(self):
        pr = self.c.get("/.well-known/oauth-protected-resource").get_json()
        self.assertEqual(pr["resource"], "http://localhost/mcp")
        self.assertEqual(pr["authorization_servers"], ["http://localhost"])
        self.assertEqual(self.c.get("/.well-known/oauth-protected-resource/mcp").get_json(), pr)
        md = self.c.get("/.well-known/oauth-authorization-server").get_json()
        self.assertEqual(md["issuer"], "http://localhost")
        self.assertEqual(md["registration_endpoint"], "http://localhost/oauth/register")
        self.assertEqual(md["code_challenge_methods_supported"], ["S256"])
        self.assertEqual(md["token_endpoint_auth_methods_supported"], ["none", "client_secret_post", "client_secret_basic"])

    def test_everything_is_404_while_oauth_or_mcp_is_off(self):
        paths = ("/.well-known/oauth-protected-resource", "/.well-known/oauth-authorization-server")
        config.MCP_OAUTH = False
        for p in paths:
            self.assertEqual(self.c.get(p).status_code, 404)
        self.assertEqual(self.c.post("/oauth/register", json={}).status_code, 404)
        self.assertEqual(self.c.get("/oauth/authorize").status_code, 404)
        self.assertNotIn("resource_metadata", self.rpc(None, "ping").headers["WWW-Authenticate"])
        config.MCP_OAUTH, config.MCP = True, False
        for p in paths:
            self.assertEqual(self.c.get(p).status_code, 404)

    def test_no_login_needed_for_discovery_and_it_is_cross_origin_readable(self):
        r = self.c.get("/.well-known/oauth-authorization-server")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Access-Control-Allow-Origin"], "*")


class RegistrationTests(OAuthBase):
    def test_registers_a_public_client(self):
        r = self.c.post("/oauth/register", json={"client_name": "Claude", "redirect_uris": [REDIRECT]})
        j = r.get_json()
        self.assertEqual(r.status_code, 201)
        self.assertTrue(j["client_id"].startswith("rcc_"))
        self.assertEqual(j["token_endpoint_auth_method"], "none")
        self.assertNotIn("client_secret", j)

    def test_redirect_rules(self):
        ok = ("https://claude.ai/api/mcp/auth_callback", "http://localhost:33418/callback", "http://127.0.0.1:8080/cb",
              "http://[::1]:9000/cb", "cursor://anysphere.cursor-retrieval/oauth/callback")
        bad = ("http://evil.example/cb", "javascript:alert(1)", "https://x.example/cb#frag", "ftp://x/y", "", "/relative",
               "https://x.example/a b", "data:text/html,hi")
        for u in ok:
            self.assertIsNone(o.check_redirect(u), u)
        for u in bad:
            self.assertIsNotNone(o.check_redirect(u), u)
        r = self.c.post("/oauth/register", json={"redirect_uris": ["http://evil.example/cb"]})
        self.assertEqual((r.status_code, r.get_json()["error"]), (400, "invalid_redirect_uri"))
        self.assertEqual(self.c.post("/oauth/register", json={}).status_code, 400)

    def test_names_are_cleaned_and_registrations_are_rate_limited(self):
        r = self.c.post("/oauth/register", json={"client_name": "<b>x</b>\n" + "y" * 200, "redirect_uris": [REDIRECT]})
        self.assertNotIn("<", r.get_json()["client_name"])
        self.assertLessEqual(len(r.get_json()["client_name"]), 60)
        for _ in range(40):
            last = self.c.post("/oauth/register", json={"redirect_uris": [REDIRECT]})
        self.assertEqual(last.status_code, 429)

    def test_registration_works_from_a_browser_origin(self):
        r = self.c.post("/oauth/register", json={"redirect_uris": [REDIRECT]}, headers={"Origin": "https://inspector.example"})
        self.assertEqual(r.status_code, 201)


class GeminiTests(OAuthBase):
    """What the Gemini web app sends: six return addresses, a client secret and a long state."""
    URIS = [f"https://oauth-redirect{h}.googleusercontent.com/{p}/user_bound_custom-mcp-52daa21ec0e98956d5f21956"
            for h in ("", "-sandbox", "-test") for p in ("r", "a")]

    def reg(self, method="client_secret_post"):
        body, status = o.register({"client_name": "Google", "redirect_uris": self.URIS,
                                   "token_endpoint_auth_method": method}, "1.2.3.4")
        self.assertEqual(status, 201, body)
        return body

    def test_six_addresses_and_a_secret_are_accepted(self):
        body = self.reg()
        self.assertEqual(body["redirect_uris"], self.URIS)
        self.assertEqual(body["token_endpoint_auth_method"], "client_secret_post")
        self.assertTrue(body["client_secret"])
        self.assertNotIn(body["client_secret"], o._path().read_text())
        self.assertNotIn("client_secret", self.reg("none"))

    def test_the_secret_is_checked_at_the_token_step(self):
        body = self.reg()
        form = {"grant_type": "refresh_token", "client_id": body["client_id"], "refresh_token": "x"}
        for bad in ({}, {"client_secret": "wrong"}):
            res, status = o.token({**form, **bad}, "1.2.3.4")
            self.assertEqual((status, res["error"]), (401, "invalid_client"))
        res, status = o.token({**form, "client_secret": body["client_secret"]}, "1.2.3.4")
        self.assertEqual(res["error"], "invalid_grant")

    def test_a_newer_protocol_version_can_initialize(self):
        _, tok = self.connect()
        auth = {"Authorization": "Bearer " + tok["access_token"], "MCP-Protocol-Version": "2099-01-01"}
        hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}}
        r = self.c.post("/mcp", json=hello, headers=auth)
        self.assertEqual(r.get_json()["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(self.c.post("/mcp", json={**hello, "method": "ping"}, headers=auth).status_code, 400)

    def test_full_flow_with_a_long_state(self):
        body, state = self.reg(), "s" * 2000
        verifier, challenge = pkce()
        redirect = self.URIS[0]
        resp = self.approve(body["client_id"], challenge, redirect_uri=redirect, state=state)
        back = parse_qs(urlsplit(resp.headers["Location"]).query)
        self.assertEqual(back["state"], [state])
        res = self.tokens(body["client_id"], back["code"][0], verifier, redirect_uri=redirect,
                          client_secret=body["client_secret"])
        self.assertEqual(res.status_code, 200, res.get_json())


class AuthorizeTests(OAuthBase):
    def test_the_page_names_the_app_and_lets_the_redirect_back_through(self):
        cid = self.register()
        _, ch = pkce()
        r = self.c.get("/oauth/authorize", query_string=self.params(cid, ch))
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Claude", r.data)
        self.assertNotIn(b"This is not Claude", r.data)
        # form-action would also block the redirect back to the app after Allow (the button then does nothing)
        self.assertNotIn("form-action", r.headers["Content-Security-Policy"])

    def test_a_stranger_redirect_gets_a_warning(self):
        cid = self.register(redirect="https://attacker.example/cb", name="Claude")
        _, ch = pkce()
        r = self.c.get("/oauth/authorize", query_string=self.params(cid, ch, redirect_uri="https://attacker.example/cb"))
        self.assertIn(b"This is not Claude", r.data)
        self.assertIn(b"attacker.example", r.data)

    def test_bad_redirect_is_a_page_never_a_redirect(self):
        cid = self.register()
        _, ch = pkce()
        for p in (self.params(cid, ch, redirect_uri="https://evil.example/cb"),
                  self.params("rcc_nonexistent0000000000", ch, redirect_uri="http://evil.example/cb")):
            r = self.c.get("/oauth/authorize", query_string=p)
            self.assertEqual(r.status_code, 400)
            self.assertNotIn("Location", r.headers)

    def test_an_app_that_never_registered_still_gets_the_page_with_a_warning(self):
        _, ch = pkce()
        r = self.c.get("/oauth/authorize", query_string=self.params("some-google-client-id", ch,
                                                                    redirect_uri="http://localhost:7777/cb"))
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"This is not Claude", r.data)

    def test_unregistered_app_full_flow_with_a_basic_auth_client(self):
        v, ch = pkce()
        form = dict(self.params("some-google-client-id", ch, redirect_uri="http://localhost:7777/cb"), decision="allow",
                    username="ark", password="adminpass123", preset="full", approval="exec")
        code, _ = self.code_of(self.c.post("/oauth/authorize", data=form))
        basic = base64.b64encode(b"some-google-client-id:ignored-secret").decode()
        r = self.c.post("/oauth/token", headers={"Authorization": "Basic " + basic},
                        data={"grant_type": "authorization_code", "code": code, "code_verifier": v,
                              "redirect_uri": "http://localhost:7777/cb"})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.rpc(r.get_json()["access_token"], "ping").status_code, 200)

    def test_pkce_is_required(self):
        cid = self.register()
        for kw in ({"code_challenge_method": "plain"}, {"code_challenge": ""}, {"response_type": "token"}):
            _, ch = pkce()
            r = self.c.get("/oauth/authorize", query_string=self.params(cid, ch, **kw))
            self.assertEqual(r.status_code, 302)
            self.assertIn("error=", r.headers["Location"])
            self.assertTrue(r.headers["Location"].startswith(REDIRECT))

    def test_wrong_resource_is_refused(self):
        cid = self.register()
        _, ch = pkce()
        r = self.c.get("/oauth/authorize", query_string=self.params(cid, ch, resource="https://other.example/mcp"))
        self.assertIn("invalid_target", r.headers["Location"])
        r = self.c.get("/oauth/authorize", query_string=self.params(cid, ch, resource="http://localhost/mcp"))
        self.assertEqual(r.status_code, 200)

    def test_a_login_cookie_alone_is_not_an_approval(self):
        cid = self.register()
        _, ch = pkce()
        a = self.admin()
        page = a.get("/oauth/authorize", query_string=self.params(cid, ch))
        self.assertIn(b"Signed in as <b>ark</b>", page.data)
        r = a.post("/oauth/authorize", data=dict(self.params(cid, ch), decision="allow", preset="full", approval="exec"))
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Wrong username or password", r.data)
        r = a.post("/oauth/authorize", data=dict(self.params(cid, ch), decision="allow", password="adminpass123",
                                                 preset="read", approval="exec"))
        self.assertEqual(r.status_code, 303)

    def test_wrong_password_and_throttle(self):
        cid = self.register()
        _, ch = pkce()
        for _ in range(3):
            r = self.approve(cid, ch, password="nope")
            self.assertIn(b"Wrong username or password", r.data)
        r = self.approve(cid, ch)
        self.assertIn(b"Too many failed attempts", r.data)

    def test_any_account_can_approve_but_only_an_admin_gets_rconsole_commands(self):
        cid = self.register()
        v, ch = pkce()
        code, _ = self.code_of(self.approve(cid, ch, username="alice", password="longenough1", console="1"))
        self.assertEqual(self.tokens(cid, code, v).status_code, 200)
        (rec,) = m.list_tokens()
        self.assertEqual((rec["user"], rec["console"]), ("alice", False))

    def test_deny_goes_back_with_access_denied(self):
        cid = self.register()
        _, ch = pkce()
        r = self.c.post("/oauth/authorize", data=dict(self.params(cid, ch), decision="deny"))
        self.assertEqual(r.status_code, 303)
        self.assertIn("error=access_denied", r.headers["Location"])
        self.assertIn("state=xyz", r.headers["Location"])

    def test_the_form_post_cannot_come_from_another_site(self):
        cid = self.register()
        _, ch = pkce()
        form = dict(self.params(cid, ch), decision="allow", username="ark", password="adminpass123", preset="full")
        r = self.c.post("/oauth/authorize", data=form, headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        r = self.c.post("/oauth/authorize", data=form, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(r.status_code, 403)

    def test_redirect_carries_code_state_and_issuer(self):
        cid = self.register()
        _, ch = pkce()
        code, q = self.code_of(self.approve(cid, ch))
        self.assertEqual(q["state"], ["xyz"])
        self.assertEqual(q["iss"], ["http://localhost"])
        self.assertGreaterEqual(len(code), 40)


class TokenTests(OAuthBase):
    def test_full_flow_then_the_token_works_on_mcp(self):
        cid, tk = self.connect()
        self.assertEqual(tk["token_type"], "Bearer")
        self.assertEqual(tk["expires_in"], 3600)
        self.assertTrue(tk["access_token"].startswith("rcm_"))
        self.assertTrue(tk["refresh_token"].startswith("rcr_"))
        r = self.rpc(tk["access_token"], "tools/list")
        self.assertEqual(r.status_code, 200)
        self.assertIn("bash", {t["name"] for t in r.get_json()["result"]["tools"]})
        self.assertEqual(self.rpc(tk["access_token"], "ping").status_code, 200)

    def test_the_grant_is_a_normal_token_with_the_chosen_limits(self):
        cid = self.register()
        v, ch = pkce()
        code, _ = self.code_of(self.approve(cid, ch, preset="read", approval="all"))
        self.tokens(cid, code, v)
        (rec,) = m.list_tokens()
        self.assertEqual((rec["preset"], rec["approval"], rec["user"], rec["console"]), ("read", "all", "ark", False))
        self.assertEqual(rec["oauth"], "Claude")
        self.assertIn("Claude oauth", rec["name"])
        self.assertFalse(rec["expired"])

    def test_read_preset_has_no_write_tools(self):
        cid = self.register()
        v, ch = pkce()
        code, _ = self.code_of(self.approve(cid, ch, preset="read"))
        tk = self.tokens(cid, code, v).get_json()
        names = {t["name"] for t in self.rpc(tk["access_token"], "tools/list").get_json()["result"]["tools"]}
        self.assertNotIn("write", names)

    def test_pkce_verifier_must_match(self):
        cid = self.register()
        v, ch = pkce()
        code, _ = self.code_of(self.approve(cid, ch))
        r = self.tokens(cid, code, pkce()[0])
        self.assertEqual((r.status_code, r.get_json()["error"]), (400, "invalid_grant"))
        self.assertEqual(self.tokens(cid, code, v).status_code, 400)       # the code is gone after one try

    def test_code_is_single_use_and_replay_revokes_the_grant(self):
        cid = self.register()
        v, ch = pkce()
        code, _ = self.code_of(self.approve(cid, ch))
        first = self.tokens(cid, code, v)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.rpc(first.get_json()["access_token"], "ping").status_code, 200)
        self.assertEqual(self.tokens(cid, code, v).status_code, 400)
        self.assertEqual(m.list_tokens(), [])
        self.assertEqual(self.rpc(first.get_json()["access_token"], "ping").status_code, 401)

    def test_code_is_bound_to_client_and_redirect(self):
        cid, other = self.register(), self.register()
        v, ch = pkce()
        code, _ = self.code_of(self.approve(cid, ch))
        self.assertEqual(self.tokens(other, code, v).status_code, 400)
        code, _ = self.code_of(self.approve(cid, ch))
        self.assertEqual(self.tokens(cid, code, v, redirect_uri="https://evil.example/cb").status_code, 400)

    def test_code_expires(self):
        cid = self.register()
        v, ch = pkce()
        code, _ = self.code_of(self.approve(cid, ch))
        for item in o._codes.values():
            item["exp"] = time.time() - 1
        self.assertEqual(self.tokens(cid, code, v).status_code, 400)

    def test_unsupported_grants_and_json_bodies(self):
        self.assertEqual(self.c.post("/oauth/token", data={"grant_type": "password"}).get_json()["error"],
                         "unsupported_grant_type")
        self.assertEqual(self.c.post("/oauth/token", json={"grant_type": "client_credentials"}).status_code, 400)
        self.assertEqual(self.c.get("/oauth/token").status_code, 405)

    def test_token_responses_are_not_cached(self):
        cid, _ = self.connect()
        r = self.c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": "x", "client_id": cid})
        self.assertEqual(r.headers["Cache-Control"], "no-store")

    def test_failed_token_requests_are_throttled(self):
        for _ in range(3):
            self.c.post("/oauth/token", data={"grant_type": "authorization_code", "code": "nope"})
        r = self.c.post("/oauth/token", data={"grant_type": "authorization_code", "code": "nope"})
        self.assertEqual(r.status_code, 429)


class RefreshTests(OAuthBase):
    def refresh(self, cid, rt):
        return self.c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt, "client_id": cid})

    def test_refresh_rotates_and_the_old_access_token_stops(self):
        cid, tk = self.connect()
        r = self.refresh(cid, tk["refresh_token"])
        self.assertEqual(r.status_code, 200, r.data)
        new = r.get_json()
        self.assertNotEqual(new["refresh_token"], tk["refresh_token"])
        self.assertEqual(self.rpc(new["access_token"], "ping").status_code, 200)
        self.assertEqual(self.rpc(tk["access_token"], "ping").status_code, 401)
        self.assertEqual(len(m.list_tokens()), 1)

    def test_an_expired_access_token_is_a_401_that_is_not_counted_as_an_attack(self):
        cid, tk = self.connect()
        tid = tk["access_token"].split(".")[0][4:]
        m._load()["tokens"][tid]["expires"] = time.time() - 5
        for _ in range(5):
            self.assertEqual(self.rpc(tk["access_token"], "ping").status_code, 401)
        r = self.refresh(cid, tk["refresh_token"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.rpc(r.get_json()["access_token"], "ping").status_code, 200)

    def test_refresh_needs_the_same_client(self):
        cid, tk = self.connect()
        other = self.register()
        self.assertEqual(self.refresh(other, tk["refresh_token"]).status_code, 400)
        self.assertEqual(self.refresh(cid, "rcr_00000000." + "a" * 43).status_code, 400)

    def test_a_replaced_refresh_token_seen_late_revokes_the_grant(self):
        cid, tk = self.connect()
        self.assertEqual(self.refresh(cid, tk["refresh_token"]).status_code, 200)
        self.assertEqual(self.refresh(cid, tk["refresh_token"]).status_code, 400)     # inside the grace: a retry
        self.assertEqual(len(m.list_tokens()), 1)
        for t in m._load()["tokens"].values():
            t["oauth"]["rotated"] = time.time() - 600
        self.assertEqual(self.refresh(cid, tk["refresh_token"]).status_code, 400)     # outside it: theft
        self.assertEqual(m.list_tokens(), [])

    def test_revoke_and_turn_off_cut_the_client_off(self):
        cid, tk = self.connect()
        (rec,) = m.list_tokens()
        m.update_token(rec["id"], {"enabled": False})
        self.assertEqual(self.rpc(tk["access_token"], "ping").status_code, 401)
        self.assertEqual(self.refresh(cid, tk["refresh_token"]).status_code, 400)
        m.update_token(rec["id"], {"enabled": True})
        self.assertEqual(self.refresh(cid, tk["refresh_token"]).status_code, 200)
        m.revoke(rec["id"])
        self.assertEqual(self.refresh(cid, tk["refresh_token"]).status_code, 400)

    def test_refresh_works_after_the_client_list_is_lost(self):
        cid, tk = self.connect()
        self._clients_file.unlink(missing_ok=True)
        o.reload()
        self.assertEqual(self.refresh(cid, tk["refresh_token"]).status_code, 200)

    def test_reauthorizing_replaces_the_grant_instead_of_piling_up(self):
        cid, _ = self.connect()
        v, ch = pkce()
        code, _ = self.code_of(self.approve(cid, ch, preset="read"))
        self.tokens(cid, code, v)
        (rec,) = m.list_tokens()
        self.assertEqual(rec["preset"], "read")

    def test_deleting_the_account_removes_its_grants(self):
        self.connect()
        m.purge_user("ark")
        self.assertEqual(m.list_tokens(), [])

    def test_survives_a_reload_from_disk(self):
        cid, tk = self.connect()
        m.reload()
        self.assertEqual(self.rpc(tk["access_token"], "ping").status_code, 200)
        self.assertEqual(self.refresh(cid, tk["refresh_token"]).status_code, 200)


if __name__ == "__main__":
    unittest.main()
