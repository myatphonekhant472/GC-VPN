"""GC Bridge activation backend (prototype, Python stdlib only).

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
import socket
import sqlite3
import ssl
import sys
import time
import urllib.parse
import urllib.request
import urllib.error
import http.cookiejar
import http.client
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
    cols={r[1] for r in conn.execute("PRAGMA table_info(codes)")}
    if "panel_email" not in cols:
        conn.execute("ALTER TABLE codes ADD COLUMN panel_email TEXT NOT NULL DEFAULT ''")
    if "panel_sync" not in cols:
        conn.execute("ALTER TABLE codes ADD COLUMN panel_sync TEXT NOT NULL DEFAULT ''")
    dcols={r[1] for r in conn.execute("PRAGMA table_info(devices)")}
    if "sub_token_hash" not in dcols:
        conn.execute("ALTER TABLE devices ADD COLUMN sub_token_hash TEXT NOT NULL DEFAULT ''")
    conn.commit()
    try:
        os.chmod(DB_PATH, 0o600)
    except OSError:
        pass
    return conn


def create_code(customer, protocol, config, days, device_limit, plan, panel_email='', panel_sync=''):
    code = generate_code()
    ch = code_hash(code)
    now = int(time.time())
    conn = connect()
    conn.execute(
        "INSERT INTO codes(code_hash,customer,protocol,config,plan,expires_at,"
        "device_limit,revoked,created_at,panel_email,panel_sync) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (ch, customer, protocol, encrypt_config(config, ch), plan,
         now + days * 86400, device_limit, 0, now, panel_email, panel_sync),
    )
    conn.commit()
    conn.close()
    return code


def _is_subscription_url(config: str) -> bool:
    return config.strip().lower().startswith(("https://", "http://"))


def _is_direct_uri(config: str) -> bool:
    return config.strip().lower().startswith(
        ("vless://", "trojan://", "ss://"))


def _sub_token_hash(token: str) -> str:
    return hmac.new(pepper(), ("sub:" + token).encode(), hashlib.sha256).hexdigest()


def _public_base_url() -> str:
    base = os.environ.get("GC_PUBLIC_BASE_URL", "https://activate.gcworld.me").strip().rstrip("/")
    return base if base.startswith("https://") else "https://activate.gcworld.me"


def activate(code: str, device_id: str):
    """Return (status, payload_dict).

    When the stored config is a subscription URL, the app is NOT given that
    URL: some ISPs block the panel/subscription domain, so activation spun
    forever unless another VPN was on (seen 2026-12-21), while
    activate.gcworld.me itself opened fine. Instead the app gets a
    device-bound proxy URL on this backend (/v1/sub/<token>); importing and
    later subscription updates only ever talk to activate.gcworld.me, and
    this backend fetches the real subscription server-side. The token is
    random, only its HMAC hash is stored, and revoke/expiry/reset-devices
    all cut it off. A direct vless:// URI linked to a 3x-ui client
    (panel_email set) also goes through the proxy: the URI alone carries
    no GB/expiry, so /v1/sub serves it in subscription format with
    subscription-userinfo from the panel API and the app shows usage.
    Unlinked direct keys are returned as before.
    """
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
    try:
        config = decrypt_config(row["config"], row["code_hash"]).strip()
    except (UnicodeDecodeError, ValueError):
        conn.close()
        return 500, {"error": "config_unavailable"}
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
        conn.execute("INSERT INTO devices(code_hash,device_hash,first_seen,last_seen)"
                     " VALUES(?,?,?,?)", (row["code_hash"], dh, now, now))
    else:
        conn.execute("UPDATE devices SET last_seen=? WHERE code_hash=? AND device_hash=?",
                     (now, row["code_hash"], dh))
    payload = {
        "config": config,
        "protocol": row["protocol"],
        "plan": row["plan"],
        "expires_at": row["expires_at"],
    }
    if _is_subscription_url(config) or (
            _is_direct_uri(config) and (row["panel_email"] or "").strip()):
        token = secrets.token_urlsafe(32)
        conn.execute("UPDATE devices SET sub_token_hash=?"
                     " WHERE code_hash=? AND device_hash=?",
                     (_sub_token_hash(token), row["code_hash"], dh))
        path = f"/v1/sub/{token}"
        payload["subscription_path"] = path
        # Full URL too, so older app builds (which only read "config")
        # also import from activate.gcworld.me instead of the panel domain.
        payload["config"] = _public_base_url() + path
    conn.commit()
    conn.close()
    return 200, payload


# --- Subscription proxy ----------------------------------------------------
# Server-side fetch of the real subscription for /v1/sub/<token>. Only URLs
# an admin stored are ever fetched. Literal private/loopback hosts are
# refused; DNS names are allowed (the Acer resolves through PassWall
# fake-IP, so resolved-address checks would break legitimate fetches).
SUB_TIMEOUT = 15          # seconds per upstream fetch
SUB_MAX_BYTES = 2_000_000
SUB_HEADERS = (
    "subscription-userinfo", "profile-title", "profile-update-interval",
    "content-disposition", "support-url", "profile-web-page-url",
    "ipinfo-url", "connection-test-url", "extra-security", "fragment",
    "keep-top", "block-quic", "serverless",
)
# Same shape the app core sends, so panels return the same format/headers.
SUB_USER_AGENT = "HiddifyNext/6.1.0 (linux) like ClashMeta v2ray sing-box"


class SubscriptionError(Exception):
    pass


def _validate_subscription_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise SubscriptionError("bad subscription url")
    host = parsed.hostname.lower()
    if host in ("localhost",) or host.endswith((".local", ".internal", ".lan")):
        raise SubscriptionError("local subscription host refused")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and not ip.is_global:
        raise SubscriptionError("private subscription host refused")
    return url.strip()


class _SubRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_subscription_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_error_reason(e: Exception) -> str:
    """Sanitized upstream failure class for logs/diagnostics.

    Never includes the URL, host, path or token: only the failure kind
    (dns/tls/timeout/refused/http code) so docker logs are actionable
    without leaking the subscription link.
    """
    if isinstance(e, urllib.error.HTTPError):
        return f"http {e.code}"
    reason = getattr(e, "reason", e)
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "tls certificate verify failed"
    if isinstance(reason, ssl.SSLError):
        return f"tls error ({type(reason).__name__})"
    if isinstance(reason, socket.gaierror):
        return f"dns failed (errno {reason.errno})"
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(reason, ConnectionRefusedError):
        return "connection refused"
    if isinstance(reason, ConnectionResetError):
        return "connection reset"
    if isinstance(reason, OSError) and reason.errno:
        return f"network error (errno {reason.errno})"
    return type(reason).__name__


# PassWall fake-IP DNS answers with addresses in this range; traffic to
# them must be intercepted by PassWall, but Docker-bridge traffic from
# the container is not, so connects are refused/unreachable. When that
# happens, resolve the real A record over DNS-over-HTTPS instead. The
# DoH endpoints are IP literals so they need no DNS themselves (their
# certificates are valid for the literal addresses).
FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")
DOH_ENDPOINTS = (
    ("doh-cloudflare", "https://1.1.1.1/dns-query"),
    ("doh-google", "https://8.8.8.8/resolve"),
)
DOH_TIMEOUT = 8
_doh_cache = {}  # host -> (expires_at, [ipv4, ...], source_label)


def _is_fake_ip(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in FAKE_IP_NET
    except ValueError:
        return False


def _doh_fetch_json(url: str):
    req = urllib.request.Request(url, headers={
        "Accept": "application/dns-json",
        "User-Agent": SUB_USER_AGENT,
    })
    with urllib.request.urlopen(req, timeout=DOH_TIMEOUT) as resp:
        return json.loads(resp.read(65536).decode("utf-8", "replace"))


def _doh_resolve_ipv4(host: str):
    """Real A records via DoH; returns ([ipv4, ...], source_label).

    Only global, non-fake addresses are accepted, so a poisoned answer
    cannot point the fetch at LAN/loopback. Labels only are logged --
    never the host or the resolved addresses.
    """
    cached = _doh_cache.get(host)
    if cached and cached[0] > time.time():
        return list(cached[1]), cached[2]
    query = urllib.parse.urlencode({"name": host, "type": "A"})
    for label, base in DOH_ENDPOINTS:
        try:
            data = _doh_fetch_json(f"{base}?{query}")
        except Exception:
            continue
        ips = []
        for answer in data.get("Answer") or []:
            if answer.get("type") != 1:
                continue
            ip = str(answer.get("data", "")).strip()
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if addr.version == 4 and addr.is_global \
                    and addr not in FAKE_IP_NET and ip not in ips:
                ips.append(ip)
        if ips:
            _doh_cache[host] = (time.time() + 300, ips, label)
            return list(ips), label
    return [], None


def _connect_to_ipv4(ips, port: int, timeout: float):
    last = None
    for ip in ips:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect((ip, port))
            return sock
        except OSError as e:
            last = e
            sock.close()
    if last is not None:
        raise last
    raise OSError("no IPv4 address for upstream host")


def _system_ipv4(host: str, port: int):
    infos = socket.getaddrinfo(host, port, socket.AF_INET,
                               socket.SOCK_STREAM)
    ips = []
    for _family, _socktype, _proto, _canon, sockaddr in infos:
        if sockaddr[0] not in ips:
            ips.append(sockaddr[0])
    return ips


def _connect_ipv4(host: str, port: int, timeout: float):
    """TCP-connect via an IPv4 address only.

    The Acer/container has no IPv6 route, but DNS may return AAAA first
    and Python then fails with errno 101 (Network unreachable) instead
    of falling back. Resolve AF_INET explicitly and try each address.
    PassWall fake-IP answers (198.18.0.0/15) are not routable from the
    container, so fake answers -- or a refused/unreachable connect --
    fall back to a DoH-resolved real address. SNI/Host/TLS hostname
    stay the original DNS name (handled by the connection classes).
    """
    try:
        system_ips = _system_ipv4(host, port)
    except OSError:
        system_ips = []
    real_ips = [ip for ip in system_ips if not _is_fake_ip(ip)]
    last = None
    if real_ips:
        try:
            return _connect_to_ipv4(real_ips, port, timeout)
        except OSError as e:
            last = e
            if getattr(e, "errno", None) not in (101, 111):
                raise
    # Fake-IP DNS (or refused/unreachable): resolve the real address.
    doh_ips, source = _doh_resolve_ipv4(host)
    if doh_ips:
        print(f"upstream connect: dns via {source}",
              file=sys.stderr, flush=True)
        return _connect_to_ipv4(doh_ips, port, timeout)
    if system_ips and not real_ips:
        # DoH blocked too: try the fake addresses anyway (works if
        # PassWall interception ever covers the container bridge).
        return _connect_to_ipv4(system_ips, port, timeout)
    if last is not None:
        raise last
    raise OSError("no IPv4 address for upstream host")


class _IPv4HTTPConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = _connect_ipv4(self.host, self.port,
                                  self.timeout or SUB_TIMEOUT)


class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        raw = _connect_ipv4(self.host, self.port,
                            self.timeout or SUB_TIMEOUT)
        # SNI + certificate hostname stay the original DNS name.
        self.sock = self._context.wrap_socket(raw,
                                              server_hostname=self.host)


class _IPv4HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_IPv4HTTPConnection, req)


class _IPv4HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_IPv4HTTPSConnection, req,
                            context=self._context)


def _dns_source_label(host: str) -> str:
    """Which resolver yields a usable IPv4 (diagnostic; no IPs shown)."""
    try:
        system_ips = _system_ipv4(host, 443)
    except OSError:
        system_ips = []
    if any(not _is_fake_ip(ip) for ip in system_ips):
        return "system"
    _ips, source = _doh_resolve_ipv4(host)
    if source:
        return f"fake-ip, {source}" if system_ips else source
    return "fake-ip, doh failed" if system_ips else "unresolved"


def _family_reachable(host: str, port: int, family) -> bool:
    """TCP reachability per address family (diagnostic; no IPs shown).

    IPv4 goes through _connect_ipv4 so fake-IP DNS + DoH fallback are
    reflected instead of always reporting unreachable.
    """
    if family == socket.AF_INET:
        try:
            sock = _connect_ipv4(host, port, 5)
        except OSError:
            return False
        sock.close()
        return True
    try:
        infos = socket.getaddrinfo(host, port, family, socket.SOCK_STREAM)
    except OSError:
        return False
    for fam, socktype, proto, _canon, sockaddr in infos[:3]:
        sock = socket.socket(fam, socktype, proto)
        sock.settimeout(5)
        try:
            sock.connect(sockaddr)
            sock.close()
            return True
        except OSError:
            sock.close()
    return False


def _open_subscription(url: str, context=None):
    req = urllib.request.Request(url, headers={
        "User-Agent": SUB_USER_AGENT,
        "Accept": "*/*",
    })
    handlers = [_SubRedirectHandler(), _IPv4HTTPHandler(),
                _IPv4HTTPSHandler(context=context or
                                  ssl.create_default_context())]
    opener = urllib.request.build_opener(*handlers)
    with opener.open(req, timeout=SUB_TIMEOUT) as resp:
        body = resp.read(SUB_MAX_BYTES + 1)
        headers = {k.lower(): v for k, v in resp.headers.items()}
    return body, headers


def fetch_subscription(url: str):
    """Return (body_bytes, {lowercase_header: value}) from the panel.

    Retries once on transient network errors. 3x-ui subscription ports
    often serve a self-signed certificate (the app core accepts it, a
    strict Python fetch does not), so a certificate-verify failure is
    retried without verification and logged; every other TLS error is
    still fatal. The stored URL is admin-supplied, never user input.
    """
    url = _validate_subscription_url(url)
    last = None
    for attempt in (1, 2):
        try:
            body, headers = _open_subscription(url)
            break
        except SubscriptionError:
            raise
        except Exception as e:
            reason = _fetch_error_reason(e)
            if reason == "tls certificate verify failed":
                print("subscription proxy: upstream cert not verifiable, "
                      "retrying without TLS verification",
                      file=sys.stderr, flush=True)
                try:
                    body, headers = _open_subscription(
                        url, context=ssl._create_unverified_context())
                    break
                except SubscriptionError:
                    raise
                except Exception as e2:
                    raise SubscriptionError(
                        f"upstream fetch failed ({_fetch_error_reason(e2)})"
                    ) from e2
            last = e
            if attempt == 1 and reason in ("timeout", "connection reset"):
                continue
            raise SubscriptionError(
                f"upstream fetch failed ({reason})") from e
    if len(body) > SUB_MAX_BYTES:
        raise SubscriptionError("subscription too large")
    if not body.strip():
        raise SubscriptionError("subscription empty")
    return body, {k: headers[k] for k in SUB_HEADERS if k in headers}

def _panel_userinfo_headers(row):
    """subscription-userinfo headers from 3x-ui clientStats, or {}.

    For direct-URI codes: the stored URI connects, but GB/expiry only
    exist in the panel. Never raises -- a panel hiccup must not break
    connecting, it only hides usage until the next subscription update.
    """
    email = (row["panel_email"] or "").strip()
    if not email:
        return {}
    try:
        client_api = panel_client()
        if client_api is None:
            return {}
        stats, client_rec = None, {}
        for inbound in client_api.list_inbounds():
            settings = _json_obj(inbound.get("settings"))
            for client in settings.get("clients") or []:
                if client.get("email") == email:
                    client_rec = client
            for stat in inbound.get("clientStats") or []:
                if stat.get("email") == email:
                    stats = stat
        if stats is None and not client_rec:
            print("subscription userinfo: panel client not found",
                  file=sys.stderr, flush=True)
            return {}
        up = int((stats or {}).get("up") or 0)
        down = int((stats or {}).get("down") or 0)
        total = int((stats or {}).get("total")
                    or client_rec.get("totalGB") or 0)
        expiry_ms = int((stats or {}).get("expiryTime")
                        or client_rec.get("expiryTime") or 0)
        return {"subscription-userinfo":
                f"upload={up}; download={down}; total={total}; "
                f"expire={expiry_ms // 1000 if expiry_ms else int(row['expires_at'])}",
                "profile-title": "GC Bridge",
                "profile-update-interval": "12"}
    except Exception as e:  # noqa: BLE001 - sanitized log only
        print(f"subscription userinfo failed: {type(e).__name__}",
              file=sys.stderr, flush=True)
        return {}


def subscription(token: str):
    """Return (status, body_bytes, headers) for /v1/sub/<token>."""
    if not token or len(token) > 128:
        return 404, b'{"error": "not_found"}', {}
    conn = connect()
    row = conn.execute(
        "SELECT c.* FROM devices d JOIN codes c ON c.code_hash=d.code_hash"
        " WHERE d.sub_token_hash=?", (_sub_token_hash(token),)).fetchone()
    conn.close()
    if row is None:
        return 404, b'{"error": "not_found"}', {}
    if row["revoked"]:
        return 403, b'{"error": "revoked"}', {}
    if row["expires_at"] <= int(time.time()):
        return 403, b'{"error": "expired"}', {}
    try:
        config = decrypt_config(row["config"], row["code_hash"]).strip()
    except (UnicodeDecodeError, ValueError):
        return 500, b'{"error": "config_unavailable"}', {}
    if not _is_subscription_url(config):
        # Direct URI via proxy: base64 body like a 3x-ui subscription
        # (plain text imports zero proxies) + GB/expiry from the panel.
        body = base64.b64encode((config + "\n").encode())
        return 200, body, _panel_userinfo_headers(row)
    try:
        body, headers = fetch_subscription(config)
    except SubscriptionError as e:
        print(f"subscription proxy error: {e}", file=sys.stderr, flush=True)
        # Acer network cannot reach the subscription port (refused even
        # with DoH-resolved real IP, 2026-12-21), but the panel API is
        # reachable: rebuild the config from panel inbound/client data.
        try:
            body, headers = _panel_subscription_fallback(row, config)
        except Exception as fe:  # noqa: BLE001 - sanitized log only
            print(f"subscription panel fallback failed: "
                  f"{type(fe).__name__}", file=sys.stderr, flush=True)
            return 503, b'{"error": "upstream_unavailable"}', {}
        print("subscription proxy: served via panel API fallback",
              file=sys.stderr, flush=True)
    return 200, body, {k: v for k, v in headers.items() if k in SUB_HEADERS}



# --- 3x-ui panel sync ------------------------------------------------------
# Optional. Configured only via env on the Acer (never repo/chat/logs):
#   GC_PANEL_URL       full panel URL incl. secret base path, no trailing /
#   GC_PANEL_TOKEN     API token (preferred, Panel Settings > Security)
#   GC_PANEL_USERNAME / GC_PANEL_PASSWORD   session login fallback
# Supports newer clients/* API and legacy inbounds/updateClient API.
PANEL_TIMEOUT = 8  # seconds per panel HTTP call; keep total well under CF limits


class PanelError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def log_panel_error(action, error):
    """Stderr log for docker logs. Message only: never URL/token/key."""
    print(f"panel sync error [{action}]: {type(error).__name__}: {error}",
          file=sys.stderr, flush=True)


def panel_configured() -> bool:
    return bool(os.environ.get("GC_PANEL_URL", "").strip() and
                (os.environ.get("GC_PANEL_TOKEN", "").strip() or
                 (os.environ.get("GC_PANEL_USERNAME", "").strip() and
                  os.environ.get("GC_PANEL_PASSWORD", ""))))


class PanelClient:
    def __init__(self):
        self.base = os.environ.get("GC_PANEL_URL", "").strip().rstrip("/")
        self.token = os.environ.get("GC_PANEL_TOKEN", "").strip()
        self.username = os.environ.get("GC_PANEL_USERNAME", "").strip()
        self.password = os.environ.get("GC_PANEL_PASSWORD", "")
        self.jar = http.cookiejar.CookieJar()
        # Same robust route as the subscription fetch: IPv4-only connect
        # with fake-IP detection + DoH fallback (SNI/Host/TLS hostname
        # preserved). Default handlers used system DNS, which on the
        # Acer intermittently yields IPv6 (errno 101) or PassWall
        # fake-IP answers and failed admin Extend with URLError even
        # while the panel fallback read worked (2026-12-21).
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar),
            _IPv4HTTPHandler(),
            _IPv4HTTPSHandler(context=ssl.create_default_context()))
        self._logged_in = bool(self.token)

    def _request(self, method, path, payload=None, form=False, raw=False):
        url = self.base + path
        headers = {"Accept": "application/json"}
        data = None
        if payload is not None:
            if form:
                data = urllib.parse.urlencode(payload).encode()
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            else:
                data = json.dumps(payload).encode()
                headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        for attempt in (1, 2):
            try:
                with self.opener.open(req, timeout=PANEL_TIMEOUT) as resp:
                    body = resp.read().decode("utf-8", "replace")
                    status = resp.status
                break
            except urllib.error.HTTPError as e:
                try:
                    body = e.read().decode("utf-8", "replace") if e.fp else ""
                except Exception:
                    body = ""
                status = e.code
                break
            except (urllib.error.URLError, OSError,
                    http.client.HTTPException) as e:
                # Sanitized class only (dns/tls/timeout/errno): never
                # the panel URL, secret path or token.
                reason = _fetch_error_reason(e)
                # Fast failures only: a refused/reset connect never
                # reached the panel, so one retry is safe even for
                # POSTs. No timeout retry -- that would double the
                # wait past Cloudflare limits.
                if attempt == 1 and reason in ("connection refused",
                                              "connection reset"):
                    continue
                raise PanelError(
                    f"panel မဆက်သွယ်နိုင်ပါ ({reason})") from e
        if raw:
            return status, body
        try:
            parsed = json.loads(body) if body else {}
        except ValueError:
            raise PanelError(f"panel response မမှန်ပါ (HTTP {status})", status=status)
        if not isinstance(parsed, dict):
            raise PanelError(f"panel response မမှန်ပါ (HTTP {status})", status=status)
        if status >= 400 or parsed.get("success") is False:
            msg = str(parsed.get("msg") or f"HTTP {status}")[:200]
            raise PanelError(f"panel error: {msg}", status=status)
        return parsed

    def _login(self):
        if self._logged_in:
            return
        # Newer panels: CSRF token then JSON login. Older: form login.
        csrf = ""
        try:
            status, body = self._request("GET", "/csrf-token", raw=True)
            if status < 400:
                csrf = (json.loads(body).get("obj") or "") if body else ""
        except (PanelError, ValueError):
            csrf = ""
        if csrf:
            url = self.base + "/login"
            data = json.dumps({"username": self.username,
                               "password": self.password}).encode()
            req = urllib.request.Request(url, data=data, method="POST", headers={
                "Content-Type": "application/json", "X-CSRF-Token": csrf})
            try:
                with self.opener.open(req, timeout=PANEL_TIMEOUT) as resp:
                    parsed = json.loads(resp.read().decode("utf-8", "replace") or "{}")
            except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
                raise PanelError(
                    f"panel login မအောင်မြင်ပါ ({_fetch_error_reason(e)})") from e
            if not isinstance(parsed, dict) or parsed.get("success") is False:
                raise PanelError("panel login မအောင်မြင်ပါ (username/password စစ်ပါ)")
        else:
            parsed = self._request("POST", "/login",
                                   {"username": self.username,
                                    "password": self.password}, form=True)
            if parsed.get("success") is False:
                raise PanelError("panel login မအောင်မြင်ပါ (username/password စစ်ပါ)")
        self._logged_in = True

    def _api(self, method, path, payload=None):
        self._login()
        return self._request(method, path, payload)

    def get_client(self, email):
        """Return (client_dict, inbound_id_or_None, mode)."""
        q = urllib.parse.quote(email, safe="")
        try:
            obj = self._api("GET", f"/panel/api/clients/get/{q}").get("obj") or {}
            client = obj.get("client") if isinstance(obj, dict) else None
            if isinstance(client, dict) and client.get("email"):
                return dict(client), None, "clients"
            if isinstance(obj, dict) and obj.get("email"):
                return dict(obj), None, "clients"
        except PanelError as e:
            # Only old panels (no clients/* API) fall through to legacy.
            # Timeout/connect/auth errors must surface at once, not retry
            # into a second long call that pushes past Cloudflare limits.
            if e.status not in (404, 405) and "not found" not in str(e).lower():
                raise
        obj = self._api("GET", "/panel/api/inbounds/list").get("obj") or []
        for inbound in obj if isinstance(obj, list) else []:
            settings = inbound.get("settings") or {}
            if isinstance(settings, str):
                try:
                    settings = json.loads(settings)
                except ValueError:
                    continue
            for client in settings.get("clients") or []:
                if client.get("email") == email:
                    return dict(client), inbound.get("id"), "legacy"
        raise PanelError(f"3x-ui မှာ client '{email}' မတွေ့ပါ — email စစ်ပါ")

    # Fields the v3 clients/update endpoint replaces wholesale; sending the
    # raw get payload back can carry nested traffic/inboundIds objects the
    # panel silently mishandles, so whitelist editable client fields.
    _CLIENT_FIELDS = ("email", "uuid", "password", "auth", "flow", "security",
                      "totalGB", "expiryTime", "limitIp", "tgId", "subId",
                      "comment", "reset", "enable", "groupName", "adTag")

    def update_client(self, email, expiry_ms=None, enable=None):
        client, inbound_id, mode = self.get_client(email)
        if expiry_ms is not None:
            client["expiryTime"] = int(expiry_ms)
        if enable is not None:
            client["enable"] = bool(enable)
        client["email"] = email
        q = urllib.parse.quote(email, safe="")
        if mode == "clients":
            payload = {k: client[k] for k in self._CLIENT_FIELDS if k in client}
            self._api("POST", f"/panel/api/clients/update/{q}", payload)
        else:
            client_id = client.get("id") or client.get("uuid") or client.get("password") or email
            self._api("POST",
                      f"/panel/api/inbounds/updateClient/{urllib.parse.quote(str(client_id), safe='')}",
                      {"id": inbound_id,
                       "settings": json.dumps({"clients": [client]})})
        # Read-back: some panel builds return success without persisting
        # (e.g. client with no attached inbound). Never claim success blind.
        after, _, _ = self.get_client(email)
        if expiry_ms is not None and int(after.get("expiryTime") or 0) != int(expiry_ms):
            raise PanelError(
                "3x-ui က success ပြပေမယ့် expiry မပြောင်းပါ "
                f"(panel expiryTime={after.get('expiryTime')}) — "
                "client email နဲ့ inbound ချိတ်ထားလား စစ်ပါ")
        if enable is not None and bool(after.get("enable")) != bool(enable):
            raise PanelError("3x-ui က success ပြပေမယ့် enable မပြောင်းပါ — client email စစ်ပါ")

    def reset_traffic(self, email):
        client, inbound_id, mode = self.get_client(email)
        q = urllib.parse.quote(email, safe="")
        if mode == "clients":
            self._api("POST", f"/panel/api/clients/resetTraffic/{q}", {})
        else:
            self._api("POST",
                      f"/panel/api/inbounds/{inbound_id}/resetClientTraffic/{q}", {})


    def list_inbounds(self):
        obj = self._api("GET", "/panel/api/inbounds/list").get("obj") or []
        return obj if isinstance(obj, list) else []


def panel_client():
    return PanelClient() if panel_configured() else None


def _json_obj(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def _build_client_uri(inbound, client, server_host):
    """vless:// (or trojan://) URI from 3x-ui inbound+client, or None.

    Mirrors what the panel subscription endpoint emits for VLESS+TCP+
    Reality (and TLS/ws/grpc variants): uuid, flow, network, security,
    Reality public key/shortId/SNI/fingerprint/spiderX.
    """
    protocol = str(inbound.get("protocol") or "").lower()
    if protocol not in ("vless", "trojan"):
        return None
    if inbound.get("enable") is False or client.get("enable") is False:
        return None
    port = inbound.get("port")
    listen = str(inbound.get("listen") or "").strip()
    # A listen address is where the inbound binds, not where clients
    # connect: 127.0.0.1/private/fake-IP listen values would send the
    # phone to itself or nowhere ("No available server" = every proxy
    # test failed, 2026-12-21). Only a public IP listen is a client host.
    host = server_host
    if listen and listen not in ("0.0.0.0", "::", "*"):
        try:
            ip = ipaddress.ip_address(listen)
            if ip.is_global:
                host = listen
        except ValueError:
            pass  # a hostname listen is not a client host either
    if not host or not port:
        return None
    stream = _json_obj(inbound.get("streamSettings"))
    network = str(stream.get("network") or "tcp").lower()
    security = str(stream.get("security") or "none").lower()
    params = {"type": "tcp" if network == "raw" else network,
              "security": security}
    if protocol == "vless":
        credential = client.get("id") or client.get("uuid")
        # 3x-ui emits settings.encryption verbatim; newer panels use
        # mlkem768... VLESS encryption, where "none" fails handshake.
        inbound_settings = _json_obj(inbound.get("settings"))
        params["encryption"] = str(
            inbound_settings.get("encryption") or "none")
        if client.get("flow") and network in ("tcp", "raw"):
            params["flow"] = client["flow"]
    else:
        credential = client.get("password")
    if not credential:
        return None
    if security == "reality":
        reality = _json_obj(stream.get("realitySettings"))
        rsettings = _json_obj(reality.get("settings"))
        public_key = rsettings.get("publicKey") or reality.get("publicKey")
        if not public_key:
            return None  # cannot build a working Reality URI without pbk
        params["pbk"] = public_key
        # 3x-ui lists often start with an empty entry; an empty sid/sni
        # makes sing-box drop the outbound ("No available server").
        short_ids = [s for s in (reality.get("shortIds") or []) if s]
        if short_ids:
            params["sid"] = short_ids[0]
        server_names = [s for s in (reality.get("serverNames") or []) if s]
        sni = (server_names[0] if server_names
               else rsettings.get("serverName") or "")
        if sni:
            params["sni"] = sni
        # sing-box Reality needs a uTLS fingerprint; 3x-ui emits
        # fp=chrome/spx=%2F by default even when settings leave them blank.
        params["fp"] = rsettings.get("fingerprint") or "chrome"
        if rsettings.get("mldsa65Verify"):
            params["pqv"] = rsettings["mldsa65Verify"]
        # spiderX must be a path; a non-path value (wrong field copied
        # into settings) makes Reality handshake fail for every proxy.
        spx = str(rsettings.get("spiderX") or "/")
        params["spx"] = spx if spx.startswith("/") else "/"
    elif security == "tls":
        tls = _json_obj(stream.get("tlsSettings"))
        tsettings = _json_obj(tls.get("settings"))
        sni = tls.get("serverName") or tsettings.get("serverName")
        if sni:
            params["sni"] = sni
        if tsettings.get("fingerprint"):
            params["fp"] = tsettings["fingerprint"]
        alpn = tls.get("alpn") or []
        if alpn:
            params["alpn"] = ",".join(alpn)
        if tls.get("allowInsecure") or tsettings.get("allowInsecure"):
            params["allowInsecure"] = "1"
    if network == "ws":
        ws = _json_obj(stream.get("wsSettings"))
        if ws.get("path"):
            params["path"] = ws["path"]
        ws_host = (_json_obj(ws.get("headers")).get("Host")
                   or ws.get("host"))
        if ws_host:
            params["host"] = ws_host
    elif network == "grpc":
        grpc = _json_obj(stream.get("grpcSettings"))
        if grpc.get("serviceName"):
            params["serviceName"] = grpc["serviceName"]
        params["mode"] = "multi" if grpc.get("multiMode") else "gun"
    elif network in ("tcp", "raw"):
        tcp = _json_obj(stream.get("tcpSettings")
                        or stream.get("rawSettings"))
        header = _json_obj(tcp.get("header"))
        if header.get("type") == "http":
            params["headerType"] = "http"
            request = _json_obj(header.get("request"))
            paths = request.get("path") or []
            if paths:
                params["path"] = paths[0]
            headers = _json_obj(request.get("headers"))
            for k, v in headers.items():
                if k.lower() == "host" and v:
                    params["host"] = v[0] if isinstance(v, list) else v
    external = stream.get("externalProxy") or []
    if external and isinstance(external[0], dict) and external[0].get("dest"):
        ep = external[0]
        host = str(ep["dest"])
        if ep.get("port"):
            port = ep["port"]
        force = str(ep.get("forceTls") or "same").lower()
        if force != "same":
            params["security"] = force
            if force == "none":
                for k in ("alpn", "sni", "fp"):
                    params.pop(k, None)
    remark = str(inbound.get("remark") or "GC Bridge")
    query = urllib.parse.urlencode(params)
    return (f"{protocol}://{urllib.parse.quote(str(credential), safe='')}"
            f"@{host}:{port}?{query}"
            f"#{urllib.parse.quote(remark, safe='')}")


def _subscription_body_diagnostic(body, panel_host="", sub_host=""):
    """Sanitized shape of a subscription body for gc-admin sub-test.

    Param NAMES, lengths and host type only -- never values, uuid or
    hostname -- so the output is safe to screenshot.
    """
    lines = []
    try:
        text = base64.b64decode(body, validate=True).decode()
        lines.append("body: base64 decodable=yes")
    except Exception:  # noqa: BLE001 - diagnostic only
        text = body.decode("utf-8", "replace")
        lines.append("body: base64 decodable=no (plain text)")
    uris = [ln.strip() for ln in text.splitlines()
            if "://" in ln.strip()]
    lines.append(f"outbounds parseable: {len(uris)}")
    for uri in uris:
        parsed = urllib.parse.urlparse(uri)
        params = urllib.parse.parse_qsl(parsed.query)
        try:
            ip = ipaddress.ip_address(parsed.hostname or "")
            host_type = ("ip-global" if ip.is_global else
                         "ip-loopback" if ip.is_loopback else
                         "ip-private")
        except ValueError:
            host_type = "hostname"
        pdict = dict(params)
        lines.append(
            f"uri: scheme={parsed.scheme} host_type={host_type} "
            f"port={parsed.port} len={len(uri)} "
            f"params={','.join(k for k, _ in params)} "
            + " ".join(f"{k}_len={len(v)}" for k, v in params
                       if k in ("pbk", "sid", "sni", "flow", "spx")))
        enc = pdict.get("encryption", "")
        enc_class = ("none" if enc == "none" else
                     "mlkem" if enc.startswith("mlkem") else
                     f"other_len{len(enc)}" if enc else "missing")
        pbk = pdict.get("pbk", "")
        pbk_charset = ("b64url" if pbk and all(
            c.isalnum() or c in "-_" for c in pbk) else
            "hex" if pbk and all(c in "0123456789abcdefABCDEF"
                                 for c in pbk) else "other")
        lines.append(
            f"enums: type={pdict.get('type')} "
            f"security={pdict.get('security')} "
            f"encryption={enc_class} fp={pdict.get('fp')} "
            f"headerType={pdict.get('headerType')} "
            f"pbk_charset={pbk_charset} "
            f"spx_first={'slash' if pdict.get('spx','').startswith('/') else 'other'}")
        lines.append(
            f"check: spx_slash={'yes' if pdict.get('spx', '').startswith('/') else 'no'} "
            f"sni_eq_host={'yes' if pdict.get('sni') and pdict['sni'] == parsed.hostname else 'no'} "
            f"host_eq_panel={'yes' if panel_host and parsed.hostname == panel_host else 'no'} "
            f"host_eq_sub={'yes' if sub_host and parsed.hostname == sub_host else 'no'}")
    return lines


def _server_host_for_client(host):
    """Client-facing VLESS host: resolve hostname to IPv4 via DoH.

    The subscription/panel hostname is exactly what customer ISPs
    block (that is why activation needed another VPN), so putting it
    in the URI makes the phone fail DNS/connect = "No available
    server" even though the outbound parses. Reality SNI stays in
    the sni param, so an IP host is fine. Falls back to hostname.
    """
    if not host:
        return host
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    ips, _source = _doh_resolve_ipv4(host)
    return ips[0] if ips else host


def _panel_subscription_fallback(row, subscription_url):
    """Rebuild subscription body+headers from the 3x-ui panel API.

    Used when the Acer cannot reach the subscription port at all.
    Server host comes from the stored subscription URL host (same
    server) unless GC_PANEL_SERVER_HOST overrides it. Raises
    PanelError when unlinked/unconfigured/no usable inbound.
    """
    email = (row["panel_email"] or "").strip()
    client_api = panel_client()
    if not email or client_api is None:
        raise PanelError("panel fallback unavailable (unlinked)")
    server_host = _server_host_for_client(
        os.environ.get("GC_PANEL_SERVER_HOST", "").strip()
        or urllib.parse.urlparse(subscription_url).hostname or "")
    uris, stats, client_rec = [], None, {}
    for inbound in client_api.list_inbounds():
        settings = _json_obj(inbound.get("settings"))
        for client in settings.get("clients") or []:
            if client.get("email") != email:
                continue
            client_rec = client
            print("panel fallback check: "
                  f"inbound_enable={inbound.get('enable') is not False} "
                  f"client_enable={client.get('enable') is not False}")
            uri = _build_client_uri(inbound, client, server_host)
            if uri:
                uris.append(uri)
            for stat in inbound.get("clientStats") or []:
                if stat.get("email") == email:
                    stats = stat
    if not uris:
        raise PanelError("panel fallback: no usable inbound for client")
    up = int((stats or {}).get("up") or 0)
    down = int((stats or {}).get("down") or 0)
    total = int((stats or {}).get("total")
                or client_rec.get("totalGB") or 0)
    expiry_ms = int((stats or {}).get("expiryTime")
                    or client_rec.get("expiryTime") or 0)
    headers = {"subscription-userinfo":
               f"upload={up}; download={down}; total={total}; "
               f"expire={expiry_ms // 1000 if expiry_ms else int(row['expires_at'])}",
               "profile-title": "GC Bridge",
               "profile-update-interval": "12"}
    # 3x-ui subscription bodies are base64-encoded URI lists; Hiddify's
    # core base64-decodes the body, so plain text imported the metadata
    # but zero proxies ("No available server", 2026-12-21).
    body = base64.b64encode(("\n".join(uris) + "\n").encode())
    return body, headers


def _set_panel_email(row_id, email):
    conn = connect()
    conn.execute("UPDATE codes SET panel_email=? WHERE rowid=?", (email, row_id))
    conn.commit(); conn.close()


def _set_panel_sync(row_id, status):
    conn = connect()
    conn.execute("UPDATE codes SET panel_sync=? WHERE rowid=?", (status, row_id))
    conn.commit(); conn.close()


def _row(row_id):
    conn = connect()
    row = conn.execute("SELECT rowid AS id,* FROM codes WHERE rowid=?",
                       (row_id,)).fetchone()
    conn.close()
    return row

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
        "c.device_limit,c.revoked,c.panel_email,c.panel_sync,"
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


def delete_by_id(row_id: int):
    """Permanently delete a code record and its device rows.

    Returns the deleted row, or None if no such record. Never touches the
    3x-ui panel: several records may link to the same panel client, so
    deleting a backend record must not delete/disable that client.
    """
    conn = connect()
    row = conn.execute("SELECT rowid AS id,* FROM codes WHERE rowid=?",
                       (row_id,)).fetchone()
    if row is None:
        conn.close()
        return None
    conn.execute("DELETE FROM devices WHERE code_hash=?", (row["code_hash"],))
    conn.execute("DELETE FROM codes WHERE rowid=?", (row_id,))
    conn.commit(); conn.close()
    return row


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
button.delete{background:#fff;color:#8a1c12;border:1px solid #d92d20}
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
    return _admin_page("GC Bridge Admin", f"""
