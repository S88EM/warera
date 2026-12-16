#!/usr/bin/env python3
"""Standalone WarEra Contract Watcher.

Polls mercenaryContract.getContracts directly with the user's own session cookies
and atomically writes the active contract state into /share/warera_active_contract.json
for WarEra Suite to consume without mixing session cookies into the main addon.
"""

import json
import logging
import os
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import httpx

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [ContractWatcher] %(levelname)s: %(message)s",
)
logger = logging.getLogger("ContractWatcher")


def _build_headers() -> Dict[str, str]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/json",
        "Origin": "https://app.warera.io",
        "Referer": "https://app.warera.io/",
    }
    cookie = os.getenv("WARERA_COOKIE", "").strip()
    x_vid = os.getenv("WARERA_X_VID", "").strip()
    x_gr = os.getenv("WARERA_X_GR", "").strip()
    if cookie:
        headers["Cookie"] = cookie
    if x_vid:
        headers["x-vid"] = x_vid
    if x_gr:
        headers["x-gr"] = x_gr
    return headers


def _is_contract_closed(item: Dict[str, Any]) -> bool:
    status = str(item.get("status") or "").strip().lower()
    if (
        item.get("isCompleted")
        or item.get("endedAt")
        or item.get("completedAt")
        or item.get("settledAt")
        or item.get("closedAt")
        or status in ("completed", "ended", "cancelled", "expired", "fulfilled", "settled", "closed", "done")
    ):
        return True
    min_dmg = item.get("minimumDamage")
    dmg = item.get("damages")
    if (
        isinstance(min_dmg, (int, float)) and not isinstance(min_dmg, bool) and min_dmg > 0
        and isinstance(dmg, (int, float)) and not isinstance(dmg, bool) and dmg >= min_dmg
    ):
        return True
    return False


def parse_active_contract(raw_json: Any) -> Optional[Dict[str, Any]]:
    """Extracts the first active unclosed contract from a tRPC mercenaryContract.getContracts response."""
    data = raw_json
    if isinstance(data, dict) and "result" in data:
        data = (data.get("result") or {}).get("data")
    if isinstance(data, dict) and "json" in data:
        data = data.get("json")
    items = data.get("items", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])

    for item in items:
        if not isinstance(item, dict):
            continue
        if _is_contract_closed(item):
            continue
        c_id = item.get("_id") or item.get("contractId") or item.get("id")
        b_id = item.get("battle") or item.get("battleId")
        if not c_id and not b_id:
            continue
        return {
            "contractId": str(c_id or b_id),
            "battleId": str(b_id or ""),
            "side": str(item.get("forCountrySide") or item.get("side") or "all").lower(),
            "battleName": item.get("battleName") or item.get("regionName") or "Битва за контрактом",
            "minimumDamage": item.get("minimumDamage"),
            "damages": item.get("damages"),
        }
    return None


def write_shared_state(output_path: Path, mu_id: str, active_contract: Optional[Dict[str, Any]]) -> None:
    """Atomically writes the current active contract state to the shared JSON file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "muId": mu_id,
        "active_contract": active_contract,
    }
    tmp_path = output_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, output_path)


def poll_once(client: httpx.Client, api_url: str, mu_id: str, output_path: Path) -> None:
    inp = json.dumps({"muId": mu_id, "status": "active", "limit": 10, "direction": "forward"}, separators=(",", ":"))
    url = f"{api_url}?input={urllib.parse.quote(inp)}"
    resp = client.get(url, headers=_build_headers())
    if resp.status_code == 401:
        logger.warning("401 Unauthorized — перевірте warera_cookie в налаштуваннях аддона.")
        return
    if resp.status_code != 200:
        logger.warning(f"HTTP {resp.status_code} from {api_url}: {resp.text[:200]}")
        return
    raw_json = resp.json()
    active = parse_active_contract(raw_json)
    write_shared_state(output_path, mu_id, active)
    if active:
        logger.info(f"Active contract detected: {active['contractId']} (battle={active['battleId']}, side={active['side']})")
    else:
        logger.debug("No active contracts.")


def main() -> None:
    mu_id = os.getenv("WARERA_MU_ID", "69af3162a583a3b5f9941e71").strip()
    poll_sec = max(15, int(os.getenv("POLL_INTERVAL_SEC", "45") or 45))
    api_url = os.getenv("WARERA_CONTRACT_API_URL", "https://api3.warera.io/trpc/mercenaryContract.getContracts").strip()
    output_path = Path(os.getenv("WARERA_ACTIVE_CONTRACT_FILE", "/share/warera_active_contract.json"))

    if not os.getenv("WARERA_COOKIE", "").strip():
        logger.warning("WARERA_COOKIE порожній — очікуємо заповнення в конфігурації аддона.")

    with httpx.Client(timeout=15.0) as client:
        while True:
            try:
                if os.getenv("WARERA_COOKIE", "").strip():
                    poll_once(client, api_url, mu_id, output_path)
            except Exception as e:
                logger.error(f"Poll error: {e}")
            time.sleep(poll_sec)


if __name__ == "__main__":
    main()
