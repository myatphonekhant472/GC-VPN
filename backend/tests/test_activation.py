import http.client
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
from http.server import ThreadingHTTPServer

os.environ["GC_CODE_PEPPER"] = "test-pepper-0123456789abcdef"
_tmp = tempfile.mkdtemp()
os.environ["GC_DB_PATH"] = os.path.join(_tmp, "test.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import gc_activation as g  # noqa: E402

DUMMY_VLESS = "vless://00000000-0000-4000-8000-000000000000@example.invalid:443?security=reality#GC-Test"
DUMMY_SS = "ss://YWVzLTI1Ni1nY206ZHVtbXk=@example.invalid:8388#GC-Test"


class ActivationTest(unittest.TestCase):
    def test_create_and_activate_vless(self):
        code = g.create_code("Test Customer", "vless", DUMMY_VLESS, 30, 1, "Basic")
        self.assertTrue(code.startswith("GC-"))
        status, payload = g.activate(code.lower().replace("-", " "), "device-1")
        self.assertEqual(status, 200)
        self.assertEqual(payload["config"], DUMMY_VLESS)
        self.assertEqual(payload["protocol"], "vless")

    def test_code_not_stored_plaintext(self):
        code = g.create_code("Hash Check", "outline", DUMMY_SS, 30, 3, "Standard")
        conn = g.connect()
        rows = conn.execute("SELECT code_hash FROM codes").fetchall()
        conn.close()
        self.assertNotIn(g.normalize(code), [r["code_hash"] for r in rows])

    def test_config_encrypted_at_rest(self):
        g.create_code("Encrypted", "vless", DUMMY_VLESS, 30, 1, "Basic")
        conn = g.connect()
        stored = conn.execute(
            "SELECT config FROM codes WHERE customer='Encrypted'").fetchone()["config"]
        conn.close()
        self.assertTrue(stored.startswith("enc:v1:"))
        self.assertNotIn(DUMMY_VLESS, stored)

    def test_device_limit(self):
        code = g.create_code("One Device", "vless", DUMMY_VLESS, 30, 1, "Basic")
        self.assertEqual(g.activate(code, "phone-a")[0], 200)
        self.assertEqual(g.activate(code, "phone-a")[0], 200)  # same device ok
        status, payload = g.activate(code, "phone-b")
        self.assertEqual((status, payload["error"]), (403, "device_limit"))

    def test_expired_and_revoked_and_invalid(self):
        code = g.create_code("Expired", "vless", DUMMY_VLESS, -1, 1, "Basic")
        self.assertEqual(g.activate(code, "d1")[1]["error"], "expired")
        code2 = g.create_code("Revoked", "vless", DUMMY_VLESS, 30, 1, "Basic")
        conn = g.connect()
        conn.execute("UPDATE codes SET revoked=1 WHERE customer='Revoked'")
        conn.commit(); conn.close()
        self.assertEqual(g.activate(code2, "d1")[1]["error"], "revoked")
        self.assertEqual(g.activate("GC-XXXX-XXXX", "d1")[0], 404)


class AdminTest(unittest.TestCase):
    TOKEN = "test-admin-token-0123456789"

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), g.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        os.environ["GC_ADMIN_TOKEN"] = self.TOKEN
        g._login_hits.clear()
        g._hits.clear()

    def req(self, method, path, form=None, cookie=None):
        body = urllib.parse.urlencode(form) if form is not None else None
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if cookie:
            headers["Cookie"] = cookie
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body, headers)
        resp = conn.getresponse()
        text = resp.read().decode()
        conn.close()
        return resp.status, dict(resp.getheaders()), text

    def login(self):
        status, headers, _ = self.req("POST", "/admin/login", {"token": self.TOKEN})
        self.assertEqual(status, 303)
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        return cookie.split(";")[0]

    def csrf(self, cookie):
        status, _, page = self.req("GET", "/admin", cookie=cookie)
        self.assertEqual(status, 200)
        return re.search(r'name=csrf value=([0-9a-f]+)', page).group(1), page

    def test_admin_disabled_without_token(self):
        del os.environ["GC_ADMIN_TOKEN"]
        self.assertEqual(self.req("GET", "/admin")[0], 404)
        self.assertEqual(self.req("POST", "/admin/login", {"token": "x"})[0], 404)

    def test_login_required_and_wrong_token(self):
        status, _, page = self.req("GET", "/admin")
        self.assertEqual(status, 200)
        self.assertIn("Admin token", page)
        self.assertEqual(self.req("POST", "/admin/login", {"token": "wrong"})[0], 401)
        self.assertEqual(self.req("POST", "/admin/create", {})[0], 401)

    def test_create_list_and_actions(self):
        cookie = self.login()
        csrf, _ = self.csrf(cookie)
        # CSRF missing -> 403
        form = {"customer": "Web Customer", "protocol": "vless", "plan": "Basic",
                "days": "30", "devices": "1", "key": DUMMY_VLESS}
        self.assertEqual(self.req("POST", "/admin/create", form, cookie)[0], 403)
        form["csrf"] = csrf
        status, _, page = self.req("POST", "/admin/create", form, cookie)
        self.assertEqual(status, 200)
        code = re.search(r'GC-[A-Z0-9]{4}-[A-Z0-9]{4}', page).group(0)
        self.assertEqual(g.activate(code, "web-device")[0], 200)
        # List shows customer but never key or code hash
        _, page = self.csrf(cookie)
        self.assertIn("Web Customer", page)
        self.assertNotIn(DUMMY_VLESS, page)
        self.assertNotIn(g.code_hash(code), page)
        row_id = [r for r in g.list_customers() if r["customer"] == "Web Customer"][0]["id"]
        # Extend, reset devices, revoke
        before = [r for r in g.list_customers() if r["id"] == row_id][0]["expires_at"]
        self.req("POST", "/admin/extend", {"csrf": csrf, "id": row_id, "days": 10}, cookie)
        after = [r for r in g.list_customers() if r["id"] == row_id][0]["expires_at"]
        self.assertEqual(after - before, 10 * 86400)
        self.req("POST", "/admin/reset-devices", {"csrf": csrf, "id": row_id}, cookie)
        self.assertEqual(g.activate(code, "other-device")[0], 200)
        self.req("POST", "/admin/revoke", {"csrf": csrf, "id": row_id}, cookie)
        self.assertEqual(g.activate(code, "web-device")[1]["error"], "revoked")
        # Logout clears cookie
        status, headers, _ = self.req("POST", "/admin/logout", {"csrf": csrf}, cookie)
        self.assertEqual(status, 303)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])

    def test_bad_create_rejected(self):
        cookie = self.login()
        csrf, _ = self.csrf(cookie)
        form = {"csrf": csrf, "customer": "Bad", "protocol": "vless", "plan": "Basic",
                "days": "30", "devices": "1", "key": "not-a-key"}
        self.assertEqual(self.req("POST", "/admin/create", form, cookie)[0], 400)

    def test_login_rate_limit(self):
        old = g.LOGIN_RATE_LIMIT
        g.LOGIN_RATE_LIMIT = 3
        try:
            for _ in range(3):
                self.assertEqual(self.req("POST", "/admin/login", {"token": "wrong"})[0], 401)
            self.assertEqual(self.req("POST", "/admin/login", {"token": self.TOKEN})[0], 429)
        finally:
            g.LOGIN_RATE_LIMIT = old



    def test_build_uri_mirrors_3xui_external_proxy_and_encryption(self):
        import json as _json, base64 as _b64
        inbound = {
            "protocol": "vless", "port": 443, "listen": "",
            "enable": True, "remark": "Singapore",
            "settings": _json.dumps({"encryption": "mlkem768x25519plus.native.0rtt.KEY",
                                     "clients": []}),
            "streamSettings": _json.dumps({
                "network": "raw", "security": "reality",
                "externalProxy": [{"forceTls": "same",
                                   "dest": "cdn.example.invalid",
                                   "port": 8443, "remark": ""}],
                "realitySettings": {
                    "serverNames": ["www.example.com"],
                    "shortIds": ["ab12"],
                    "settings": {"publicKey": "PUBKEY-_abc",
                                 "serverName": "wrong.example.com",
                                 "mldsa65Verify": "PQV"}}}),
        }
        client = {"id": "11111111-2222-4333-8444-555555555555",
                  "email": "u", "flow": "xtls-rprx-vision", "enable": True}
        uri = g._build_client_uri(inbound, client, "203.0.113.7")
        self.assertIn("@cdn.example.invalid:8443", uri)
        self.assertIn("type=tcp", uri)
        self.assertIn("encryption=mlkem768x25519plus", uri)
        self.assertIn("sni=www.example.com", uri)
        self.assertIn("pqv=PQV", uri)
        lines = g._subscription_body_diagnostic(
            _b64.b64encode((uri + "\n").encode()))
        joined = "\n".join(lines)
        self.assertIn("enums: type=tcp security=reality", joined)
        self.assertIn("encryption=mlkem", joined)
        self.assertIn("pbk_charset=b64url", joined)
        self.assertIn("spx_first=slash", joined)