<h1>GC Bridge Admin</h1>{err}
<form class=card method=post action=/admin/login>
<label>Admin token</label>
<input type=password name=token autocomplete=current-password required autofocus>
<button>ဝင်မယ် (Login)</button></form>""")


def _dashboard_page(session, notice="", error=False):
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
        panel_line = ""
        if r["panel_email"]:
            panel_line = (f"<div class=meta>3x-ui: {html.escape(r['panel_email'])} · "
                          f"{html.escape(r['panel_sync'] or 'linked')}</div>")
        elif panel_configured():
            panel_line = "<div class=meta>3x-ui: မချိတ်ထားပါ</div>"
        days_left = max(0, (r["expires_at"] - now) // 86400)
        delete_confirm = html.escape(json.dumps(
            f"{r['customer']} ရဲ့ activation code record ကို အပြီးဖျက်မှာ "
            "သေချာလား? ပြန်ယူလို့မရပါ။ 3x-ui client ကိုတော့ မဖျက်ပါ။",
            ensure_ascii=False), quote=True)
        cards.append(f"""
<div class=card><strong>{html.escape(r['customer'])}</strong>
<div class=meta>{html.escape(r['plan'])} · {html.escape(r['protocol'])} ·
သက်တမ်း {expiry} ({days_left} ရက်ကျန်) · Device {r['used']}/{r['device_limit']} · {status}</div>{panel_line}
<form method=post action=/admin/extend class=row>
<input type=hidden name=csrf value={csrf}><input type=hidden name=id value={r['id']}>
<div><label>ရက်တိုးမယ်</label><input type=number name=days value=30 min=1 max=3650 required></div>
<label style="font-weight:400"><input type=checkbox name=reset_traffic value=1 checked style=width:auto> GB reset</label>
<button class=small>Extend</button></form>
<form method=post action=/admin/resync class=row>
<input type=hidden name=csrf value={csrf}><input type=hidden name=id value={r['id']}>
<div><label>3x-ui client email</label>
<input name=panel_email value="{html.escape(r['panel_email'] or r['customer'], quote=True)}"
 maxlength=120 autocomplete=off autocapitalize=off spellcheck=false></div>
