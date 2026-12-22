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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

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


def write_shared_donations(output_path: Path, country_id: str, items: List[Dict[str, Any]]) -> None:
    """Atomically writes recent country donation transactions to the shared JSON file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "countryId": country_id,
        "items": items,
    }
    tmp_path = output_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, output_path)


def poll_donations_once(
    client: httpx.Client,
    tx_api_url: str,
    country_id: str,
    output_path: Path,
    max_pages: int = 5,
    lookback_hours: int = 48,
) -> int:
    """Fetches recent country transactions using the watcher's session cookies and writes to /share."""
    if not country_id:
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
    collected: List[Dict[str, Any]] = []
    cursor: Optional[str] = None
    tx_filter_variants = [{"transactionType": "donation"}, {}]

    any_got_200 = False
    for extra_filter in tx_filter_variants:
        collected = []
        cursor = None
        got_200 = False
        for _ in range(max_pages):
            payload: Dict[str, Any] = {"limit": 100, "countryId": country_id, **extra_filter}
            if cursor:
                payload["cursor"] = cursor
            url = f"{tx_api_url}?input={urllib.parse.quote(json.dumps(payload, separators=(',', ':')))}"
            resp = client.get(url, headers=_build_headers())
            if resp.status_code == 401:
                logger.warning("401 Unauthorized on transaction.getPaginatedTransactions — перевірте warera_cookie.")
                return 0
            if resp.status_code != 200:
                logger.warning(f"HTTP {resp.status_code} from {tx_api_url}: {resp.text[:200]}")
                break
            got_200 = True
            any_got_200 = True
            raw_json = resp.json()
            data = raw_json.get("result", {}).get("data", {}) if isinstance(raw_json, dict) else {}
            if isinstance(data, dict) and "json" in data:
                data = data.get("json") or {}
            items = data.get("items", []) if isinstance(data, dict) else []
            if not items:
                break

            stop_old = False
            for it in items:
                if not isinstance(it, dict):
                    continue
                ts_raw = it.get("createdAt") or it.get("timestamp")
                if isinstance(ts_raw, str) and ts_raw.strip():
                    try:
                        ts_dt = datetime.fromisoformat(ts_raw.strip().replace("Z", "+00:00"))
                        if ts_dt.tzinfo is None:
                            ts_dt = ts_dt.replace(tzinfo=timezone.utc)
                        if ts_dt < cutoff:
                            stop_old = True
                            continue
                    except ValueError:
                        pass
                collected.append(it)

            cursor = data.get("nextCursor") if isinstance(data, dict) else None
            if stop_old or not cursor:
                break

        if got_200 and collected:
            break

    if not any_got_200:
        logger.warning(f"Skipping write to {output_path}: no successful HTTP 200 response from {tx_api_url}.")
        return 0

    write_shared_donations(output_path, country_id, collected)
    if collected and isinstance(collected[0], dict):
        s = collected[0]
        sample = {
            k: s.get(k)
            for k in (
                "_id", "id", "type", "transactionType", "country", "countryId",
                "buyer", "buyerId", "seller", "sellerId", "user", "userId",
                "from", "to", "money", "amount", "currency", "itemCode", "createdAt",
            )
            if k in s
        }
        logger.info(f"Sample donation tx keys={sorted(s.keys())} sample={sample}")
    logger.info(f"Synced {len(collected)} recent country transactions to {output_path}")
    return len(collected)


def main() -> None:
    mu_id = os.getenv("WARERA_MU_ID", "69af3162a583a3b5f9941e71").strip()
    poll_sec = max(15, int(os.getenv("POLL_INTERVAL_SEC", "45") or 45))
    api_url = os.getenv("WARERA_CONTRACT_API_URL", "https://api3.warera.io/trpc/mercenaryContract.getContracts").strip()
    output_path = Path(os.getenv("WARERA_ACTIVE_CONTRACT_FILE", "/share/warera_active_contract.json"))

    donation_country_id = os.getenv("DONATION_COUNTRY_ID", "6813b6d546e731854c7ac865").strip()
    donation_poll_sec = max(60, int(os.getenv("DONATION_POLL_INTERVAL_SEC", "300") or 300))
    donations_output_path = Path(os.getenv("WARERA_COUNTRY_DONATIONS_FILE", "/share/warera_country_donations.json"))
    tx_api_base = api_url.rsplit("/", 1)[0] if "/" in api_url else "https://api3.warera.io/trpc"
    tx_api_url = os.getenv("WARERA_TX_API_URL", f"{tx_api_base}/transaction.getPaginatedTransactions").strip()
    last_donation_poll = 0.0

    if not os.getenv("WARERA_COOKIE", "").strip():
        logger.warning("WARERA_COOKIE порожній — очікуємо заповнення в конфігурації аддона.")

    with httpx.Client(timeout=15.0) as client:
        while True:
            try:
                if os.getenv("WARERA_COOKIE", "").strip():
                    poll_once(client, api_url, mu_id, output_path)
                    now_mono = time.monotonic()
                    if donation_country_id and (now_mono - last_donation_poll) >= donation_poll_sec:
                        last_donation_poll = now_mono
                        poll_donations_once(client, tx_api_url, donation_country_id, donations_output_path)
            except Exception as e:
                logger.error(f"Poll error: {e}")
            time.sleep(poll_sec)


if __name__ == "__main__":
    main()
