#!/bin/sh
set -eu

CONTAINER="gc-activation"

usage() {
    cat <<'EOF'
Usage:
  gc-admin create "Customer Name" vless|outline DAYS DEVICES PLAN
  gc-admin list
  gc-admin extend "Customer Name" DAYS
  gc-admin revoke "Customer Name"
  gc-admin reset-devices "Customer Name"
  gc-admin backup
EOF
}

command_name="${1:-}"
case "$command_name" in
    create)
        [ "$#" -eq 6 ] || { usage >&2; exit 2; }
        customer="$2"; protocol="$3"; days="$4"; devices="$5"; plan="$6"
        printf 'Paste the customer VPN key, then press Enter: ' >&2
        if [ -t 0 ] && command -v stty >/dev/null 2>&1; then
            stty -echo
            trap 'stty echo' EXIT INT TERM
        fi
        IFS= read -r key
        if [ -t 0 ] && command -v stty >/dev/null 2>&1; then
            stty echo
            trap - EXIT INT TERM
            printf '\n' >&2
        fi
        [ -n "$key" ] || { echo 'VPN key is empty.' >&2; exit 2; }
        printf '%s' "$key" | docker exec -i "$CONTAINER" \
            python3 /app/gc_activation.py create \
            --customer "$customer" --protocol "$protocol" \
            --days "$days" --devices "$devices" --plan "$plan" \
            --config-stdin
        unset key
        ;;
    list)
        [ "$#" -eq 1 ] || { usage >&2; exit 2; }
        docker exec "$CONTAINER" python3 /app/gc_activation.py list
        ;;
    extend)
        [ "$#" -eq 3 ] || { usage >&2; exit 2; }
        docker exec "$CONTAINER" python3 /app/gc_activation.py extend \
            --customer "$2" --days "$3"
        ;;
    revoke|reset-devices)
        [ "$#" -eq 2 ] || { usage >&2; exit 2; }
        docker exec "$CONTAINER" python3 /app/gc_activation.py "$command_name" \
            --customer "$2"
        ;;
    backup)
        [ "$#" -eq 1 ] || { usage >&2; exit 2; }
        stamp="$(date +%Y%m%d-%H%M%S)"
        docker exec "$CONTAINER" python3 /app/gc_activation.py backup \
            --output "/backups/gc-vpn-$stamp.db"
        echo "Host path: /overlay/gc-activation/backups/gc-vpn-$stamp.db"
        ;;
    *)
        usage >&2
        exit 2
        ;;
esac