<button class="small grey">Resync to panel</button></form>
<form method=post action=/admin/reset-devices style=display:inline>
<input type=hidden name=csrf value={csrf}><input type=hidden name=id value={r['id']}>
<button class="small grey">Reset devices</button></form>
<form method=post action=/admin/revoke style=display:inline
 onsubmit="return confirm('ဒီ customer ကို ပိတ်မှာ သေချာလား?')">
<input type=hidden name=csrf value={csrf}><input type=hidden name=id value={r['id']}>
<button class="small danger">Revoke</button></form>
<form method=post action=/admin/delete style=display:inline
 onsubmit="return confirm({delete_confirm})">
<input type=hidden name=csrf value={csrf}><input type=hidden name=id value={r['id']}>
<button class="small delete">Delete</button></form></div>""")
    note = (f"<p class={'err' if error else 'ok'}>{html.escape(notice)}</p>"
            if notice else "")
    if panel_configured():
        note += "<p class=ok>3x-ui sync: ချိတ်ထားပါတယ် — Extend/Revoke က panel ပါ လိုက်ပြောင်းပါမယ်။</p>"
    else:
        note += "<p class=err>3x-ui sync: မချိတ်ရသေးပါ — Acer မှာ gc-admin panel-setup run ပါ။</p>"
    return _admin_page("GC Bridge Admin", f"""
