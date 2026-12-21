#!/usr/bin/env bash
set -euo pipefail

OPTIONS_FILE="/data/options.json"

if [ -f "$OPTIONS_FILE" ]; then
    export WARERA_MU_ID="$(jq -r '.mu_id // "69af3162a583a3b5f9941e71"' "$OPTIONS_FILE")"
    export POLL_INTERVAL_SEC="$(jq -r '.poll_interval_sec // 45' "$OPTIONS_FILE")"
    export WARERA_COOKIE="$(jq -r '.warera_cookie // ""' "$OPTIONS_FILE")"
    export WARERA_X_VID="$(jq -r '.warera_x_vid // ""' "$OPTIONS_FILE")"
    export WARERA_X_GR="$(jq -r '.warera_x_gr // ""' "$OPTIONS_FILE")"
    export WARERA_CONTRACT_API_URL="$(jq -r '.api_url // "https://api3.warera.io/trpc/mercenaryContract.getContracts"' "$OPTIONS_FILE")"
    export DONATION_COUNTRY_ID="$(jq -r '.donation_country_id // "6813b6d546e731854c7ac865"' "$OPTIONS_FILE")"
    export DONATION_POLL_INTERVAL_SEC="$(jq -r '.donation_poll_interval_sec // 300' "$OPTIONS_FILE")"
fi

export WARERA_ACTIVE_CONTRACT_FILE="${WARERA_ACTIVE_CONTRACT_FILE:-/share/warera_active_contract.json}"
export WARERA_COUNTRY_DONATIONS_FILE="${WARERA_COUNTRY_DONATIONS_FILE:-/share/warera_country_donations.json}"

echo "🚀 Starting WarEra Contract Watcher (MU: ${WARERA_MU_ID:-?}, interval: ${POLL_INTERVAL_SEC:-45}s)..."
exec python3 /app/watcher.py