if __name__ == "__main__":
    unittest.main()


class FakePanel:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def update_client(self, email, expiry_ms=None, enable=None):
        self.calls.append(("update", email, expiry_ms, enable))
        if self.fail:
            raise g.PanelError("mock panel down")

    def reset_traffic(self, email):
        self.calls.append(("reset", email))
        if self.fail:
            raise g.PanelError("mock panel down")


class PanelSyncTest(AdminTest):
    def setUp(self):
        super().setUp()
        self.fake = FakePanel()
        self.old = g.panel_client
        g.panel_client = lambda: self.fake

    def tearDown(self):
        g.panel_client = self.old

    def _create(self, name):
        cookie = self.login()
        csrf, _ = self.csrf(cookie)
        form = {"csrf": csrf, "customer": name, "protocol": "vless",
                "plan": "Basic", "days": "30", "devices": "1",
                "key": DUMMY_VLESS, "panel_email": name.lower()}
        status, _, page = self.req("POST", "/admin/create", form, cookie)
        self.assertEqual(status, 200, page)
        row = [r for r in g.list_customers() if r["customer"] == name][0]
        return cookie, csrf, row

    def test_create_extend_revoke_sync(self):
        cookie, csrf, row = self._create("SyncUser")
        self.assertEqual(row["panel_email"], "syncuser")
        self.assertEqual(row["panel_sync"], "synced")
        self.assertEqual(self.fake.calls[0][0:2], ("update", "syncuser"))
        self.assertTrue(self.fake.calls[0][3])  # enable
        before = row["expires_at"]
        status, _, page = self.req("POST", "/admin/extend",
            {"csrf": csrf, "id": row["id"], "days": 30, "reset_traffic": "1"}, cookie)
        self.assertEqual(status, 200)
        self.assertIn("3x-ui", page)
        after = [r for r in g.list_customers() if r["id"] == row["id"]][0]
        self.assertEqual(after["expires_at"] - before, 30 * 86400)
        updates = [c for c in self.fake.calls if c[0] == "update"]
        self.assertEqual(updates[-1][2], after["expires_at"] * 1000)
        self.assertIn(("reset", "syncuser"), self.fake.calls)
        self.req("POST", "/admin/revoke", {"csrf": csrf, "id": row["id"]}, cookie)
        updates = [c for c in self.fake.calls if c[0] == "update"]
        self.assertEqual(updates[-1], ("update", "syncuser", None, False))

    def test_extend_panel_failure_keeps_backend(self):
        cookie, csrf, row = self._create("FailUser")
        self.fake.fail = True
        status, _, page = self.req("POST", "/admin/extend",
            {"csrf": csrf, "id": row["id"], "days": 30}, cookie)
        # 200 + error page, never 502: Cloudflare replaces origin 502
        # with its own Bad gateway page, hiding the Burmese error.
        self.assertEqual(status, 200)
        self.assertIn("mock panel down", page)
        after = [r for r in g.list_customers() if r["id"] == row["id"]][0]
        self.assertEqual(after["expires_at"], row["expires_at"])
        self.assertEqual(after["panel_sync"], "extend sync failed")

    def test_panel_client_legacy_and_new_api(self):
        os.environ["GC_PANEL_URL"] = "https://panel.example.invalid/secret"
        os.environ["GC_PANEL_TOKEN"] = "dummy-token"
        try:
            client = g.PanelClient()
            calls = []

            state = {"expiryTime": 1, "enable": True}
            def fake_request(method, path, payload=None, form=False, raw=False):
                calls.append((method, path, payload))
                if path.startswith("/panel/api/clients/get/"):
                    raise g.PanelError("not found")
                if path == "/panel/api/inbounds/list":
                    import json as _j
                    return {"success": True, "obj": [{"id": 7, "settings": _j.dumps(
                        {"clients": [{"id": "uuid-1", "email": "a@b", "totalGB": 100,
                                      **state}]})}]}
                if path.startswith("/panel/api/inbounds/updateClient/"):
                    import json as _j
                    sent = _j.loads(payload["settings"])["clients"][0]
                    state.update(expiryTime=sent["expiryTime"], enable=sent["enable"])
                return {"success": True, "obj": None}

            client._request = fake_request
            client.update_client("a@b", expiry_ms=123000, enable=False)
            last = [c for c in calls if "updateClient" in c[1]][-1]
            self.assertEqual(last[1], "/panel/api/inbounds/updateClient/uuid-1")
            sent = __import__("json").loads(last[2]["settings"])["clients"][0]
            self.assertEqual(sent["expiryTime"], 123000)
            self.assertEqual(sent["totalGB"], 100)  # preserved
            self.assertFalse(sent["enable"])
            # credentials never in URL
            self.assertNotIn("dummy-token", str(calls))
        finally:
            del os.environ["GC_PANEL_URL"], os.environ["GC_PANEL_TOKEN"]


