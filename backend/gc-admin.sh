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
  gc-admin sub-test "Customer Name"  # upstream fetch check, no URL shown
  gc-admin panel-setup   # enter 3x-ui panel URL/token on the Acer only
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
    sub-test)
        [ "$#" -eq 2 ] || { usage >&2; exit 2; }
        docker exec "$CONTAINER" python3 /app/gc_activation.py sub-test \
            --customer "$2"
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
    panel-setup)
        [ "$#" -eq 1 ] || { usage >&2; exit 2; }
        ENV_FILE=/overlay/gc-activation/gc-activation.env
        echo "3x-ui panel အချက်အလက် Acer ပေါ်မှာပဲ ထည့်ပါ။ Chat/screenshot မပို့ပါနဲ့။"
        echo "Note: this terminal may show what you type (no stty). Clear it after."
        printf 'Panel URL (incl. secret path, e.g. https://host:8443/path): '
        IFS= read -r panel_url
        printf 'API token (blank to use username/password): '
        IFS= read -r panel_token
        panel_user=""; panel_pass=""
        if [ -z "$panel_token" ]; then
            printf 'Panel username: '; IFS= read -r panel_user
            printf 'Panel password: '; IFS= read -r panel_pass
        fi
        [ -n "$panel_url" ] || { echo 'Panel URL empty.' >&2; exit 2; }
        tmp="$(mktemp)"
        grep -v '^GC_PANEL_' "$ENV_FILE" > "$tmp" || true
        {
            printf 'GC_PANEL_URL=%s\n' "$panel_url"
            [ -n "$panel_token" ] && printf 'GC_PANEL_TOKEN=%s\n' "$panel_token"
            [ -n "$panel_user" ] && printf 'GC_PANEL_USERNAME=%s\n' "$panel_user"
            [ -n "$panel_pass" ] && printf 'GC_PANEL_PASSWORD=%s\n' "$panel_pass"
        } >> "$tmp"
        chmod 600 "$tmp"; mv "$tmp" "$ENV_FILE"; chmod 600 "$ENV_FILE"
        unset panel_url panel_token panel_user panel_pass
        docker restart "$CONTAINER" >/dev/null
        echo "Panel sync configured. Container restarted."
        echo "Check https://activate.gcworld.me/admin shows 3x-ui sync connected."
        ;;
    *)
        usage >&2
        exit 2
        ;;
esac
