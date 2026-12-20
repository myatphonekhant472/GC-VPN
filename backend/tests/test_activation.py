import http.client
import os
import re
import sys
import tempfile
import threading
import time
import unittest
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


if __name__ == "__main__":
    unittest.main()
