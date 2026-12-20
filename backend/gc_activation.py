"""GC VPN activation backend (prototype, Python stdlib only).

Security model
--------------
- Activation codes are never stored in plaintext. Only an HMAC-SHA256 of the
  normalized code, keyed with the server pepper (env GC_CODE_PEPPER), is kept.
- The customer's VPN config/key is encrypted before it is stored in SQLite
  with keys derived from the pepper. Protect both the DB and pepper: the DB
  is created mode 0600 and the API must sit behind HTTPS only.
- Each code has an expiry, a device limit, and can be revoked. Devices are
  bound by a hash of the app-generated device id.
- /v1/activate is rate limited per source IP.

Run:  GC_CODE_PEPPER='<long random secret>' python3 gc_activation.py serve
Admin: GC_CODE_PEPPER=... python3 gc_activation.py create --help
"""
import argparse
import base64
import hashlib
import hmac
import html
import ipaddress
import json
import os
import secrets
import sqlite3
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB_PATH = os.environ.get("GC_DB_PATH", os.path.join(os.path.dirname(__file__), "gc_vpn.db"))
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L confusion


def pepper() -> bytes:
    p = os.environ.get("GC_CODE_PEPPER", "")
    if len(p) < 16:
        raise SystemExit("GC_CODE_PEPPER env var required (>=16 chars). Generate: openssl rand -hex 32")
    return p.encode()


