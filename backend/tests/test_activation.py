import os
import sys
import tempfile
import time
import unittest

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


if __name__ == "__main__":
    unittest.main()