<h1>GC Bridge Admin</h1>{note}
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
<label>3x-ui client email (VLESS အတွက် GB/expiry ပြဖို့ လိုပါတယ်၊ မထည့်ရင် နာမည်သုံးမယ်)</label>
<input name=panel_email maxlength=120 autocomplete=off autocapitalize=off spellcheck=false>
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


# --- App update check -------------------------------------------------------
# The app asks this backend (activate.gcworld.me, reachable without another
# VPN) instead of the GitHub API directly: unauthenticated GitHub API is
# rate-limited per IP and Myanmar CGNAT shares IPs across many customers.
# The backend fetches the latest GitHub release server-side and caches it.
GITHUB_LATEST_RELEASE = (
    "https://api.github.com/repos/myatphonekhant472/GC-VPN/releases/latest")
_version_cache = {"at": 0.0, "data": None}
VERSION_CACHE_SECONDS = 600  # 10 min: new releases show up in-app sooner


def _fetch_latest_release():
    req = urllib.request.Request(GITHUB_LATEST_RELEASE, headers={
        "User-Agent": "gc-activation",
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def latest_version(fetch=_fetch_latest_release, now=None):
    """{latest, android_url, windows_url, linux_url} for the app update check.

    Cached for 10 minutes; on fetch failure the stale cache is served, or
    latest=None (app stays silent) when nothing is cached yet.
    """
    now = time.time() if now is None else now
    if _version_cache["data"] and now - _version_cache["at"] < VERSION_CACHE_SECONDS:
        return _version_cache["data"]
    try:
        rel = fetch()
        tag = str(rel.get("tag_name", "")).strip().lstrip("vV")
        if not tag:
            raise ValueError("no tag")
        # Download URLs go through the dl.gcworld.me mirror (Cloudflare
        # Worker streaming the GitHub asset): github.com is ISP-blocked
        # for many customers, so a direct GitHub link fails without a VPN.
        # Asset presence is still checked so a release missing a file
        # yields None instead of a mirror 404.
        android_url = windows_url = linux_url = None
        for asset in rel.get("assets", []):
            name = str(asset.get("name", ""))
            if name == "app-arm64-v8a-release.apk":
                android_url = "https://dl.gcworld.me/android"
            elif name.startswith(("GC-Bridge-Windows-Setup-",
                                      "GC-VPN-Windows-Setup-")) \
                        and name.endswith(".exe"):
                windows_url = "https://dl.gcworld.me/windows"
            elif name.startswith("GC-Bridge-Linux-") \
                    and name.endswith(".deb"):
                linux_url = "https://dl.gcworld.me/linux"
        data = {"latest": tag, "android_url": android_url,
                "windows_url": windows_url, "linux_url": linux_url}
    except Exception as e:  # noqa: BLE001 - update check must never break
        print(f"version fetch failed: {type(e).__name__}", file=sys.stderr,
              flush=True)
        if _version_cache["data"]:
            return _version_cache["data"]
        return {"latest": None, "android_url": None, "windows_url": None,
                "linux_url": None}
    _version_cache.update(at=now, data=data)
    return data


# --- HTTP server -----------------------------------------------------------
_hits = {}        # ip -> [timestamps] for /v1/activate
_sub_hits = {}    # ip -> [timestamps] for /v1/sub/<token>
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
        try:
            self._do_get()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001 - return a page, never drop
            print(f"handler error [GET]: {type(e).__name__}: {e}",
                  file=sys.stderr, flush=True)
            try:
                self._html(200, _login_page("အမှားတစ်ခုဖြစ်သွားပါတယ်။ ပြန် load လုပ်ကြည့်ပါ။"))
            except Exception:
                pass

    def _do_get(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/healthz":
            self._json(200, {"ok": True})
        elif path == "/v1/version":
            self._json(200, latest_version())
        elif path.startswith("/v1/sub/"):
            if self._rate_limited(_sub_hits, self._client_ip(), 60, RATE_WINDOW):
                return self._json(429, {"error": "rate_limited"})
            token = urllib.parse.unquote(path[len("/v1/sub/"):])
            status, body, headers = subscription(token)
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in headers.items():
                # Header values come from the panel; strip CR/LF defensively.
                self.send_header(name, value.replace("\r", " ").replace("\n", " "))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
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
        try:
            self._do_post()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001 - return a page, never drop
            print(f"handler error [POST]: {type(e).__name__}: {e}",
                  file=sys.stderr, flush=True)
            try:
                if urllib.parse.urlparse(self.path).path.startswith("/admin"):
                    session = self._session()
                    if session:
                        self._html(200, _dashboard_page(
                            session,
                            "အမှားတစ်ခုဖြစ်သွားပါတယ် — panel ဆက်သွယ်မှု စစ်ပြီး "
                            "ပြန်ကြိုးစားပါ။ (docker logs မှာ အသေးစိတ်ရှိပါတယ်)",
                            error=True))
                    else:
                        self._html(200, _login_page(
                            "အမှားတစ်ခုဖြစ်သွားပါတယ်။ ပြန်ကြိုးစားပါ။"))
                else:
                    self._json(500, {"error": "internal"})
            except Exception:
                pass

    def _do_post(self):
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
        if path in ("/admin/revoke", "/admin/extend", "/admin/reset-devices",
                    "/admin/resync", "/admin/delete"):
            try:
                row_id = int(form.get("id", ""))
                days = int(form.get("days", "30"))
            except ValueError:
                return self._html(400, _dashboard_page(session, "ထည့်ထားတာ မှားနေပါတယ်။"))
            if path == "/admin/delete":
                # Backend record only: never call the panel, since other
                # records may share the same 3x-ui client.
                row = delete_by_id(row_id)
                if row is None:
                    return self._html(200, _dashboard_page(session,
                        "Customer မတွေ့ပါ — ဖျက်ပြီးသား ဖြစ်နိုင်ပါတယ်။",
                        error=True))
                notice = (f"{row['customer']} ရဲ့ record ကို အပြီးဖျက်ပြီးပါပြီ။ "
                          "3x-ui client ကို မထိထားပါ။")
            elif path == "/admin/revoke":
                row = _row(row_id)
                revoke_by_id(row_id)
                notice = "Revoke လုပ်ပြီးပါပြီ။"
                client = panel_client()
                if client and row is not None and row["panel_email"]:
                    try:
                        client.update_client(row["panel_email"], enable=False)
                        _set_panel_sync(row_id, "disabled in 3x-ui")
                        notice += " 3x-ui client လည်း ပိတ်ပြီးပါပြီ။"
                    except PanelError as e:
                        log_panel_error("revoke", e)
                        _set_panel_sync(row_id, "revoke sync failed")
                        return self._html(200, _dashboard_page(session,
                            f"Backend revoke ပြီးပါပြီ၊ ဒါပေမယ့် 3x-ui ပိတ်တာ မအောင်မြင်ပါ: {e}", error=True))
            elif path == "/admin/resync":
                row = _row(row_id)
                if row is None:
                    return self._html(404, _dashboard_page(session, "Customer မတွေ့ပါ။"))
                email = form.get("panel_email", "").strip() or row["panel_email"] or row["customer"]
                client = panel_client()
                if not client:
                    return self._html(200, _dashboard_page(session,
                        "3x-ui sync မချိတ်ရသေးပါ — gc-admin panel-setup အရင် run ပါ။", error=True))
                try:
                    client.update_client(email, expiry_ms=row["expires_at"] * 1000,
                                         enable=not row["revoked"])
                except PanelError as e:
                    log_panel_error("resync", e)
                    _set_panel_sync(row_id, "resync failed")
                    return self._html(200, _dashboard_page(session,
                        f"Resync မအောင်မြင်ပါ (backend မပြောင်းထားပါ): {e}", error=True))
                _set_panel_email(row_id, email)
                _set_panel_sync(row_id, "synced")
                notice = "Backend expiry ကို 3x-ui ဆီ resync လုပ်ပြီးပါပြီ (ရက် ထပ်မတိုးထားပါ)။"
            elif path == "/admin/reset-devices":
                reset_devices_by_id(row_id)
                notice = "Devices reset လုပ်ပြီးပါပြီ။"
            else:
                if not 1 <= days <= 3650:
                    return self._html(400, _dashboard_page(session, "ရက် 1-3650 ကြား ထည့်ပါ။"))
                row = _row(row_id)
                if row is None:
                    return self._html(404, _dashboard_page(session, "Customer မတွေ့ပါ။"))
                new_expiry = max(row["expires_at"], int(time.time())) + days * 86400
                client = panel_client()
                if client and row["panel_email"]:
                    # Panel first: if it fails, backend stays unchanged.
                    try:
                        client.update_client(row["panel_email"],
                                             expiry_ms=new_expiry * 1000, enable=True)
                        if form.get("reset_traffic"):
                            client.reset_traffic(row["panel_email"])
                    except PanelError as e:
                        log_panel_error("extend", e)
                        _set_panel_sync(row_id, "extend sync failed")
                        return self._html(200, _dashboard_page(session,
                            f"3x-ui တိုးတာ မအောင်မြင်လို့ backend လည်း မတိုးထားပါ: {e}", error=True))
                    _set_panel_sync(row_id, "synced")
                extend_by_id(row_id, days)
                notice = f"{days} ရက် တိုးပြီးပါပြီ။"
                if client and row["panel_email"]:
                    notice += " 3x-ui ပါ တိုးပြီးပါပြီ။"
                elif client:
                    _set_panel_sync(row_id, "not linked — resync လိုပါတယ်")
                    notice += (" သတိ: ဒီ customer က 3x-ui နဲ့ မချိတ်ထားလို့ panel expiry "
                               "မတိုးပါ — အောက်က Resync to panel ကို နှိပ်ပါ။")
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
        panel_email = form.get("panel_email", "").strip()
        if protocol == "vless" and not panel_email:
            panel_email = customer
        if len(panel_email) > 120:
            return self._html(400, _dashboard_page(session, "3x-ui email ရှည်လွန်းပါတယ်။"))
        client = panel_client()
        sync = ""
        if client and panel_email and protocol == "vless":
            try:
                client.update_client(panel_email,
                                     expiry_ms=(int(time.time()) + days * 86400) * 1000,
                                     enable=True)
                sync = "synced"
            except PanelError as e:
                log_panel_error("create", e)
                return self._html(200, _dashboard_page(session,
                    f"Code မထုတ်ထားပါ — 3x-ui sync မအောင်မြင်ပါ: {e}", error=True))
        elif panel_email and protocol == "vless":
            sync = "panel not configured"
        code = create_code(customer, protocol, key, days, devices, plan,
                           panel_email if protocol == "vless" else "", sync)
        return self._html(200, _code_page(code, customer))

    def log_message(self, *args):  # never log codes/configs
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="GC Bridge activation backend")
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

    p = sub.add_parser("sub-test",
                       help="test upstream subscription fetch for a customer "
                            "(prints scheme/port/result only, never the URL)")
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
    elif args.cmd == "sub-test":
        conn = connect()
        row = conn.execute(
            "SELECT * FROM codes WHERE customer=? AND revoked=0"
            " ORDER BY expires_at DESC LIMIT 1", (args.customer,)).fetchone()
        conn.close()
        if row is None:
            raise SystemExit(f"no active code for {args.customer}")
        config = decrypt_config(row["config"], row["code_hash"]).strip()
        if not _is_subscription_url(config):
            headers = _panel_userinfo_headers(row)
            print("stored config is a direct key; served via proxy "
                  f"userinfo={'subscription-userinfo' in headers}"
                  + ("" if headers else
                     " (panel_email မှန်မမှန် စစ်ပါ)"))
        else:
            parsed = urllib.parse.urlparse(config)
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            print(f"upstream: scheme={parsed.scheme} port={port}")
            print(f"dns: {_dns_source_label(parsed.hostname)}")
            for label, family in (("ipv4", socket.AF_INET),
                                  ("ipv6", socket.AF_INET6)):
                ok = _family_reachable(parsed.hostname, port, family)
                print(f"{label}: {'reachable' if ok else 'unreachable'}")
            try:
                body, headers = fetch_subscription(config)
            except SubscriptionError as e:
                print(f"fetch FAILED: {e}")
                try:
                    body, headers = _panel_subscription_fallback(row, config)
                except Exception as fe:  # noqa: BLE001
                    print(f"panel fallback FAILED: {type(fe).__name__}: {fe}")
                    raise SystemExit(1)
                print(f"panel fallback OK: {len(body)} bytes, "
                      f"userinfo={'subscription-userinfo' in headers}")
                for line in _subscription_body_diagnostic(
                        body,
                        urllib.parse.urlparse(os.environ.get('GC_PANEL_URL','')).hostname or '',
                        parsed.hostname or ''):
                    print(line)
                return
            print(f"fetch OK: {len(body)} bytes, "
                  f"userinfo={'subscription-userinfo' in headers}")
            for line in _subscription_body_diagnostic(
                        body,
                        urllib.parse.urlparse(os.environ.get('GC_PANEL_URL','')).hostname or '',
                        parsed.hostname or ''):
                print(line)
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
        print(f"GC Bridge activation API on http://{args.host}:{args.port} (HTTPS proxy required in production)")
        ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