def normalize(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def code_hash(code: str) -> str:
    return hmac.new(pepper(), normalize(code).encode(), hashlib.sha256).hexdigest()


def device_hash(device_id: str) -> str:
    return hmac.new(pepper(), ("dev:" + device_id).encode(), hashlib.sha256).hexdigest()


def _derived_key(label: bytes) -> bytes:
    return hmac.new(pepper(), b"gc-vpn-config-v1:" + label, hashlib.sha256).digest()


def encrypt_config(config: str, aad: str) -> str:
    """Encrypt-then-MAC with an HMAC-SHA256 counter-mode keystream."""
    nonce = secrets.token_bytes(16)
    plaintext = config.encode()
    enc_key = _derived_key(b"encryption")
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(plaintext):
        keystream.extend(hmac.new(
            enc_key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest())
        counter += 1
    ciphertext = bytes(p ^ k for p, k in zip(plaintext, keystream))
    aad_bytes = aad.encode()
    tag = hmac.new(
        _derived_key(b"authentication"),
        nonce + len(aad_bytes).to_bytes(8, "big") + aad_bytes + ciphertext,
        hashlib.sha256,
    ).digest()
    encode = lambda value: base64.urlsafe_b64encode(value).decode().rstrip("=")
    return f"enc:v1:{encode(nonce)}:{encode(ciphertext)}:{encode(tag)}"


def decrypt_config(stored: str, aad: str) -> str:
    if not stored.startswith("enc:v1:"):
        # Compatibility with the undeployed prototype only.
        return stored
    try:
        _, _, nonce_text, ciphertext_text, tag_text = stored.split(":", 4)
        decode = lambda value: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        nonce, ciphertext, tag = map(decode, (nonce_text, ciphertext_text, tag_text))
    except (ValueError, TypeError) as exc:
        raise ValueError("stored config is malformed") from exc
    aad_bytes = aad.encode()
    expected = hmac.new(
        _derived_key(b"authentication"),
        nonce + len(aad_bytes).to_bytes(8, "big") + aad_bytes + ciphertext,
        hashlib.sha256,
    ).digest()
    if len(nonce) != 16 or not hmac.compare_digest(tag, expected):
        raise ValueError("stored config authentication failed")
    enc_key = _derived_key(b"encryption")
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(ciphertext):
        keystream.extend(hmac.new(
            enc_key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest())
        counter += 1
    return bytes(c ^ k for c, k in zip(ciphertext, keystream)).decode()


def generate_code() -> str:
    body = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    return f"GC-{body[:4]}-{body[4:]}"


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS codes(
            code_hash TEXT PRIMARY KEY,
            customer TEXT NOT NULL,
            protocol TEXT NOT NULL,
            config TEXT NOT NULL,
            plan TEXT NOT NULL DEFAULT 'Basic',
            expires_at INTEGER NOT NULL,
            device_limit INTEGER NOT NULL DEFAULT 1,
            revoked INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL)"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS devices(
            code_hash TEXT NOT NULL,
            device_hash TEXT NOT NULL,
            first_seen INTEGER NOT NULL,
            last_seen INTEGER NOT NULL,
            PRIMARY KEY(code_hash, device_hash))"""
    )
    conn.commit()
    try:
        os.chmod(DB_PATH, 0o600)
    except OSError:
        pass
    return conn


def create_code(customer, protocol, config, days, device_limit, plan):
    code = generate_code()
    ch = code_hash(code)
    now = int(time.time())
    conn = connect()
    conn.execute(
        "INSERT INTO codes VALUES(?,?,?,?,?,?,?,?,?)",
        (ch, customer, protocol, encrypt_config(config, ch), plan,
         now + days * 86400, device_limit, 0, now),
    )
    conn.commit()
    conn.close()
    return code


def activate(code: str, device_id: str):
    """Return (status, payload_dict)."""
    if not code or not device_id:
        return 400, {"error": "code and device_id required"}
    conn = connect()
    row = conn.execute("SELECT * FROM codes WHERE code_hash=?", (code_hash(code),)).fetchone()
    if row is None:
        conn.close()
        return 404, {"error": "invalid_code"}
    now = int(time.time())
    if row["revoked"]:
        conn.close()
        return 403, {"error": "revoked"}
    if row["expires_at"] <= now:
        conn.close()
        return 403, {"error": "expired", "expires_at": row["expires_at"]}
    dh = device_hash(device_id)
    known = conn.execute(
        "SELECT 1 FROM devices WHERE code_hash=? AND device_hash=?",
        (row["code_hash"], dh)).fetchone()
    if known is None:
        count = conn.execute(
            "SELECT COUNT(*) c FROM devices WHERE code_hash=?",
            (row["code_hash"],)).fetchone()["c"]
        if count >= row["device_limit"]:
            conn.close()
            return 403, {"error": "device_limit", "device_limit": row["device_limit"]}
        conn.execute("INSERT INTO devices VALUES(?,?,?,?)", (row["code_hash"], dh, now, now))
    else:
        conn.execute("UPDATE devices SET last_seen=? WHERE code_hash=? AND device_hash=?",
                     (now, row["code_hash"], dh))
    conn.commit()
    conn.close()
    try:
        config = decrypt_config(row["config"], row["code_hash"])
    except (UnicodeDecodeError, ValueError):
        return 500, {"error": "config_unavailable"}
    return 200, {
        "config": config,
        "protocol": row["protocol"],
        "plan": row["plan"],
        "expires_at": row["expires_at"],
    }


# --- Admin web page --------------------------------------------------------
# Enabled only when GC_ADMIN_TOKEN (>=16 chars) is set. Login exchanges the
# token for a signed, expiring HttpOnly cookie; every admin POST also needs
# a CSRF token derived from that cookie. Keys and code hashes are never
# rendered in the list.
SESSION_COOKIE = "gc_admin"
SESSION_TTL = 12 * 3600
LOGIN_RATE_LIMIT = 10
LOGIN_RATE_WINDOW = 600


def admin_token() -> str:
    token = os.environ.get("GC_ADMIN_TOKEN", "")
    return token if len(token) >= 16 else ""


def _session_signature(payload: str) -> str:
    return hmac.new(_derived_key(b"admin-session"), payload.encode(),
                    hashlib.sha256).hexdigest()


def make_session(now=None) -> str:
    expires = int(now if now is not None else time.time()) + SESSION_TTL
    payload = f"{expires}.{secrets.token_hex(16)}"
    return f"{payload}.{_session_signature(payload)}"


def valid_session(value: str, now=None) -> bool:
    try:
        expires_text, nonce, signature = value.split(".", 2)
        expires = int(expires_text)
    except (ValueError, AttributeError):
        return False
    if expires <= (now if now is not None else time.time()):
        return False
    return hmac.compare_digest(signature, _session_signature(f"{expires}.{nonce}"))


def csrf_token(session: str) -> str:
    return hmac.new(_derived_key(b"admin-csrf"), session.encode(),
                    hashlib.sha256).hexdigest()


def list_customers():
    conn = connect()
    rows = conn.execute(
        "SELECT c.rowid AS id,c.customer,c.protocol,c.plan,c.expires_at,"
        "c.device_limit,c.revoked,"
        "(SELECT COUNT(*) FROM devices d WHERE d.code_hash=c.code_hash) used "
        "FROM codes c ORDER BY c.expires_at").fetchall()
    conn.close()
    return rows


def revoke_by_id(row_id: int) -> int:
    conn = connect()
    n = conn.execute("UPDATE codes SET revoked=1 WHERE rowid=?", (row_id,)).rowcount
    conn.commit(); conn.close()
    return n


def extend_by_id(row_id: int, days: int) -> int:
    conn = connect()
    n = conn.execute(
        "UPDATE codes SET expires_at=MAX(expires_at,?) + ? WHERE rowid=? AND revoked=0",
        (int(time.time()), days * 86400, row_id)).rowcount
    conn.commit(); conn.close()
    return n


def reset_devices_by_id(row_id: int) -> int:
    conn = connect()
    n = conn.execute(
        "DELETE FROM devices WHERE code_hash IN "
        "(SELECT code_hash FROM codes WHERE rowid=?)", (row_id,)).rowcount
    conn.commit(); conn.close()
    return n


_ADMIN_CSS = """
body{font-family:system-ui,sans-serif;margin:0;padding:16px;background:#f4f8ff;color:#10233f}
main{max-width:720px;margin:auto}h1{font-size:22px}h2{font-size:17px;margin-top:28px}
.card{background:#fff;border-radius:16px;padding:16px;margin:12px 0;box-shadow:0 2px 10px #0b7fff22}
label{display:block;margin:12px 0 4px;font-weight:600}
input,select,textarea{width:100%;box-sizing:border-box;padding:12px;border:1px solid #b9cbe4;
border-radius:10px;font-size:16px}button{background:#0b7fff;color:#fff;border:0;border-radius:10px;
padding:12px 18px;font-size:16px;font-weight:700;margin-top:14px;cursor:pointer}
button.small{padding:8px 12px;font-size:14px;margin:4px 4px 0 0}
button.danger{background:#d92d20}button.grey{background:#5b6b82}
.code{font-size:30px;font-weight:800;letter-spacing:2px;text-align:center;padding:18px;
background:#eaf4ff;border-radius:12px;word-break:break-all}
.err{background:#ffe4e0;color:#8a1c12;padding:12px;border-radius:10px}
.ok{background:#e2f6e8;color:#145c2e;padding:12px;border-radius:10px}
.meta{color:#4c5f7a;font-size:14px}.row{display:flex;gap:8px;flex-wrap:wrap;align-items:end}
.row>*{flex:1}.row button{flex:0 0 auto}
"""


def _admin_page(title, body):
    return ("<!doctype html><html lang=\"my\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{html.escape(title)}</title><style>{_ADMIN_CSS}</style></head>"
            f"<body><main>{body}</main></body></html>")


def _login_page(error=""):
    err = f"<p class=err>{html.escape(error)}</p>" if error else ""
    return _admin_page("GC VPN Admin", f"""
<h1>GC VPN Admin</h1>{err}
<form class=card method=post action=/admin/login>
<label>Admin token</label>
<input type=password name=token autocomplete=current-password required autofocus>
<button>ဝင်မယ် (Login)</button></form>""")


def _dashboard_page(session, notice=""):
    csrf = csrf_token(session)
    now = int(time.time())
    cards = []
    for r in list_customers():
        if r["revoked"]:
            status = "Revoked (ပိတ်ပြီး)"
        elif r["expires_at"] <= now:
            status = "Expired (သက်တမ်းကုန်)"
        else:
            status = "Active"
        expiry = time.strftime("%Y-%m-%d", time.gmtime(r["expires_at"]))
        days_left = max(0, (r["expires_at"] - now) // 86400)
        cards.append(f"""
<div class=card><strong>{html.escape(r['customer'])}</strong>
<div class=meta>{html.escape(r['plan'])} · {html.escape(r['protocol'])} ·
သက်တမ်း {expiry} ({days_left} ရက်ကျန်) · Device {r['used']}/{r['device_limit']} · {status}</div>
<form method=post action=/admin/extend class=row>
<input type=hidden name=csrf value={csrf}><input type=hidden name=id value={r['id']}>
<div><label>ရက်တိုးမယ်</label><input type=number name=days value=30 min=1 max=3650 required></div>
<button class=small>Extend</button></form>
<form method=post action=/admin/reset-devices style=display:inline>
<input type=hidden name=csrf value={csrf}><input type=hidden name=id value={r['id']}>
<button class="small grey">Reset devices</button></form>
<form method=post action=/admin/revoke style=display:inline
 onsubmit="return confirm('ဒီ customer ကို ပိတ်မှာ သေချာလား?')">
<input type=hidden name=csrf value={csrf}><input type=hidden name=id value={r['id']}>
<button class="small danger">Revoke</button></form></div>""")
    note = f"<p class=ok>{html.escape(notice)}</p>" if notice else ""
    return _admin_page("GC VPN Admin", f"""
<h1>GC VPN Admin</h1>{note}
<h2>Code အသစ် ထုတ်မယ်</h2>
<form class=card method=post action=/admin/create>
<input type=hidden name=csrf value={csrf}>
<label>Customer နာမည်</label><input name=customer maxlength=80 required>
<label>Protocol</label><select name=protocol>
<option value=vless>VLESS</option><option value=outline>Outline</option></select>
<label>Plan</label><input name=plan value=Basic maxlength=40 required>
<div class=row><div><label>ရက် (days)</label>
<input type=number name=days value=30 min=1 max=3650 required></div>
<div><label>Device အရေအတွက်</label>
<input type=number name=devices value=1 min=1 max=20 required></div></div>
<label>VPN key / subscription link</label>
<textarea name=key rows=3 required autocomplete=off autocapitalize=off spellcheck=false></textarea>
<button>Code ထုတ်မယ်</button></form>
<h2>Customers</h2>{''.join(cards) or '<p class=meta>Customer မရှိသေးပါ။</p>'}
<form method=post action=/admin/logout>
<input type=hidden name=csrf value={csrf}>
<button class="small grey">Logout</button></form>""")


def _code_page(code, customer):
    return _admin_page("Activation code", f"""
<h1>Code ရပါပြီ</h1>
<p>{html.escape(customer)} အတွက် activation code:</p>
<div class=code id=code>{html.escape(code)}</div>
<p class=err>ဒီ code ကို ဒီတစ်ခါပဲ ပြတာပါ။ အခုပဲ copy ကူးပြီး customer ကို ပို့ပါ။</p>
<button onclick="navigator.clipboard.writeText(document.getElementById('code').textContent)">Copy ကူးမယ်</button>
<p><a href=/admin>← Admin page သို့ ပြန်သွားမယ်</a></p>""")


# --- HTTP server -----------------------------------------------------------
_hits = {}        # ip -> [timestamps] for /v1/activate
_login_hits = {}  # ip -> [timestamps] for /admin/login
RATE_LIMIT = 20      # attempts
RATE_WINDOW = 600    # per 10 minutes


class Handler(BaseHTTPRequestHandler):
    def _json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _client_ip(self):
        ip = self.client_address[0]
        # cloudflared connects from loopback/LAN. Only then may the real
        # client IP come from Cloudflare; never trust it from a direct client.
        if ip in ("127.0.0.1", "::1") and os.environ.get("GC_TRUST_CF_CONNECTING_IP") == "1":
            forwarded = self.headers.get("CF-Connecting-IP", "").strip()
            try:
                ip = str(ipaddress.ip_address(forwarded))
            except ValueError:
                pass
        return ip

    @staticmethod
    def _rate_limited(store, ip, limit, window):
        now = time.time()
        hits = [t for t in store.get(ip, []) if now - t < window]
        if len(hits) >= limit:
            store[ip] = hits
            return True
        hits.append(now)
        store[ip] = hits
        return False

    def _html(self, status, page, extra_headers=()):
        body = page.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; "
                         "script-src 'unsafe-inline'; form-action 'self'; "
                         "base-uri 'none'; frame-ancestors 'none'")
        for name, value in extra_headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _redirect_admin(self, extra_headers=()):
        self.send_response(303)
        self.send_header("Location", "/admin")
        self.send_header("Cache-Control", "no-store")
        for name, value in extra_headers:
            self.send_header(name, value)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _session(self):
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == SESSION_COOKIE and valid_session(value):
                return value
        return ""

    def _cookie_header(self, value, max_age):
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "") == "https" else ""
        return ("Set-Cookie",
                f"{SESSION_COOKIE}={value}; Path=/admin; Max-Age={max_age}; "
                f"HttpOnly; SameSite=Strict{secure}")

    def _form(self):
        length = min(int(self.headers.get("Content-Length", 0)), 16384)
        parsed = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
        return {k: v[0] for k, v in parsed.items()}

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/healthz":
            self._json(200, {"ok": True})
        elif path == "/admin":
            if not admin_token():
                self._json(404, {"error": "not_found"})
            elif self._session():
                self._html(200, _dashboard_page(self._session()))
            else:
                self._html(200, _login_page())
        else:
            self._json(404, {"error": "not_found"})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/admin/"):
            return self._admin_post(path)
        if path != "/v1/activate":
            return self._json(404, {"error": "not_found"})
        if self._rate_limited(_hits, self._client_ip(), RATE_LIMIT, RATE_WINDOW):
            return self._json(429, {"error": "rate_limited"})
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 16384)
            data = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._json(400, {"error": "bad_json"})
        status, payload = activate(str(data.get("code", "")), str(data.get("device_id", "")))
        self._json(status, payload)

    def _admin_post(self, path):
        if not admin_token():
            return self._json(404, {"error": "not_found"})
        try:
            form = self._form()
        except (ValueError, UnicodeDecodeError):
            return self._html(400, _login_page("Bad request."))
        if path == "/admin/login":
            if self._rate_limited(_login_hits, self._client_ip(),
                                  LOGIN_RATE_LIMIT, LOGIN_RATE_WINDOW):
                return self._html(429, _login_page("အကြိမ်များသွားပါပြီ။ ခဏစောင့်ပြီး ပြန်ကြိုးစားပါ။"))
            if not hmac.compare_digest(form.get("token", ""), admin_token()):
                return self._html(401, _login_page("Token မှားနေပါတယ်။"))
            return self._redirect_admin([self._cookie_header(make_session(), SESSION_TTL)])
        session = self._session()
        if not session:
            return self._html(401, _login_page("Login အရင်ဝင်ပါ။"))
        if not hmac.compare_digest(form.get("csrf", ""), csrf_token(session)):
            return self._html(403, _dashboard_page(session, "CSRF check failed. ပြန် load လုပ်ပါ။"))
        if path == "/admin/logout":
            return self._redirect_admin([self._cookie_header("", 0)])
        if path == "/admin/create":
            return self._admin_create(session, form)
        if path in ("/admin/revoke", "/admin/extend", "/admin/reset-devices"):
            try:
                row_id = int(form.get("id", ""))
                days = int(form.get("days", "30"))
            except ValueError:
                return self._html(400, _dashboard_page(session, "ထည့်ထားတာ မှားနေပါတယ်။"))
            if path == "/admin/revoke":
                revoke_by_id(row_id)
                notice = "Revoke လုပ်ပြီးပါပြီ။"
            elif path == "/admin/reset-devices":
                reset_devices_by_id(row_id)
                notice = "Devices reset လုပ်ပြီးပါပြီ။"
            else:
                if not 1 <= days <= 3650:
                    return self._html(400, _dashboard_page(session, "ရက် 1-3650 ကြား ထည့်ပါ။"))
                extend_by_id(row_id, days)
                notice = f"{days} ရက် တိုးပြီးပါပြီ။"
            return self._html(200, _dashboard_page(session, notice))
        return self._json(404, {"error": "not_found"})

    def _admin_create(self, session, form):
        customer = form.get("customer", "").strip()
        protocol = form.get("protocol", "")
        plan = form.get("plan", "Basic").strip() or "Basic"
        key = form.get("key", "").strip()
        try:
            days = int(form.get("days", ""))
            devices = int(form.get("devices", ""))
        except ValueError:
            days = devices = 0
        prefixes = {"vless": ("vless://", "https://", "http://"),
                    "outline": ("ss://", "https://", "http://")}
        if (not customer or len(customer) > 80 or protocol not in prefixes
                or len(plan) > 40 or not 1 <= days <= 3650
                or not 1 <= devices <= 20 or not key or len(key) > 4096
                or not key.startswith(prefixes[protocol])):
            return self._html(400, _dashboard_page(
                session, "ထည့်ထားတာ စစ်ပါ — နာမည်/protocol/key ပုံစံ မှန်ရပါမယ်။"))
        code = create_code(customer, protocol, key, days, devices, plan)
        return self._html(200, _code_page(code, customer))

    def log_message(self, *args):  # never log codes/configs
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="GC VPN activation backend")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("create", help="create an activation code for a customer")
    p.add_argument("--customer", required=True)
    p.add_argument("--protocol", choices=["vless", "outline"], required=True)
    config_source = p.add_mutually_exclusive_group(required=True)
    config_source.add_argument("--config-file",
                   help="file containing the customer's vless:// or ss:// key (kept out of shell history)")
    config_source.add_argument("--config-stdin", action="store_true",
                   help="read the customer's key from stdin")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--devices", type=int, default=1)
    p.add_argument("--plan", default="Basic")

    sub.add_parser("list", help="list codes (customer/expiry/devices, no secrets)")

    p = sub.add_parser("revoke", help="revoke a code immediately")
    p.add_argument("--customer", required=True)

    p = sub.add_parser("extend", help="extend expiry by N days")
    p.add_argument("--customer", required=True)
    p.add_argument("--days", type=int, required=True)

    p = sub.add_parser("reset-devices", help="forget bound devices for a customer")
    p.add_argument("--customer", required=True)

    p = sub.add_parser("backup", help="write a consistent SQLite backup")
    p.add_argument("--output", required=True)

    p = sub.add_parser("serve", help="run the activation API (put behind HTTPS in production)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8787)

    args = ap.parse_args(argv)

    if args.cmd == "create":
        if args.config_stdin:
            config = sys.stdin.read().strip()
        else:
            with open(args.config_file) as f:
                config = f.read().strip()
        if not config:
            raise SystemExit("config file is empty")
        code = create_code(args.customer, args.protocol, config,
                           args.days, args.devices, args.plan)
        print(f"Activation code for {args.customer}: {code}")
        print("Give this code to the customer only. It is not stored in plaintext.")
    elif args.cmd == "list":
        conn = connect()
        for r in conn.execute(
                "SELECT c.customer,c.protocol,c.plan,c.expires_at,c.device_limit,c.revoked,"
                "(SELECT COUNT(*) FROM devices d WHERE d.code_hash=c.code_hash) used "
                "FROM codes c ORDER BY c.expires_at"):
            exp = time.strftime("%Y-%m-%d", time.gmtime(r["expires_at"]))
            print(f"{r['customer']:<20} {r['protocol']:<8} {r['plan']:<10} "
                  f"expires {exp} devices {r['used']}/{r['device_limit']}"
                  f"{' REVOKED' if r['revoked'] else ''}")
        conn.close()
    elif args.cmd == "revoke":
        conn = connect()
        n = conn.execute("UPDATE codes SET revoked=1 WHERE customer=?",
                         (args.customer,)).rowcount
        conn.commit(); conn.close()
        print(f"revoked {n} code(s) for {args.customer}")
    elif args.cmd == "extend":
        conn = connect()
        n = conn.execute(
            "UPDATE codes SET expires_at=MAX(expires_at,?) + ? WHERE customer=? AND revoked=0",
            (int(time.time()), args.days * 86400, args.customer)).rowcount
        conn.commit(); conn.close()
        print(f"extended {n} code(s) for {args.customer} by {args.days} days")
    elif args.cmd == "reset-devices":
        conn = connect()
        n = conn.execute(
            "DELETE FROM devices WHERE code_hash IN "
            "(SELECT code_hash FROM codes WHERE customer=?)",
            (args.customer,)).rowcount
        conn.commit(); conn.close()
        print(f"reset {n} device(s) for {args.customer}")
    elif args.cmd == "backup":
        conn = connect()
        destination = sqlite3.connect(args.output)
        try:
            conn.backup(destination)
        finally:
            destination.close()
            conn.close()
        os.chmod(args.output, 0o600)
        print(f"backup written: {args.output}")
    elif args.cmd == "serve":
        pepper()  # fail fast if missing
        connect().close()
        print(f"GC VPN activation API on http://{args.host}:{args.port} (HTTPS proxy required in production)")
        ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