class PanelV3ReadBackTest(AdminTest):
    """v3.12 clients/* shape: get -> {obj:{client:{...},inboundIds:[..]}}."""

    def _client(self, persist=True):
        os.environ["GC_PANEL_URL"] = "https://panel.example.invalid/secret"
        os.environ["GC_PANEL_TOKEN"] = "dummy-token"
        client = g.PanelClient()
        state = {"email": "Toe Toe", "uuid": "u-1", "totalGB": 100,
                 "expiryTime": 111, "enable": True, "subId": "s1"}
        calls = []
        def fake_request(method, path, payload=None, form=False, raw=False):
            calls.append((method, path, payload))
            if path.startswith("/panel/api/clients/get/"):
                return {"success": True, "obj": {"client": dict(state),
                        "inboundIds": [3], "traffic": {"up": 1}}}
            if path.startswith("/panel/api/clients/update/"):
                if persist:
                    state.update(payload)
                return {"success": True, "obj": None}
            return {"success": True, "obj": None}
        client._request = fake_request
        return client, state, calls

    def tearDown(self):
        os.environ.pop("GC_PANEL_URL", None)
        os.environ.pop("GC_PANEL_TOKEN", None)

    def test_v3_update_persists_and_whitelists(self):
        client, state, calls = self._client()
        client.update_client("Toe Toe", expiry_ms=999000, enable=True)
        upd = [c for c in calls if "/clients/update/" in c[1]][0]
        self.assertEqual(upd[2]["expiryTime"], 999000)
        self.assertEqual(upd[2]["totalGB"], 100)
        self.assertNotIn("traffic", upd[2])
        self.assertNotIn("inboundIds", upd[2])
        self.assertEqual(state["expiryTime"], 999000)

    def test_v3_silent_drop_is_surfaced(self):
        client, state, calls = self._client(persist=False)
        with self.assertRaises(g.PanelError):
            client.update_client("Toe Toe", expiry_ms=999000, enable=True)


class ResyncTest(AdminTest):
    def setUp(self):
        super().setUp()
        self.fake = FakePanel()
        self.old = g.panel_client
        g.panel_client = lambda: self.fake

    def tearDown(self):
        g.panel_client = self.old

    def test_resync_links_and_pushes_without_adding_days(self):
        # Row created before sync existed: no panel_email.
        g.create_code("Old User", "vless", DUMMY_VLESS, 120, 1, "Basic")
        row = [r for r in g.list_customers() if r["customer"] == "Old User"][0]
        self.assertEqual(row["panel_email"], "")
        cookie = self.login(); csrf, _ = self.csrf(cookie)
        status, _, page = self.req("POST", "/admin/resync",
            {"csrf": csrf, "id": row["id"], "panel_email": "olduser"}, cookie)
        self.assertEqual(status, 200, page)
        after = [r for r in g.list_customers() if r["id"] == row["id"]][0]
        self.assertEqual(after["expires_at"], row["expires_at"])  # no days added
        self.assertEqual(after["panel_email"], "olduser")
        self.assertEqual(after["panel_sync"], "synced")
        self.assertEqual(self.fake.calls[-1],
                         ("update", "olduser", row["expires_at"] * 1000, True))

    def test_extend_unlinked_warns(self):
        g.create_code("NoLink", "vless", DUMMY_VLESS, 30, 1, "Basic")
        row = [r for r in g.list_customers() if r["customer"] == "NoLink"][0]
        cookie = self.login(); csrf, _ = self.csrf(cookie)
        status, _, page = self.req("POST", "/admin/extend",
            {"csrf": csrf, "id": row["id"], "days": 90}, cookie)
        self.assertEqual(status, 200)
        self.assertIn("Resync", page)
        self.assertEqual(self.fake.calls, [])  # nothing pushed to panel


