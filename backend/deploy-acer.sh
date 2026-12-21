#!/bin/sh
set -eu
umask 077

BASE_DIR="/overlay/gc-activation"
APP_DIR="$BASE_DIR/app"
DATA_DIR="$BASE_DIR/data"
BACKUP_DIR="$BASE_DIR/backups"
ENV_FILE="$BASE_DIR/gc-activation.env"
RAW_BASE="${GC_RAW_BASE:-https://raw.githubusercontent.com/myatphonekhant472/GC-VPN/main/backend}"

command -v docker >/dev/null 2>&1 || {
    echo 'Docker is not installed or not in PATH.' >&2
    exit 1
}

# Unique per run: $$ alone repeats on the Acer (small PIDs), so a previous
# run's ?cb=<pid> URL could be served stale from the raw CDN cache.
CACHE_BUST="$(date +%s)-$$"

download() {
    url="$1"
    destination="$2"
    temporary="$destination.tmp.$$"
    # wget first: curl on the Acer hits TLS EOF through PassWall fake-IP.
    # BusyBox wget has no --no-cache option; the header alone is supported.
    if command -v wget >/dev/null 2>&1 && wget -q \
            --header='Cache-Control: no-cache' \
            -O "$temporary" "$url?cb=$CACHE_BUST"; then
        :
    elif command -v curl >/dev/null 2>&1; then
        curl -fsSL --retry 3 -H 'Cache-Control: no-cache' \
            "$url?cb=$CACHE_BUST" -o "$temporary"
    else
        echo 'curl or wget is required.' >&2
        exit 1
    fi
    mv "$temporary" "$destination"
}

require_marker() {
    file="$1"
    marker="$2"
    if ! grep -q "$marker" "$file"; then
        echo "STALE DOWNLOAD: $file is missing marker '$marker'." >&2
        echo 'GitHub raw served an old cached copy; not building.' >&2
        echo 'Wait a minute and re-run the deploy command.' >&2
        exit 1
    fi
}

mkdir -p "$APP_DIR" "$DATA_DIR" "$BACKUP_DIR"
chmod 700 "$BASE_DIR" "$APP_DIR"
chown 10001:10001 "$DATA_DIR" "$BACKUP_DIR"
chmod 700 "$DATA_DIR" "$BACKUP_DIR"

download "$RAW_BASE/gc_activation.py" "$APP_DIR/gc_activation.py"
download "$RAW_BASE/Dockerfile" "$APP_DIR/Dockerfile"
download "$RAW_BASE/gc-admin.sh" "$BASE_DIR/gc-admin.sh"
# Fail loudly instead of silently rebuilding the old image from stale files.
require_marker "$APP_DIR/gc_activation.py" '_panel_subscription_fallback'
require_marker "$BASE_DIR/gc-admin.sh" 'sub-test'
echo "Downloaded backend files verified (cache-bust $CACHE_BUST)."
chmod 644 "$APP_DIR/gc_activation.py" "$APP_DIR/Dockerfile"
chmod 700 "$BASE_DIR/gc-admin.sh"

if [ ! -s "$ENV_FILE" ]; then
    # od is absent on the Acer; hexdump/xxd/openssl fallbacks.
    pepper="$(hexdump -v -e '1/1 "%02x"' -n 32 /dev/urandom 2>/dev/null || xxd -p -l 32 /dev/urandom 2>/dev/null | tr -d '\n' || openssl rand -hex 32 2>/dev/null)"
    [ "${#pepper}" -eq 64 ] || {
        echo 'Could not generate the activation pepper.' >&2
        exit 1
    }
    printf 'GC_CODE_PEPPER=%s\n' "$pepper" > "$ENV_FILE"
    unset pepper
    echo 'Generated a new activation pepper (not displayed).'
else
    echo 'Keeping the existing activation pepper.'
fi
# Admin web page token: append if absent, never print the value.
if ! grep -q '^GC_ADMIN_TOKEN=' "$ENV_FILE"; then
    admin_token="$(hexdump -v -e '1/1 "%02x"' -n 32 /dev/urandom 2>/dev/null || xxd -p -l 32 /dev/urandom 2>/dev/null | tr -d '\n' || openssl rand -hex 32 2>/dev/null)"
    [ "${#admin_token}" -eq 64 ] || {
        echo 'Could not generate the admin token.' >&2
        exit 1
    }
    printf 'GC_ADMIN_TOKEN=%s\n' "$admin_token" >> "$ENV_FILE"
    unset admin_token
    echo 'Generated a new admin token (not displayed).'
    echo 'View it yourself on the Acer: grep GC_ADMIN_TOKEN /overlay/gc-activation/gc-activation.env'
fi
chmod 600 "$ENV_FILE"

docker build -t gc-activation:local "$APP_DIR"

if docker container inspect gc-activation >/dev/null 2>&1; then
    docker rm -f gc-activation >/dev/null
fi

docker run -d \
    --name gc-activation \
    --restart unless-stopped \
    --memory 128m \
    --cpus 0.5 \
    --read-only \
    --tmpfs /tmp:rw,noexec,nosuid,size=16m \
    --cap-drop ALL \
    --security-opt no-new-privileges \
    --user 10001:10001 \
    --env-file "$ENV_FILE" \
    -e GC_DB_PATH=/data/gc_vpn.db \
    -e GC_TRUST_CF_CONNECTING_IP=1 \
    -p 192.168.1.101:8787:8787 \
    -v "$DATA_DIR:/data" \
    -v "$BACKUP_DIR:/backups" \
    gc-activation:local >/dev/null

# /usr/local/bin is not writable on ImmortalWrt; use /usr/bin
cp "$BASE_DIR/gc-admin.sh" /usr/bin/gc-admin
chmod 700 /usr/bin/gc-admin

healthy=0
attempt=1
while [ "$attempt" -le 30 ]; do
    if command -v curl >/dev/null 2>&1; then
        response="$(curl -fsS http://192.168.1.101:8787/healthz 2>/dev/null || true)"
    else
        response="$(wget -qO- http://192.168.1.101:8787/healthz 2>/dev/null || true)"
    fi
    case "$response" in
        *'"ok": true'*|*'"ok":true'*)
            healthy=1
            break
            ;;
    esac
    sleep 1
    attempt=$((attempt + 1))
done

if [ "$healthy" -ne 1 ]; then
    echo 'GC activation backend did not become healthy.' >&2
    docker logs --tail 50 gc-activation >&2 || true
    exit 1
fi

cat <<'EOF'
GC activation backend is healthy on 192.168.1.101:8787.

Next, add this public hostname to the existing Cloudflare Tunnel:
  activate.gcworld.me -> http://192.168.1.101:8787

Admin web page: https://activate.gcworld.me/admin
  (token: grep GC_ADMIN_TOKEN /overlay/gc-activation/gc-activation.env)
Admin command:
  gc-admin list

Back up both the database backup and /overlay/gc-activation/gc-activation.env
off the Acer. Losing the pepper makes existing codes/configs unusable.
EOF
