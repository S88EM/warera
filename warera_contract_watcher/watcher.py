#!/usr/bin/env python3
"""Standalone WarEra Contract Watcher.

Polls mercenaryContract.getContracts directly with the user's own session cookies
and atomically writes the active contract state into /share/warera_active_contract.json
for WarEra Suite to consume without mixing session cookies into the main addon.
"""

import argparse
import json
import logging
import os
import sys
import time
import urllib.parse
from datetime import date, datetime, time as dt_time, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [ContractWatcher] %(levelname)s: %(message)s",
)
logger = logging.getLogger("ContractWatcher")

MAX_DONATION_PAGES = 20
DEFAULT_BACKFILL_MAX_PAGES = 100
DEFAULT_DONATION_LOOKBACK_HOURS = 192  # 8 days: covers full Kyiv week + buffer
PAGINATION_DELAY_SEC = 0.35


class _EuropeKyivFallback(tzinfo):
    """Deterministic Europe/Kyiv (EET/EEST) tzinfo fallback when system tzdata is absent."""

    @staticmethod
    def _last_sunday(year: int, month: int) -> date:
        if month == 12:
            d = date(year, 12, 31)
        else:
            d = date(year, month + 1, 1) - timedelta(days=1)
        return d - timedelta(days=(d.weekday() + 1) % 7)

    def _is_dst(self, dt: datetime) -> bool:
        utc_naive = dt.replace(tzinfo=None) - timedelta(hours=2)
        dst_start = datetime.combine(self._last_sunday(utc_naive.year, 3), dt_time(1, 0))
        dst_end = datetime.combine(self._last_sunday(utc_naive.year, 10), dt_time(1, 0))
        return dst_start <= utc_naive < dst_end

    def utcoffset(self, dt: Optional[datetime]) -> timedelta:
        return timedelta(hours=3) if (dt is not None and self._is_dst(dt)) else timedelta(hours=2)

    def dst(self, dt: Optional[datetime]) -> timedelta:
        return timedelta(hours=1) if (dt is not None and self._is_dst(dt)) else timedelta(0)

    def tzname(self, dt: Optional[datetime]) -> str:
        return "EEST" if (dt is not None and self._is_dst(dt)) else "EET"


def _get_kyiv_tz() -> tzinfo:
    try:
        return ZoneInfo("Europe/Kyiv")
    except ZoneInfoNotFoundError:
        return _EuropeKyivFallback()


def get_kyiv_today_start_utc(now_utc: Optional[datetime] = None) -> Tuple[str, datetime]:
    """Returns `(kyiv_date_iso, today_00_00_kyiv_as_utc)`."""
    ref_utc = now_utc or datetime.now(timezone.utc)
    if ref_utc.tzinfo is None:
        ref_utc = ref_utc.replace(tzinfo=timezone.utc)
    kyiv_tz = _get_kyiv_tz()
    local_now = ref_utc.astimezone(kyiv_tz)
    local_start = datetime.combine(local_now.date(), dt_time.min, tzinfo=kyiv_tz)
    return local_now.date().isoformat(), local_start.astimezone(timezone.utc)


def _extract_tx_id(item: Dict[str, Any]) -> str:
    return str(item.get("_id") or item.get("transactionId") or item.get("id") or "").strip()


def _extract_tx_ts(item: Dict[str, Any]) -> Optional[datetime]:
    ts_raw = item.get("createdAt") or item.get("donatedAt") or item.get("timestamp") or item.get("date")
    if isinstance(ts_raw, str) and ts_raw.strip():
        try:
            ts_dt = datetime.fromisoformat(ts_raw.strip().replace("Z", "+00:00"))
            if ts_dt.tzinfo is None:
                ts_dt = ts_dt.replace(tzinfo=timezone.utc)
            return ts_dt.astimezone(timezone.utc)
        except ValueError:
            return None
    return None