class PanelFailurePageTest(AdminTest):
    """Panel timeout/connect/unexpected errors -> Burmese error page (200),
    never a dropped connection or origin 502; healthz keeps working."""

    def setUp(self):
        super().setUp()
        self.old = g.panel_client

    def tearDown(self):
        g.panel_client = self.old

    def _row(self, name):
        g.create_code(name, "vless", DUMMY_VLESS, 30, 1, "Basic",
                      panel_email=name.lower(), panel_sync="synced")
        return [r for r in g.list_customers() if r["customer"] == name][0]

    def test_resync_panel_timeout_returns_error_page(self):
        class SlowPanel:
            def update_client(self, *a, **k):
                raise g.PanelError("panel မဆက်သွယ်နိုင်ပါ (TimeoutError)")
        g.panel_client = lambda: SlowPanel()
        row = self._row("TimeoutUser")
        cookie = self.login(); csrf, _ = self.csrf(cookie)
        status, _, page = self.req("POST", "/admin/resync",
            {"csrf": csrf, "id": row["id"], "panel_email": "timeoutuser"}, cookie)
        self.assertEqual(status, 200)
        self.assertIn("Resync မအောင်မြင်ပါ", page)
        self.assertEqual(self.req("GET", "/healthz")[0], 200)

    def test_extend_unexpected_exception_returns_error_page(self):
        class BoomPanel:
            def update_client(self, *a, **k):
                raise RuntimeError("boom-secret-should-not-render")
            def reset_traffic(self, *a, **k):
                raise RuntimeError("boom")
        g.panel_client = lambda: BoomPanel()
        row = self._row("BoomUser")
        cookie = self.login(); csrf, _ = self.csrf(cookie)
        status, _, page = self.req("POST", "/admin/extend",
            {"csrf": csrf, "id": row["id"], "days": 30}, cookie)
        self.assertEqual(status, 200)
        self.assertIn("အမှားတစ်ခုဖြစ်သွားပါတယ်", page)
        self.assertNotIn("boom-secret-should-not-render", page)
        after = [r for r in g.list_customers() if r["id"] == row["id"]][0]
        self.assertEqual(after["expires_at"], row["expires_at"])
        self.assertEqual(self.req("GET", "/healthz")[0], 200)

    def test_panel_request_timeout_is_panel_error_with_short_timeout(self):
        os.environ["GC_PANEL_URL"] = "https://panel.example.invalid/secret"
        os.environ["GC_PANEL_TOKEN"] = "dummy-token"
        try:
            client = g.PanelClient()
            seen = {}
            class FakeOpener:
                def open(self, req, timeout=None):
                    seen["timeout"] = timeout
                    raise TimeoutError("timed out")
            client.opener = FakeOpener()
            with self.assertRaises(g.PanelError):
                client._request("GET", "/panel/api/clients/get/x")
            self.assertLessEqual(seen["timeout"], 10)
            # Timeout must not fall through to a second legacy call.
            with self.assertRaises(g.PanelError):
                client.get_client("x")
        finally:
            os.environ.pop("GC_PANEL_URL", None)
            os.environ.pop("GC_PANEL_TOKEN", None)

    def test_panel_client_uses_ipv4_doh_handlers_and_classifies_error(self):
        # Regression 2026-12-21: admin Extend failed URLError while the
        # subscription panel-fallback read worked -- panel API used
        # default system-DNS handlers (IPv6/fake-IP on the Acer).
        os.environ["GC_PANEL_URL"] = "https://panel.example.invalid/secret"
        os.environ["GC_PANEL_TOKEN"] = "dummy-token"
        try:
            client = g.PanelClient()
            handler_types = [type(h) for h in client.opener.handlers]
            self.assertIn(g._IPv4HTTPHandler, handler_types)
            self.assertIn(g._IPv4HTTPSHandler, handler_types)
            calls = []
            class RefusingOpener:
                def open(self, req, timeout=None):
                    calls.append(1)
                    raise urllib.error.URLError(
                        ConnectionRefusedError(111, "refused"))
            client.opener = RefusingOpener()
            with self.assertRaises(g.PanelError) as ctx:
                client._request("POST", "/panel/api/clients/update/x", {})
            self.assertIn("connection refused", str(ctx.exception))
            self.assertNotIn("panel.example", str(ctx.exception))
            self.assertEqual(len(calls), 2)  # one safe retry
        finally:
            os.environ.pop("GC_PANEL_URL", None)
            os.environ.pop("GC_PANEL_TOKEN", None)


