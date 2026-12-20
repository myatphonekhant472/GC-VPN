# GC VPN activation backend

Python 3 standard library only. Activation codes are stored as peppered
HMAC-SHA256 hashes. Customer VPN configs are encrypted before storage with
keys derived from the same pepper, and the SQLite database is mode `0600`.
The API must only be exposed through HTTPS.

## Acer deployment

Run this on the Acer as root:

```sh
wget -O /tmp/deploy-gc-activation.sh \
  https://raw.githubusercontent.com/myatphonekhant472/GC-VPN/main/backend/deploy-acer.sh
sh /tmp/deploy-gc-activation.sh
```

The script:

- installs files under `/overlay/gc-activation`;
- generates `/overlay/gc-activation/gc-activation.env` only if it is absent,
  without printing the pepper, and appends a `GC_ADMIN_TOKEN` to it if one
  is not already there (also never printed);
- builds and runs the `gc-activation` Docker container;
- binds it to `192.168.1.101:8787` (cloudflared on the Acer cannot
  reach `127.0.0.1:8787`; do not port-forward 8787 from the router);
- enables restart unless stopped and verifies `/healthz`;
- installs the `gc-admin` command.

Then add this public hostname to the existing Cloudflare Tunnel:

```text
activate.gcworld.me -> http://192.168.1.101:8787
```

## Admin web page

Open `https://activate.gcworld.me/admin` on the phone and log in with the
admin token. View the token yourself on the Acer (never send it in chat):

```sh
grep GC_ADMIN_TOKEN /overlay/gc-activation/gc-activation.env
```

The page can create codes (shown once), list customers, extend, reset
devices, revoke, and delete. Revoke only disables a code (the record stays
listed); Delete permanently removes the record and its device rows after a
confirmation dialog, without touching the 3x-ui client (several records may
share one panel client). It is disabled entirely when `GC_ADMIN_TOKEN` is
unset.

## 3x-ui sync (renew in one place)

When configured, creating/extending/revoking in the web admin also updates
the matching 3x-ui client (expiry in ms, enable/disable, optional traffic
reset on extend), so renewal happens only in the web admin. The create form
takes the 3x-ui client email (defaults to the customer name for VLESS).
Extend updates the panel first: if the panel call fails, the backend expiry
is left unchanged and the page shows the error. Revoke always revokes in
the backend first, then disables the panel client, and reports if that
second step fails. Outline codes are not synced.

Configure it on the Acer only — panel credentials are full-admin secrets,
never send them in chat or screenshots:

```sh
gc-admin panel-setup
```

It prompts for the panel URL including its secret base path (exactly as in
the browser, e.g. `https://panel.example.com:8443/secretpath`) and either
an API token (preferred: panel Settings -> Security -> API Token) or the
panel username/password. Values are written to
`/overlay/gc-activation/gc-activation.env` as `GC_PANEL_URL`,
`GC_PANEL_TOKEN` or `GC_PANEL_USERNAME`/`GC_PANEL_PASSWORD`, mode 0600, and
the container is restarted. The deploy script never generates or prints
them. Risk: whoever can read that env file controls the panel, so back it
up encrypted with the pepper and keep the Acer/LAN trusted. Both the newer
`clients/*` API and the legacy `inbounds/updateClient` API are supported.

Redeploy after code updates (pepper, data and panel settings preserved):

```sh
wget -O /tmp/deploy-gc-activation.sh "https://raw.githubusercontent.com/myatphonekhant472/GC-VPN/main/backend/deploy-acer.sh?cb=$(date +%s)" && sh /tmp/deploy-gc-activation.sh
```

## Admin (terminal)

Create a code. The VPN key prompt hides terminal echo and the key is passed
through stdin, so it does not enter shell history:

```sh
gc-admin create "Customer Name" vless 30 1 Basic
gc-admin create "Customer Name" outline 30 3 Standard
```

Other commands:

```sh
gc-admin list
gc-admin extend "Customer Name" 30
gc-admin revoke "Customer Name"
gc-admin reset-devices "Customer Name"
gc-admin backup
```

Plans map to device limits: Basic 1, Standard 3, Family 5.

Back up the database backup and `gc-activation.env` together off the Acer.
Losing the pepper makes existing activation codes and encrypted configs
unusable. Treat both files as secrets and do not send them in chat.

## API

```text
POST /v1/activate {"code": "GC-XXXX-XXXX", "device_id": "..."}
-> 200 {"config", "protocol", "plan", "expires_at"}
-> 403/404 {"error": "invalid_code|expired|revoked|device_limit"}
GET /healthz
```

Activation attempts are rate-limited to 20 per 10 minutes per client IP.
When `GC_TRUST_CF_CONNECTING_IP=1`, the client IP is taken from
`CF-Connecting-IP` only if the immediate peer is loopback, as it is for
Cloudflare Tunnel.

## Manual run

```sh
export GC_CODE_PEPPER="$(openssl rand -hex 32)"   # store in Vaultwarden
export GC_DB_PATH=/var/lib/gc-vpn/gc_vpn.db
python3 gc_activation.py serve --host 127.0.0.1 --port 8787
```

## Tests

```sh
python3 -m unittest discover -s tests -v
```