def _load_shared_donations(output_path: Path, country_id: str) -> Tuple[List[Dict[str, Any]], Optional[str], bool]:
    if not output_path.exists():
        return [], None, False
    try:
        data = json.loads(output_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return [], None, False
        if data.get("countryId") and str(data.get("countryId")) != str(country_id):
            return [], None, False
        raw_items = data.get("items")
        items = [it for it in raw_items if isinstance(it, dict)] if isinstance(raw_items, list) else []
        return items, data.get("backfill_date"), bool(data.get("backfill_complete", False))
    except Exception as e:
        logger.warning(f"Failed to read existing donations file {output_path}: {e}")
        return [], None, False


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


def write_shared_donations(
    output_path: Path,
    country_id: str,
    items: List[Dict[str, Any]],
    backfill_date: Optional[str] = None,
    backfill_complete: Optional[bool] = None,
) -> None:
    """Atomically writes country donation transactions to the shared JSON file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload: Dict[str, Any] = {
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "countryId": country_id,
        "items": items,
    }
    if backfill_date is not None:
        payload["backfill_date"] = backfill_date
    if backfill_complete is not None:
        payload["backfill_complete"] = bool(backfill_complete)
    tmp_path = output_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, output_path)


def poll_donations_once(
    client: httpx.Client,
    tx_api_url: str,
    country_id: str,
    output_path: Path,
    max_pages: int = MAX_DONATION_PAGES,
    lookback_hours: int = DEFAULT_DONATION_LOOKBACK_HOURS,
    now_utc: Optional[datetime] = None,
    page_delay_sec: float = PAGINATION_DELAY_SEC,
    force_backfill: bool = False,
    since_utc: Optional[datetime] = None,
) -> int:
    """Fetches country transactions with cursor pagination and merges safely.

    By default paginates back to 00:00 Europe/Kyiv and retains `lookback_hours` (8 days).
    When `since_utc` is provided (one-time backfill mode), paginates backward until
    `createdAt < since_utc` without early-stopping on already-known newer IDs.
    """
    if not country_id:
        return 0

    today_str, today_start_utc = get_kyiv_today_start_utc(now_utc)
    if since_utc is not None:
        stop_boundary_utc = since_utc.astimezone(timezone.utc) if since_utc.tzinfo else since_utc.replace(tzinfo=timezone.utc)
        retention_cutoff = min(
            stop_boundary_utc,
            (now_utc or datetime.now(timezone.utc)) - timedelta(hours=lookback_hours),
        )
    else:
        stop_boundary_utc = today_start_utc
        retention_cutoff = min(
            today_start_utc - timedelta(hours=24),
            (now_utc or datetime.now(timezone.utc)) - timedelta(hours=lookback_hours),
        )

    existing_items, prev_backfill_date, prev_backfill_complete = _load_shared_donations(output_path, country_id)
    existing_by_id: Dict[str, Dict[str, Any]] = {}
    existing_no_id: List[Dict[str, Any]] = []
    for it in existing_items:
        tx_id = _extract_tx_id(it)
        if tx_id:
            existing_by_id[tx_id] = it
        else:
            existing_no_id.append(it)

    needs_backfill = (
        since_utc is not None
        or force_backfill
        or prev_backfill_date != today_str
        or not prev_backfill_complete
    )

    tx_filter_variants = [{"transactionType": "donation"}, {}]
    fetched_by_id: Dict[str, Dict[str, Any]] = {}
    fetched_no_id: List[Dict[str, Any]] = []
    reached_boundary = False
    got_any_200 = False
    had_mid_error = False

    for extra_filter in tx_filter_variants:
        variant_items: Dict[str, Dict[str, Any]] = {}
        variant_no_id: List[Dict[str, Any]] = []
        variant_reached_boundary = False
        variant_got_200 = False
        variant_failed = False
        cursor: Optional[str] = None
        seen_cursors = set()

        for page_idx in range(max(1, int(max_pages))):
            if page_idx > 0 and page_delay_sec > 0:
                time.sleep(page_delay_sec)
            payload: Dict[str, Any] = {"limit": 100, "countryId": country_id, **extra_filter}
            if cursor:
                payload["cursor"] = cursor
            url = f"{tx_api_url}?input={urllib.parse.quote(json.dumps(payload, separators=(',', ':')))}"
            try:
                resp = client.get(url, headers=_build_headers())
            except Exception as e:
                logger.warning(
                    f"Network error on page {page_idx + 1} from {tx_api_url}: {e} — preserving existing {output_path}."
                )
                variant_failed = True
                had_mid_error = True
                break

            if resp.status_code in (401, 403, 429):
                logger.warning(
                    f"HTTP {resp.status_code} on page {page_idx + 1} from {tx_api_url} — preserving existing {output_path}."
                )
                variant_failed = True
                had_mid_error = True
                break
            if resp.status_code != 200:
                logger.warning(
                    f"HTTP {resp.status_code} on page {page_idx + 1} from {tx_api_url}: {resp.text[:200]}"
                )
                variant_failed = True
                had_mid_error = True
                break

            variant_got_200 = True
            got_any_200 = True
            try:
                raw_json = resp.json()
            except ValueError as e:
                logger.warning(f"Invalid JSON on page {page_idx + 1} from {tx_api_url}: {e}")
                variant_failed = True
                had_mid_error = True
                break

            data = raw_json.get("result", {}).get("data", {}) if isinstance(raw_json, dict) else {}
            if isinstance(data, dict) and "json" in data:
                data = data.get("json") or {}
            items = data.get("items", []) if isinstance(data, dict) else []
            if not items:
                variant_reached_boundary = True
                break

            stop_page = False
            added_this_page = 0
            for it in items:
                if not isinstance(it, dict):
                    continue
                tx_id = _extract_tx_id(it)
                ts_dt = _extract_tx_ts(it)
                if ts_dt is not None and ts_dt < stop_boundary_utc:
                    variant_reached_boundary = True
                    stop_page = True
                    if ts_dt >= retention_cutoff:
                        if tx_id and tx_id not in variant_items:
                            variant_items[tx_id] = it
                    continue
                if not needs_backfill and tx_id and tx_id in existing_by_id:
                    variant_reached_boundary = True
                    stop_page = True
                    break
                if tx_id:
                    if tx_id not in variant_items:
                        variant_items[tx_id] = it
                        added_this_page += 1
                else:
                    variant_no_id.append(it)
                    added_this_page += 1

            next_cursor = data.get("nextCursor") if isinstance(data, dict) else None
            if stop_page:
                break
            if not next_cursor or next_cursor in seen_cursors:
                variant_reached_boundary = True
                break
            if added_this_page == 0:
                variant_reached_boundary = True
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        if variant_failed:
            # Never overwrite existing donations file with partial/truncated results
            logger.warning(f"Skipping write to {output_path}: pagination aborted due to upstream error.")
            return 0

        if variant_got_200 and (variant_items or variant_no_id):
            fetched_by_id = variant_items
            fetched_no_id = variant_no_id
            reached_boundary = variant_reached_boundary
            break

        if variant_got_200 and variant_reached_boundary:
            reached_boundary = True

    if not got_any_200 or had_mid_error:
        logger.warning(f"Skipping write to {output_path}: no complete HTTP 200 sync from {tx_api_url}.")
        return 0

    # Merge fetched items with existing items (deduplicated by transaction ID)
    merged_by_id: Dict[str, Dict[str, Any]] = {}
    for tx_id, it in existing_by_id.items():
        ts_dt = _extract_tx_ts(it)
        if ts_dt is None or ts_dt >= retention_cutoff:
            merged_by_id[tx_id] = it
    for tx_id, it in fetched_by_id.items():
        merged_by_id[tx_id] = it

    merged_items = list(merged_by_id.values()) + existing_no_id + fetched_no_id
    merged_items.sort(
        key=lambda x: _extract_tx_ts(x) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )

    final_backfill_complete = bool(
        reached_boundary or (prev_backfill_date == today_str and prev_backfill_complete)
    )
    write_shared_donations(
        output_path,
        country_id,
        merged_items,
        backfill_date=today_str,
        backfill_complete=final_backfill_complete,
    )
    if merged_items and isinstance(merged_items[0], dict):
        s = merged_items[0]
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
    logger.info(
        f"Synced {len(fetched_by_id)} fetched / {len(merged_items)} total country transactions "
        f"(backfill_date={today_str}, complete={final_backfill_complete}) to {output_path}"
    )
    return len(merged_items)


def _parse_iso_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def main() -> None:
    parser = argparse.ArgumentParser(description="WarEra Contract & Country Donations Watcher")
    parser.add_argument(
        "--backfill-since",
        type=str,
        default=None,
        help="Run a one-time country donations backfill back to this ISO-8601 UTC timestamp (e.g. 2026-12-20T22:00:00Z) and exit.",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="Override maximum pagination pages for backfill/poll.",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=None,
        help="Override delay in seconds between pagination requests.",
    )
    args = parser.parse_args()

    mu_id = os.getenv("WARERA_MU_ID", "69af3162a583a3b5f9941e71").strip()
    poll_sec = max(15, int(os.getenv("POLL_INTERVAL_SEC", "45") or 45))
    api_url = os.getenv("WARERA_CONTRACT_API_URL", "https://api3.warera.io/trpc/mercenaryContract.getContracts").strip()
    output_path = Path(os.getenv("WARERA_ACTIVE_CONTRACT_FILE", "/share/warera_active_contract.json"))

    donation_country_id = os.getenv("DONATION_COUNTRY_ID", "6813b6d546e731854c7ac865").strip()
    donation_poll_sec = max(60, int(os.getenv("DONATION_POLL_INTERVAL_SEC", "300") or 300))
    donation_lookback_hours = max(48, int(os.getenv("DONATION_LOOKBACK_HOURS", str(DEFAULT_DONATION_LOOKBACK_HOURS)) or DEFAULT_DONATION_LOOKBACK_HOURS))
    donation_max_pages = max(1, int(os.getenv("DONATION_MAX_PAGES", str(MAX_DONATION_PAGES)) or MAX_DONATION_PAGES))
    donations_output_path = Path(os.getenv("WARERA_COUNTRY_DONATIONS_FILE", "/share/warera_country_donations.json"))
    tx_api_base = api_url.rsplit("/", 1)[0] if "/" in api_url else "https://api3.warera.io/trpc"
    tx_api_url = os.getenv("WARERA_TX_API_URL", f"{tx_api_base}/transaction.getPaginatedTransactions").strip()
    last_donation_poll = 0.0

    if args.backfill_since:
        if not os.getenv("WARERA_COOKIE", "").strip():
            logger.error("WARERA_COOKIE is empty — cannot run backfill.")
            sys.exit(1)
        try:
            since_dt = _parse_iso_utc(args.backfill_since)
        except ValueError as e:
            logger.error("Invalid --backfill-since timestamp '%s': %s", args.backfill_since, e)
            sys.exit(1)
        bf_pages = max(1, args.max_pages if args.max_pages is not None else DEFAULT_BACKFILL_MAX_PAGES)
        bf_delay = max(0.0, args.delay if args.delay is not None else 0.5)
        logger.info(
            "Starting one-time donations backfill: country=%s since=%s max_pages=%d delay=%.2fs lookback=%dh output=%s",
            donation_country_id,
            since_dt.isoformat(),
            bf_pages,
            bf_delay,
            donation_lookback_hours,
            donations_output_path,
        )
        with httpx.Client(timeout=20.0) as client:
            total = poll_donations_once(
                client,
                tx_api_url,
                donation_country_id,
                donations_output_path,
                max_pages=bf_pages,
                lookback_hours=donation_lookback_hours,
                page_delay_sec=bf_delay,
                force_backfill=True,
                since_utc=since_dt,
            )
        logger.info("One-time donations backfill finished: total_items=%d in %s", total, donations_output_path)
        return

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
                        poll_donations_once(
                            client,
                            tx_api_url,
                            donation_country_id,
                            donations_output_path,
                            max_pages=args.max_pages if args.max_pages is not None else donation_max_pages,
                            lookback_hours=donation_lookback_hours,
                            page_delay_sec=args.delay if args.delay is not None else PAGINATION_DELAY_SEC,
                        )
            except Exception as e:
                logger.error(f"Poll error: {e}")
            time.sleep(poll_sec)


if __name__ == "__main__":
    main()