class DeleteTest(AdminTest):
    """Delete removes the backend record only; the 3x-ui client (which may
    be shared by other records) must not be touched."""

    def setUp(self):
        super().setUp()
        self.fake = FakePanel()
        self.panel_lookups = []
        self.old = g.panel_client
        def lookup():
            self.panel_lookups.append(1)
            return self.fake
        g.panel_client = lookup

    def tearDown(self):
        g.panel_client = self.old

    def test_delete_removes_code_devices_and_skips_panel(self):
        code = g.create_code("Delete Me", "vless", DUMMY_VLESS, 30, 2,
                             "Basic", panel_email="Owner",
                             panel_sync="synced")
        self.assertEqual(g.activate(code, "phone-1")[0], 200)
        row = [r for r in g.list_customers()
               if r["customer"] == "Delete Me"][0]
        # Auth required
        self.assertEqual(self.req("POST", "/admin/delete",
                                  {"id": row["id"]})[0], 401)
        cookie = self.login(); csrf, page = self.csrf(cookie)
        # Button + confirm dialog rendered
        self.assertIn("/admin/delete", page)
        self.assertIn("အပြီးဖျက်မှာ", page)
        # CSRF required, record survives without it
        self.assertEqual(self.req("POST", "/admin/delete",
                                  {"id": row["id"]}, cookie)[0], 403)
        self.assertIn("Delete Me",
                      [r["customer"] for r in g.list_customers()])
        # Delete succeeds, list no longer shows it
        status, _, page = self.req("POST", "/admin/delete",
            {"csrf": csrf, "id": row["id"]}, cookie)
        self.assertEqual(status, 200)
        self.assertIn("အပြီးဖျက်ပြီးပါပြီ", page)
        self.assertNotIn("Delete Me",
                         [r["customer"] for r in g.list_customers()])
        _, page = self.csrf(cookie)
        self.assertNotIn("Delete Me", page)
        # Device rows gone and the code no longer activates
        conn = g.connect()
        left = conn.execute("SELECT COUNT(*) n FROM devices "
                            "WHERE code_hash=?",
                            (g.code_hash(code),)).fetchone()["n"]
        conn.close()
        self.assertEqual(left, 0)
        self.assertEqual(g.activate(code, "phone-1")[0], 404)
        # Panel never called (shared "Owner" client untouched)
        self.assertEqual(self.fake.calls, [])

    def test_delete_nonexistent_id_error_page(self):
        cookie = self.login(); csrf, _ = self.csrf(cookie)
        status, _, page = self.req("POST", "/admin/delete",
            {"csrf": csrf, "id": 999999}, cookie)
        # 200 + Burmese error page, never 502/crash
        self.assertEqual(status, 200)
        self.assertIn("Customer မတွေ့ပါ", page)
        self.assertEqual(self.fake.calls, [])


