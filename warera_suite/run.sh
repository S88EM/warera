#!/usr/bin/env bash
set -e

echo "=========================================================="
echo " Starting WarEra Suite for Home Assistant"
echo "=========================================================="

# Optional built-in Cloudflare WARP SOCKS5 proxy (for WarEra API only)
USE_WARP="false"
EXT_PROXY=""
if [ -f "/data/options.json" ] && command -v jq >/dev/null 2>&1; then
    USE_WARP="$(jq -r '.use_warp_proxy // false' /data/options.json)"
    EXT_PROXY="$(jq -r '.warera_proxy // ""' /data/options.json)"
fi

if [ "$USE_WARP" = "true" ] && [ -z "$EXT_PROXY" ]; then
    if command -v wgcf >/dev/null 2>&1 && command -v wireproxy >/dev/null 2>&1; then
        echo "[WARP] Initializing built-in Cloudflare WARP SOCKS5 proxy..."
        mkdir -p /data/warp
        if [ ! -f "/data/warp/wgcf-profile.conf" ]; then
            echo "[WARP] Registering new Cloudflare WARP account..."
            (cd /data/warp && wgcf register --accept-tos && wgcf generate) || echo "[WARP] ⚠️ Registration failed, falling back to direct connection."
        fi

        if [ -f "/data/warp/wgcf-profile.conf" ]; then
            cp /data/warp/wgcf-profile.conf /data/warp/wireproxy.conf
            printf "\n[Socks5]\nBindAddress = 127.0.0.1:1080\n" >> /data/warp/wireproxy.conf
            wireproxy -c /data/warp/wireproxy.conf >/tmp/wireproxy.log 2>&1 &
            WARP_PID=$!

            # Wait up to 10s for SOCKS5 port 127.0.0.1:1080
            READY=0
            for i in $(seq 1 20); do
                if python3 -c "import socket; s=socket.create_connection(('127.0.0.1', 1080), 0.5); s.close()" 2>/dev/null; then
                    READY=1
                    break
                fi
                sleep 0.5
            done

            if [ "$READY" = "1" ]; then
                export WARERA_PROXY="socks5://127.0.0.1:1080"
                WARP_IP="$(curl --socks5-hostname 127.0.0.1:1080 -s --max-time 5 https://api.ipify.org || echo 'unknown')"
                echo "[WARP] ✅ SOCKS5 proxy ready on 127.0.0.1:1080 (PID $WARP_PID, Outbound IP: $WARP_IP)"
            else
                echo "[WARP] ⚠️ wireproxy failed to bind 127.0.0.1:1080. Check /tmp/wireproxy.log:"
                cat /tmp/wireproxy.log || true
            fi
        fi
    else
        echo "[WARP] ⚠️ wgcf or wireproxy binary not found; using direct connection."
    fi
fi

if [ -f "/app/ha_launcher.py" ]; then
    exec python3 /app/ha_launcher.py
else
    exec python3 /app/ha_addon/warera_suite/ha_launcher.py
fi
