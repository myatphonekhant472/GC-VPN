# GC VPN activation backend

Python 3 stdlib only — no pip installs. Codes are stored as HMAC-SHA256
hashes (peppered); customer configs are stored in SQLite (file mode 0600),
so run it behind HTTPS on an encrypted volume in production.

## Setup

```sh
export GC_CODE_PEPPER="$(openssl rand -hex 32)"   # store in Vaultwarden
export GC_DB_PATH=/var/lib/gc-vpn/gc_vpn.db        # optional
```

## Admin (Myat only, on the server)

```sh
# 1. Create the customer's key in your panel, save it to a temp file.
# 2. Create their activation code:
python3 gc_activation.py create --customer "Customer Name" \
  --protocol vless --config-file /tmp/key.txt \
  --days 30 --devices 1 --plan Basic
# -> prints e.g. GC-7K4P-9X2M ; send that code to the customer, delete /tmp/key.txt

python3 gc_activation.py list
python3 gc_activation.py extend --customer "Customer Name" --days 30
python3 gc_activation.py revoke --customer "Customer Name"
```

Plans map to device limits: Basic 1, Standard 3, Family 5.

## Serve

```sh
python3 gc_activation.py serve --host 127.0.0.1 --port 8787
# Put Caddy / Cloudflare Tunnel in front: https://activate.gcworld.me
```

API: `POST /v1/activate {"code": "GC-XXXX-XXXX", "device_id": "..."}`
→ `200 {"config", "protocol", "plan", "expires_at"}` or
`403/404 {"error": "invalid_code|expired|revoked|device_limit"}`.
Rate limited to 20 attempts / 10 min / IP. `GET /healthz` for monitoring.

## Tests

```sh
python3 -m unittest discover -s tests -v
```
