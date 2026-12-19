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
import ipaddress
import json
import os
import secrets
import sqlite3
import sys
import time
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


# --- HTTP server -----------------------------------------------------------
_hits = {}  # ip -> [timestamps]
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

    def do_GET(self):
        if self.path == "/healthz":
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "not_found"})

    def do_POST(self):
        if self.path != "/v1/activate":
            return self._json(404, {"error": "not_found"})
        ip = self.client_address[0]
        # cloudflared connects from loopback. Only then may the real client IP
        # come from Cloudflare; never trust this header from a direct client.
        if ip in ("127.0.0.1", "::1") and os.environ.get("GC_TRUST_CF_CONNECTING_IP") == "1":
            forwarded = self.headers.get("CF-Connecting-IP", "").strip()
            try:
                ip = str(ipaddress.ip_address(forwarded))
            except ValueError:
                pass
        now = time.time()
        hits = [t for t in _hits.get(ip, []) if now - t < RATE_WINDOW]
        if len(hits) >= RATE_LIMIT:
            return self._json(429, {"error": "rate_limited"})
        hits.append(now)
        _hits[ip] = hits
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 16384)
            data = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._json(400, {"error": "bad_json"})
        status, payload = activate(str(data.get("code", "")), str(data.get("device_id", "")))
        self._json(status, payload)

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