class SubscriptionProxyTest(unittest.TestCase):
    """Stored subscription URL must never reach the app: activation returns
    a device-bound /v1/sub/<token> proxy on this backend instead, so import
    and updates only talk to activate.gcworld.me (panel domain may be
    ISP-blocked)."""

    SUB_URL = "https://panel.example.invalid/sub/secret-token"

    def setUp(self):
        self.old_fetch = g.fetch_subscription
        self.fetched = []
        def fake_fetch(url):
            self.fetched.append(url)
            return (b"vless://dummy\n", {
                "subscription-userinfo":
                    "upload=1; download=2; total=100; expire=1893456000",
                "profile-title": "GC Bridge",
                "x-secret-header": "must-not-forward",
            })
        g.fetch_subscription = fake_fetch

    def tearDown(self):
        g.fetch_subscription = self.old_fetch

    def test_activate_returns_proxy_not_panel_url(self):
        code = g.create_code("Proxy User", "vless", self.SUB_URL, 30, 1, "Basic")
        status, payload = g.activate(code, "win-1")
        self.assertEqual(status, 200)
        self.assertNotIn("panel.example.invalid", payload["config"])
        self.assertNotIn("secret-token", payload["config"])
        self.assertTrue(payload["subscription_path"].startswith("/v1/sub/"))
        self.assertTrue(payload["config"].endswith(payload["subscription_path"]))
        token = payload["subscription_path"].split("/")[-1]
        # Token itself is not stored, only its hash.
        conn = g.connect()
        stored = conn.execute("SELECT sub_token_hash FROM devices").fetchall()
        conn.close()
        self.assertNotIn(token, [r["sub_token_hash"] for r in stored])
        # Proxy fetches upstream server-side and forwards metadata headers.
        status, body, headers = g.subscription(token)
        self.assertEqual(status, 200)
        self.assertEqual(self.fetched, [self.SUB_URL])
        self.assertIn(b"vless://dummy", body)
        self.assertIn("total=100", headers["subscription-userinfo"])
        self.assertEqual(headers["profile-title"], "GC Bridge")
        self.assertNotIn("x-secret-header", headers)

    def test_proxy_cut_off_by_revoke_expiry_reset(self):
        code = g.create_code("Cutoff", "vless", self.SUB_URL, 30, 2, "Basic")
        _, payload = g.activate(code, "win-1")
        token = payload["subscription_path"].split("/")[-1]
        self.assertEqual(g.subscription(token)[0], 200)
        self.assertEqual(g.subscription("wrong-token")[0], 404)
        row = [r for r in g.list_customers() if r["customer"] == "Cutoff"][0]
        g.reset_devices_by_id(row["id"])
        self.assertEqual(g.subscription(token)[0], 404)
        _, payload = g.activate(code, "win-1")
        token = payload["subscription_path"].split("/")[-1]
        g.revoke_by_id(row["id"])
        self.assertEqual(g.subscription(token)[0], 403)

    def test_direct_key_unchanged_and_upstream_failure(self):
        code = g.create_code("Direct", "vless", DUMMY_VLESS, 30, 1, "Basic")
        status, payload = g.activate(code, "phone-1")
        self.assertEqual(payload["config"], DUMMY_VLESS)
        self.assertNotIn("subscription_path", payload)
        code2 = g.create_code("Down", "vless", self.SUB_URL, 30, 1, "Basic")
        _, payload = g.activate(code2, "win-1")
        token = payload["subscription_path"].split("/")[-1]
        def boom(url):
            raise g.SubscriptionError("upstream fetch failed (TimeoutError)")
        g.fetch_subscription = boom
        status, body, _ = g.subscription(token)
        self.assertEqual(status, 503)
        self.assertNotIn(b"panel.example", body)

    def test_direct_uri_linked_serves_gb_via_proxy(self):
        # Real VLESS URI in admin connects but shows no GB: linked codes
        # must go through the proxy so panel userinfo reaches the app.
        import base64 as _b64
        import json as _json
        inbound = {
            "protocol": "vless", "port": 443, "enable": True,
            "settings": _json.dumps({"clients": [{
                "id": "11111111-2222-4333-8444-555555555555",
                "email": "gbuser", "totalGB": 107374182400,
                "expiryTime": 1893456000000}]}),
            "clientStats": [{"email": "gbuser", "up": 1073741824,
                             "down": 2147483648, "total": 107374182400,
                             "expiryTime": 1893456000000}],
        }

        class FakePanel:
            def list_inbounds(self):
                return [inbound]

        code = g.create_code("GB User", "vless", DUMMY_VLESS, 30, 1,
                             "Basic", panel_email="gbuser")
        status, payload = g.activate(code, "phone-1")
        self.assertEqual(status, 200)
        self.assertTrue(payload["subscription_path"].startswith("/v1/sub/"))
        self.assertNotIn("example.invalid", payload["config"])
        token = payload["subscription_path"].split("/")[-1]
        old_panel_client = g.panel_client
        g.panel_client = lambda: FakePanel()
        try:
            status, body, headers = g.subscription(token)
        finally:
            g.panel_client = old_panel_client
        self.assertEqual(status, 200)
        self.assertEqual(_b64.b64decode(body).decode().strip(),
                         DUMMY_VLESS)
        self.assertIn("upload=1073741824",
                      headers["subscription-userinfo"])
        self.assertIn("download=2147483648",
                      headers["subscription-userinfo"])
        self.assertIn("total=107374182400",
                      headers["subscription-userinfo"])
        self.assertIn("expire=1893456000",
                      headers["subscription-userinfo"])

    def test_direct_uri_panel_missing_still_connects(self):
        # Wrong/blank panel client must not break connecting: URI is
        # still served, just without GB until the email is fixed.
        import base64 as _b64

        class EmptyPanel:
            def list_inbounds(self):
                return []

        code = g.create_code("No GB", "vless", DUMMY_VLESS, 30, 1,
                             "Basic", panel_email="ghostuser")
        _, payload = g.activate(code, "phone-1")
        token = payload["subscription_path"].split("/")[-1]
        old_panel_client = g.panel_client
        g.panel_client = lambda: EmptyPanel()
        try:
            status, body, headers = g.subscription(token)
        finally:
            g.panel_client = old_panel_client
        self.assertEqual(status, 200)
        self.assertEqual(_b64.b64decode(body).decode().strip(),
                         DUMMY_VLESS)
        self.assertNotIn("subscription-userinfo", headers)

    def test_panel_fallback_builds_reality_uri(self):
        import json as _json
        inbound = {
            "protocol": "vless", "port": 443, "listen": "", "enable": True,
            "remark": "Singapore",
            "settings": _json.dumps({"clients": [{
                "id": "11111111-2222-4333-8444-555555555555",
                "email": "fallbackuser", "flow": "xtls-rprx-vision",
                "enable": True, "totalGB": 107374182400,
                "expiryTime": 1893456000000}]}),
            "streamSettings": _json.dumps({
                "network": "tcp", "security": "reality",
                "realitySettings": {
                    "serverNames": ["", "www.example.com"],
                    "shortIds": ["", "ab12"],
                    "settings": {"publicKey": "PUBKEY",
                                 "fingerprint": "chrome",
                                 "spiderX": "/"}}}),
            "clientStats": [{"email": "fallbackuser", "up": 10,
                             "down": 20, "total": 107374182400,
                             "expiryTime": 1893456000000}],
        }

        class FakePanel:
            def list_inbounds(self):
                return [inbound]

        code = g.create_code("Fallback", "vless", self.SUB_URL, 30, 1,
                             "Basic", panel_email="fallbackuser")
        _, payload = g.activate(code, "win-1")
        token = payload["subscription_path"].split("/")[-1]

        def boom(url):
            raise g.SubscriptionError(
                "upstream fetch failed (connection refused)")
        g.fetch_subscription = boom
        old_panel_client = g.panel_client
        old_doh = g._doh_resolve_ipv4
        g.panel_client = lambda: FakePanel()
        g._doh_resolve_ipv4 = lambda host: (["203.0.113.7"], "doh-test")
        try:
            status, body, headers = g.subscription(token)
        finally:
            g.panel_client = old_panel_client
            g._doh_resolve_ipv4 = old_doh
        self.assertEqual(status, 200)
        # Subscription body must be base64 like 3x-ui emits, or the
        # Hiddify core imports zero proxies.
        import base64 as _b64
        text = _b64.b64decode(body).decode()
        self.assertIn("vless://11111111-2222-4333-8444-555555555555"
                      "@203.0.113.7:443", text)
        for part in ("security=reality", "pbk=PUBKEY", "sid=ab12",
                     "sni=www.example.com", "fp=chrome",
                     "flow=xtls-rprx-vision", "type=tcp"):
            self.assertIn(part, text)
        self.assertIn("upload=10", headers["subscription-userinfo"])
        self.assertIn("total=107374182400",
                      headers["subscription-userinfo"])
        self.assertIn("expire=1893456000",
                      headers["subscription-userinfo"])

    def test_private_subscription_host_refused(self):
        for url in ("https://127.0.0.1/sub/x", "http://192.168.1.1/sub/x",
                    "https://localhost/sub/x", "ftp://example.com/sub/x"):
            with self.assertRaises(g.SubscriptionError):
                g._validate_subscription_url(url)
        self.assertEqual(g._validate_subscription_url(self.SUB_URL), self.SUB_URL)


class FetchSubscriptionErrorTest(unittest.TestCase):
    """Upstream failures must be diagnosable from logs without leaking
    the subscription URL, and self-signed sub ports must still work."""

    def test_reason_classification_no_url(self):
        import socket, ssl, urllib.error
        cases = [
            (urllib.error.URLError(socket.gaierror(-2, "nope")), "dns failed"),
            (urllib.error.URLError(ssl.SSLCertVerificationError("bad")),
             "tls certificate verify failed"),
            (urllib.error.URLError(TimeoutError()), "timeout"),
            (urllib.error.URLError(ConnectionRefusedError(111, "no")),
             "connection refused"),
        ]
        for err, expect in cases:
            self.assertIn(expect, g._fetch_error_reason(err))

    def test_tls_verify_fallback_and_transient_retry(self):
        import ssl, urllib.error
        calls = []
        def flaky(url, context=None):
            calls.append(context is not None)
            if context is None and len(calls) == 1:
                raise urllib.error.URLError(
                    ssl.SSLCertVerificationError("self signed"))
            return b"vless://dummy\n", {"subscription-userinfo": "total=1"}
        old = g._open_subscription
        g._open_subscription = flaky
        try:
            body, headers = g.fetch_subscription(
                "https://panel.example.invalid/sub/secret")
        finally:
            g._open_subscription = old
        self.assertIn(b"vless://dummy", body)
        self.assertEqual(calls, [False, True])  # verified first, then fallback

    def test_connect_ipv4_forces_af_inet(self):
        # Acer has no IPv6 route: AAAA-first DNS gave errno 101.
        import socket
        seen = {}
        real_gai, real_sock = socket.getaddrinfo, socket.socket
        class FakeSock:
            def settimeout(self, t): pass
            def connect(self, addr): seen["addr"] = addr
            def close(self): pass
        def fake_gai(host, port, family, socktype):
            seen["family"] = family
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("203.0.113.7", port))]
        socket.getaddrinfo = fake_gai
        socket.socket = lambda *a: FakeSock()
        try:
            g._connect_ipv4("panel.example.invalid", 2096, 5)
        finally:
            socket.getaddrinfo, socket.socket = real_gai, real_sock
        self.assertEqual(seen["family"], socket.AF_INET)
        self.assertEqual(seen["addr"], ("203.0.113.7", 2096))

    def test_fake_ip_dns_falls_back_to_doh(self):
        # PassWall fake-IP (198.18.0.0/15) is unroutable from the
        # container: connect must use the DoH-resolved real address.
        import socket
        connected = []
        real_gai, real_sock = socket.getaddrinfo, socket.socket
        real_doh = g._doh_resolve_ipv4
        class FakeSock:
            def settimeout(self, t): pass
            def connect(self, addr): connected.append(addr)
            def close(self): pass
        def fake_gai(host, port, family, socktype):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("198.18.0.42", port))]
        socket.getaddrinfo = fake_gai
        socket.socket = lambda *a: FakeSock()
        g._doh_resolve_ipv4 = lambda host: (["203.0.113.9"],
                                            "doh-cloudflare")
        try:
            g._connect_ipv4("panel.example.invalid", 2096, 5)
        finally:
            socket.getaddrinfo, socket.socket = real_gai, real_sock
            g._doh_resolve_ipv4 = real_doh
        self.assertEqual(connected, [("203.0.113.9", 2096)])

    def test_refused_connect_falls_back_to_doh(self):
        import socket
        connected = []
        real_gai, real_sock = socket.getaddrinfo, socket.socket
        real_doh = g._doh_resolve_ipv4
        class FakeSock:
            def settimeout(self, t): pass
            def connect(self, addr):
                connected.append(addr)
                if addr[0] == "203.0.113.7":
                    raise ConnectionRefusedError(111, "refused")
            def close(self): pass
        def fake_gai(host, port, family, socktype):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("203.0.113.7", port))]
        socket.getaddrinfo = fake_gai
        socket.socket = lambda *a: FakeSock()
        g._doh_resolve_ipv4 = lambda host: (["203.0.113.9"],
                                            "doh-google")
        try:
            g._connect_ipv4("panel.example.invalid", 2096, 5)
        finally:
            socket.getaddrinfo, socket.socket = real_gai, real_sock
            g._doh_resolve_ipv4 = real_doh
        self.assertEqual(connected, [("203.0.113.7", 2096),
                                     ("203.0.113.9", 2096)])

    def test_doh_resolve_filters_non_global(self):
        real_fetch = g._doh_fetch_json
        g._doh_cache.clear()
        def fake_fetch(url):
            self.assertIn("name=panel.example.invalid", url)
            return {"Answer": [
                {"type": 5, "data": "alias.example.invalid."},
                {"type": 1, "data": "192.168.1.5"},
                {"type": 1, "data": "198.18.0.9"},
                {"type": 1, "data": "45.33.32.156"},
            ]}
        g._doh_fetch_json = fake_fetch
        try:
            ips, source = g._doh_resolve_ipv4("panel.example.invalid")
        finally:
            g._doh_fetch_json = real_fetch
            g._doh_cache.clear()
        self.assertEqual(ips, ["45.33.32.156"])
        self.assertEqual(source, "doh-cloudflare")

    def test_build_uri_ignores_loopback_listen_and_defaults_fp_spx(self):
        import json as _json
        inbound = {
            "protocol": "vless", "port": 443, "listen": "127.0.0.1",
            "enable": True, "remark": "Singapore",
            "streamSettings": _json.dumps({
                "network": "tcp", "security": "reality",
                "realitySettings": {
                    "serverNames": ["www.example.com"],
                    "shortIds": ["ab12"],
                    "settings": {"publicKey": "PUBKEY"}}}),
        }
        client = {"id": "11111111-2222-4333-8444-555555555555",
                  "email": "u", "flow": "xtls-rprx-vision", "enable": True}
        uri = g._build_client_uri(inbound, client, "panel.example.invalid")
        self.assertIn("@panel.example.invalid:443", uri)
        self.assertNotIn("127.0.0.1", uri)
        self.assertIn("fp=chrome", uri)
        self.assertIn("spx=%2F", uri)

    def test_subscription_diagnostic_hides_values(self):
        import base64 as _b64
        uri = ("vless://11111111-2222-4333-8444-555555555555"
               "@panel.example.invalid:443?type=tcp&security=reality"
               "&pbk=SECRETKEY&sid=ab12#GC")
        lines = g._subscription_body_diagnostic(
            _b64.b64encode((uri + "\n").encode()))
        joined = "\n".join(lines)
        self.assertIn("base64 decodable=yes", joined)
        self.assertIn("outbounds parseable: 1", joined)
        self.assertIn("host_type=hostname", joined)
        self.assertIn("pbk_len=9", joined)
        self.assertNotIn("SECRETKEY", joined)
        self.assertNotIn("11111111", joined)
        self.assertNotIn("panel.example", joined)


    def test_spx_non_path_and_host_ip_and_diagnostic_checks(self):
        import json as _json, base64 as _b64
        inbound = {
            "protocol": "vless", "port": 443, "listen": "",
            "enable": True, "remark": "Singapore",
            "streamSettings": _json.dumps({
                "network": "tcp", "security": "reality",
                "realitySettings": {
                    "serverNames": ["www.example.com"],
                    "shortIds": ["ab12"],
                    "settings": {"publicKey": "PUBKEY",
                                 "spiderX": "not-a-path-value"}}}),
        }
        client = {"id": "11111111-2222-4333-8444-555555555555",
                  "email": "u", "flow": "xtls-rprx-vision", "enable": True}
        uri = g._build_client_uri(inbound, client, "203.0.113.7")
        self.assertIn("spx=%2F", uri)
        self.assertNotIn("not-a-path", uri)
        old_doh = g._doh_resolve_ipv4
        g._doh_resolve_ipv4 = lambda host: (["203.0.113.7"], "doh-test")
        try:
            self.assertEqual(g._server_host_for_client("panel.example.invalid"),
                             "203.0.113.7")
            self.assertEqual(g._server_host_for_client("198.51.100.2"),
                             "198.51.100.2")
        finally:
            g._doh_resolve_ipv4 = old_doh
        lines = g._subscription_body_diagnostic(
            _b64.b64encode((uri + "\n").encode()),
            panel_host="panel.example.invalid",
            sub_host="panel.example.invalid")
        joined = "\n".join(lines)
        self.assertIn("spx_slash=yes", joined)
        self.assertIn("sni_eq_host=no", joined)
        self.assertIn("host_eq_panel=no", joined)
        self.assertIn("host_eq_sub=no", joined)


class LatestVersionTest(unittest.TestCase):
    def setUp(self):
        g._version_cache.update(at=0.0, data=None)

    def _release(self):
        return {"tag_name": "v1.0.4", "assets": [
            {"name": "app-arm64-v8a-release.apk",
             "browser_download_url": "https://example.invalid/app.apk"},
            {"name": "app-release.apk",
             "browser_download_url": "https://example.invalid/universal.apk"},
            {"name": "GC-VPN-Windows-Setup-1.0.4.exe",
             "browser_download_url": "https://example.invalid/setup.exe"},
        ]}

    def test_parses_tag_and_assets_and_caches(self):
        calls = []
        def fetch():
            calls.append(1)
            return self._release()
        data = g.latest_version(fetch=fetch, now=1000.0)
        self.assertEqual(data["latest"], "1.0.4")
        # URLs go through the dl.gcworld.me mirror, not GitHub directly
        self.assertEqual(data["android_url"], "https://dl.gcworld.me/android")
        self.assertEqual(data["windows_url"], "https://dl.gcworld.me/windows")
        # No .deb asset in this release: Linux gets no URL, not a 404.
        self.assertIsNone(data["linux_url"])
        g.latest_version(fetch=fetch, now=1000.0 + 60)
        self.assertEqual(len(calls), 1)  # cached within 10 minutes
        g.latest_version(fetch=fetch, now=1000.0 + 601)
        self.assertEqual(len(calls), 2)  # refetched after cache expiry

    def test_gc_bridge_setup_name_accepted(self):
        rel = {"tag_name": "v1.0.5", "assets": [
            {"name": "app-arm64-v8a-release.apk",
             "browser_download_url": "https://example.invalid/app.apk"},
            {"name": "GC-Bridge-Windows-Setup-1.0.5.exe",
             "browser_download_url": "https://example.invalid/bridge.exe"},
        ]}
        data = g.latest_version(fetch=lambda: rel, now=4000.0)
        self.assertEqual(data["latest"], "1.0.5")
        self.assertEqual(data["windows_url"],
                         "https://dl.gcworld.me/windows")

    def test_linux_deb_asset_accepted(self):
        rel = {"tag_name": "v1.0.8", "assets": [
            {"name": "app-arm64-v8a-release.apk",
             "browser_download_url": "https://example.invalid/app.apk"},
            {"name": "GC-Bridge-Windows-Setup-1.0.8.exe",
             "browser_download_url": "https://example.invalid/bridge.exe"},
            {"name": "GC-Bridge-Linux-1.0.8-amd64.deb",
             "browser_download_url": "https://example.invalid/bridge.deb"},
        ]}
        data = g.latest_version(fetch=lambda: rel, now=5000.0)
        self.assertEqual(data["latest"], "1.0.8")
        self.assertEqual(data["linux_url"], "https://dl.gcworld.me/linux")

    def test_fetch_failure_silent_then_stale_cache(self):
        def boom():
            raise OSError("down")
        data = g.latest_version(fetch=boom, now=2000.0)
        self.assertIsNone(data["latest"])
        self.assertIsNone(data["linux_url"])
        g.latest_version(fetch=self._release, now=3000.0)
        stale = g.latest_version(fetch=boom, now=3000.0 + 7200)
        self.assertEqual(stale["latest"], "1.0.4")
