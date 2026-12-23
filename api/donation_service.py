"""
WarEra Clan Country Donation Monitor & Scheduled Report Service.
Polls `mu.getById` and `transaction.getPaginatedTransactions` via the official WarEra API,
persists matching country treasury donations in SQLite, and sends daily (23:59) + Sunday weekly
reports to the configured Telegram chat/topic.
"""

import asyncio
from datetime import date, datetime, time as dt_time, timedelta, timezone, tzinfo
import json
import logging
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

import config
from donation_adapter import (
    DonationRecord,
    _extract_id,
    _parse_utc_timestamp,
    extract_transactions_page,
    parse_country_donation,
    parse_cumulative_country_donation,
)
from donation_db import DonationDB
from donation_formatter import (
    format_clan_report,
    format_daily_report,
    format_weekly_report,
    split_telegram_message,
)
from subscribers_db import SubscribersDB, get_shared_subscribers_db
from warera_client import WarEraClient

logger = logging.getLogger("WarEraDonationMonitor")


class _EuropeKyivFallback(tzinfo):
    """Deterministic Europe/Kyiv (EET/EEST) tzinfo fallback when system tzdata is absent (e.g. Windows)."""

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
        if dt is not None and self._is_dst(dt):
            return timedelta(hours=3)
        return timedelta(hours=2)

    def dst(self, dt: Optional[datetime]) -> timedelta:
        if dt is not None and self._is_dst(dt):
            return timedelta(hours=1)
        return timedelta(0)

    def tzname(self, dt: Optional[datetime]) -> str:
        return "EEST" if (dt is not None and self._is_dst(dt)) else "EET"


def _resolve_timezone(tz_name: str) -> tzinfo:
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        if tz_name in ("Europe/Kyiv", "Europe/Kiev"):
            return _EuropeKyivFallback()
        raise


def get_local_day_bounds(local_date: date, tz_name: str = "Europe/Kyiv") -> Tuple[datetime, datetime]:
    """Returns `(start_utc, end_utc)` for `[00:00:00.000000, 23:59:59.999999]` in `tz_name`."""
    tz = _resolve_timezone(tz_name)
    start_local = datetime.combine(local_date, dt_time.min, tzinfo=tz)
    end_local = datetime.combine(local_date, dt_time.max, tzinfo=tz)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def get_local_week_bounds(
    local_date: date, tz_name: str = "Europe/Kyiv"
) -> Tuple[date, date, datetime, datetime]:
    """Returns `(week_start_date, week_end_date, start_utc, end_utc)` for Mon–Sun in `tz_name`."""
    week_start = local_date - timedelta(days=local_date.weekday())
    week_end = week_start + timedelta(days=6)
    tz = _resolve_timezone(tz_name)
    start_local = datetime.combine(week_start, dt_time.min, tzinfo=tz)
    end_local = datetime.combine(week_end, dt_time.max, tzinfo=tz)
    return week_start, week_end, start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


class DonationMonitorService:
    """Background monitor & report scheduler for MU member donations to target country."""

    def __init__(
        self,
        db: Optional[DonationDB] = None,
        client: Optional[WarEraClient] = None,
        subscribers_db: Optional[SubscribersDB] = None,
    ):
        self.db = db or DonationDB()
        self.client = client or WarEraClient(
            base_url=getattr(config, "DONATION_API_BASE_URL", None) or None
        )
        self.subscribers_db = subscribers_db or get_shared_subscribers_db()
        self.is_running = False
        self._http_client: Optional[httpx.AsyncClient] = None
        self._roster: Dict[str, str] = {}
        self._roster_updated_at: float = 0.0
        try:
            saved_roster = self.db.get_state("mu_roster_json")
            if saved_roster:
                parsed_r = json.loads(saved_roster)
                if isinstance(parsed_r, dict):
                    self._roster = {str(k): str(v) for k, v in parsed_r.items()}
        except Exception:
            pass
        self._last_poll_at: float = 0.0
        self._last_pre_sync_date: Optional[date] = None
        self._sync_lock: Optional[asyncio.Lock] = None
        self._sync_lock_loop: Optional[asyncio.AbstractEventLoop] = None
        # TTL caches (20 min) for clan search, clan rosters, and user_id -> mu_id mapping
        self.clan_cache_ttl_seconds: int = 1200
        self._clan_search_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._clan_roster_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._user_mu_cache: Dict[str, Tuple[float, str]] = {}

    def _get_sync_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._sync_lock is None or self._sync_lock_loop is not loop:
            self._sync_lock = asyncio.Lock()
            self._sync_lock_loop = loop
        return self._sync_lock

    @property
    def mu_id(self) -> str:
        return str(getattr(config, "DONATION_MU_ID", "") or getattr(config, "MY_CLAN_ID", "") or getattr(config, "DEFAULT_MU_ID", "")).strip()

    @property
    def country_id(self) -> str:
        return str(getattr(config, "DONATION_COUNTRY_ID", "") or "").strip()

    @property
    def timezone_name(self) -> str:
        return str(getattr(config, "DONATION_REPORT_TIMEZONE", "Europe/Kyiv") or "Europe/Kyiv").strip()

    @property
    def poll_interval_seconds(self) -> int:
        mins = max(1, int(getattr(config, "DONATION_POLL_INTERVAL_MINUTES", 15) or 15))
        return mins * 60

    @property
    def max_pages_per_cycle(self) -> int:
        return max(1, int(getattr(config, "DONATION_MAX_PAGES_PER_CYCLE", 10) or 10))

    async def get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=15.0)
        return self._http_client

    async def close(self) -> None:
        if self._http_client and not self._http_client.is_closed:
            await self._http_client.aclose()
        await self.client.close()

    def stop(self) -> None:
        self.is_running = False

    def resolve_report_target(self) -> Tuple[Optional[str], Optional[int]]:
        """Resolves `(chat_id, thread_id)` from config or fallback configured clan group."""
        cfg_chat = str(getattr(config, "DONATION_REPORT_CHAT_ID", "") or "").strip()
        cfg_thread_raw = getattr(config, "DONATION_REPORT_THREAD_ID", None)
        cfg_thread = int(cfg_thread_raw) if str(cfg_thread_raw or "").strip().isdigit() else None
        if cfg_chat:
            return cfg_chat, cfg_thread

        for cid in self.subscribers_db.get_all_authorized_chat_ids():
            gs = self.subscribers_db.get_user_group_settings(cid)
            if gs.get("enabled") and gs.get("group_chat_id"):
                return str(gs["group_chat_id"]), gs.get("topic_id")
        return None, None

    async def refresh_mu_roster(self, force: bool = False) -> Dict[str, str]:
        """Fetches current MU member IDs and usernames via `mu.getById` (60m cache)."""
        now = time.time()
        if not force and self._roster and (now - self._roster_updated_at) < 3600:
            return self._roster

        if not self.mu_id:
            logger.warning("DONATION_MU_ID is empty; skipping MU roster refresh.")
            return self._roster

        try:
            mu = await self.client.get_military_unit(self.mu_id)
        except Exception as e:
            logger.warning("Failed to fetch MU roster (%s): %s", self.mu_id, e)
            return self._roster

        if not isinstance(mu, dict):
            logger.warning("Unexpected mu.getById response for %s: %s", self.mu_id, type(mu).__name__)
            return self._roster

        raw_members = list(mu.get("members") or [])
        for role_key in ("owner", "commander", "leader"):
            rv = mu.get(role_key)
            if rv:
                raw_members.append(rv)
        for list_key in ("officers", "roles"):
            lv = mu.get(list_key)
            if isinstance(lv, list):
                raw_members.extend(lv)
        new_roster: Dict[str, str] = {}
        for entry in raw_members:
            if isinstance(entry, str) and entry.strip():
                uid = entry.strip()
                uname = await self.client.get_user_name(uid, fallback=uid)
                new_roster[uid] = uname
            elif isinstance(entry, dict):
                uid = _extract_id(entry.get("_id") or entry.get("user") or entry.get("userId") or entry.get("id"))
                if uid:
                    uname = entry.get("username") or entry.get("name")
                    if not isinstance(uname, str) or not uname.strip():
                        uname = await self.client.get_user_name(uid, fallback=uid)
                    new_roster[uid] = uname.strip()

        if new_roster:
            self._roster = new_roster
            self._roster_updated_at = now
            self.db.update_username_snapshots(new_roster)
            try:
                self.db.set_state("mu_roster_json", json.dumps(new_roster, ensure_ascii=False))
            except Exception:
                pass
        return self._roster

    async def _sync_from_transactions_api(
        self,
        member_ids: Set[str],
        roster: Dict[str, str],
        pages_limit: int,
    ) -> Optional[int]:
        """
        Attempts to poll `transaction.getPaginatedTransactions` using the official API key.
        Returns `int` (inserted count) if endpoint succeeded, or `None` if unavailable/401.
        """
        watermark = self.db.get_watermark()
        cutoff_utc = (watermark - timedelta(minutes=15)) if watermark else None
        cursor: Optional[str] = None
        newest_seen_utc: Optional[datetime] = None
        total_inserted = 0

        for page_idx in range(pages_limit):
            payload: Dict[str, Any] = {"countryId": self.country_id, "limit": 100}
            if cursor:
                payload["cursor"] = cursor

            try:
                raw_page = await self.client.call_trpc(
                    "transaction.getPaginatedTransactions",
                    payload,
                    method="GET",
                )
            except Exception as e:
                logger.warning("transaction.getPaginatedTransactions error on page %d: %s", page_idx + 1, e)
                return total_inserted if page_idx > 0 else None

            if raw_page is None:
                return total_inserted if page_idx > 0 else None

            items, next_cursor = extract_transactions_page(raw_page)
            if not items:
                break

            to_insert: List[DonationRecord] = []
            stop_pagination = False

            for raw_tx in items:
                tx_id = _extract_id(raw_tx.get("_id") or raw_tx.get("transactionId") or raw_tx.get("id"))
                if tx_id and self.db.has_transaction(tx_id):
                    stop_pagination = True
                    break

                raw_ts = _parse_utc_timestamp(
                    raw_tx.get("createdAt") or raw_tx.get("donatedAt") or raw_tx.get("timestamp") or raw_tx.get("date")
                )
                if raw_ts is not None:
                    if newest_seen_utc is None or raw_ts > newest_seen_utc:
                        newest_seen_utc = raw_ts
                    if cutoff_utc is not None and raw_ts < cutoff_utc:
                        stop_pagination = True
                        break

                rec = parse_country_donation(
                    raw_tx=raw_tx,
                    target_country_id=self.country_id,
                    mu_member_ids=None,
                    mu_id="",
                )
                if rec is not None:
                    resolved_mu_id = self.mu_id if rec.user_id in member_ids else rec.mu_id
                    resolved_name = rec.username_snapshot or roster.get(rec.user_id)
                    if resolved_mu_id != rec.mu_id or resolved_name != rec.username_snapshot:
                        rec = DonationRecord(
                            transaction_id=rec.transaction_id,
                            user_id=rec.user_id,
                            username_snapshot=resolved_name,
                            mu_id=resolved_mu_id,
                            country_id=rec.country_id,
                            amount=rec.amount,
                            currency=rec.currency,
                            tx_type=rec.tx_type,
                            donated_at_utc=rec.donated_at_utc,
                            raw_json=rec.raw_json,
                        )
                    to_insert.append(rec)

            if to_insert:
                total_inserted += self.db.insert_donations(to_insert)

            if stop_pagination or not next_cursor:
                break
            cursor = next_cursor

        if newest_seen_utc is not None and (watermark is None or newest_seen_utc > watermark):
            self.db.set_watermark(newest_seen_utc)

        return total_inserted

    def _sync_from_shared_donations_file(
        self,
        member_ids: Set[str],
        roster: Dict[str, str],
    ) -> Optional[int]:
        """
        Reads recent country transactions from `/share/warera_country_donations.json`
        written by `warera_contract_watcher` (0 network calls from WarEra Suite).
        Returns `int` inserted count if file is fresh, else `None`.
        """
        shared_path = Path(os.getenv("WARERA_COUNTRY_DONATIONS_FILE", "/share/warera_country_donations.json"))
        if not shared_path.exists():
            return None
        try:
            payload = json.loads(shared_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return None
            if str(payload.get("countryId") or "").strip() != self.country_id:
                return None
            upd_raw = payload.get("updated_at")
            if not upd_raw:
                return None
            upd_dt = _parse_utc_timestamp(upd_raw)
            if upd_dt is None or (datetime.now(timezone.utc) - upd_dt).total_seconds() > 900:
                return None
            items = payload.get("items")
            if not isinstance(items, list):
                return None

            boot_raw = self.db.get_state(f"baseline_init:{self.country_id}")
            boot_dt = _parse_utc_timestamp(boot_raw) if boot_raw else None

            to_insert: List[DonationRecord] = []
            matched_count = 0
            own_mu_count = 0
            already_stored = 0
            skipped_synthetic = 0
            for raw_tx in items:
                rec = parse_country_donation(
                    raw_tx=raw_tx,
                    target_country_id=self.country_id,
                    mu_member_ids=None,
                    mu_id="",
                )
                if rec is None:
                    continue
                matched_count += 1
                if rec.user_id in member_ids:
                    own_mu_count += 1
                if self.db.has_transaction(rec.transaction_id):
                    already_stored += 1
                    continue
                if (
                    boot_dt is not None
                    and rec.donated_at_utc >= boot_dt
                    and self.db.has_matching_synthetic_delta(rec.user_id, rec.amount, rec.donated_at_utc)
                ):
                    skipped_synthetic += 1
                    continue
                resolved_mu_id = self.mu_id if rec.user_id in member_ids else rec.mu_id
                resolved_name = rec.username_snapshot or roster.get(rec.user_id)
                if resolved_mu_id != rec.mu_id or resolved_name != rec.username_snapshot:
                    rec = DonationRecord(
                        transaction_id=rec.transaction_id,
                        user_id=rec.user_id,
                        username_snapshot=resolved_name,
                        mu_id=resolved_mu_id,
                        country_id=rec.country_id,
                        amount=rec.amount,
                        currency=rec.currency,
                        tx_type=rec.tx_type,
                        donated_at_utc=rec.donated_at_utc,
                        raw_json=rec.raw_json,
                    )
                to_insert.append(rec)

            inserted = self.db.insert_donations(to_insert) if to_insert else 0
            logger.info(
                "Shared donations sync: read=%d matched=%d (own_mu=%d) already_stored=%d skipped_synthetic=%d inserted=%d",
                len(items),
                matched_count,
                own_mu_count,
                already_stored,
                skipped_synthetic,
                inserted,
            )
            if items and matched_count == 0:
                sample = items[0] if isinstance(items[0], dict) else {}
                logger.info(
                    "Shared donations file had %d items but 0 matched MU; sample_keys=%s sample_fields=%s",
                    len(items),
                    sorted(sample.keys()),
                    {k: sample.get(k) for k in ("transactionType", "type", "countryId", "country", "buyerId", "sellerId", "userId", "user", "money", "amount", "itemCode", "currency", "createdAt") if k in sample},
                )
            return inserted
        except Exception as e:
            logger.debug("Error reading shared country donations file: %s", e)
            return None

    async def sync_transactions(self, max_pages: Optional[int] = None, force_roster: bool = False) -> int:
        """
        Polls `warera_contract_watcher`'s `/share/warera_country_donations.json` first,
        then `transaction.getPaginatedTransactions` (official API key),
        and falls back to `donation.getManyPaginated` delta tracking.

        Serialized with an asyncio.Lock so concurrent callers wait for any in-flight
        sync to finish before querying DonationDB.
        """
        async with self._get_sync_lock():
            return await self._sync_transactions_locked(max_pages=max_pages, force_roster=force_roster)

    async def _sync_transactions_locked(self, max_pages: Optional[int] = None, force_roster: bool = False) -> int:
        if not self.mu_id or not self.country_id:
            logger.warning("Donation sync skipped: DONATION_MU_ID or DONATION_COUNTRY_ID is not configured.")
            return 0

        roster = await self.refresh_mu_roster(force=force_roster)
        member_ids: Set[str] = set(roster.keys())
        if not member_ids:
            logger.warning("Donation sync skipped: MU roster is empty for %s.", self.mu_id)
            return 0

        shared_inserted = self._sync_from_shared_donations_file(member_ids, roster)
        if shared_inserted is not None:
            return shared_inserted

        pages_limit = max_pages if max_pages is not None else self.max_pages_per_cycle

        tx_inserted = await self._sync_from_transactions_api(member_ids, roster, pages_limit)
        if tx_inserted is not None:
            return tx_inserted

        is_bootstrap = not self.db.has_any_baseline(self.country_id)
        boot_raw = self.db.get_state(f"baseline_init:{self.country_id}")
        boot_dt = _parse_utc_timestamp(boot_raw) if boot_raw else None

        cursor: Optional[str] = None
        total_inserted = 0
        to_insert: List[DonationRecord] = []

        for page_idx in range(pages_limit):
            payload: Dict[str, Any] = {"countryId": self.country_id, "limit": 100}
            if cursor:
                payload["cursor"] = cursor

            try:
                raw_page = await self.client.call_trpc(
                    "donation.getManyPaginated",
                    payload,
                    method="GET",
                )
            except Exception as e:
                logger.error("donation.getManyPaginated failed on page %d: %s", page_idx + 1, e)
                return total_inserted

            if raw_page is None:
                logger.warning("donation.getManyPaginated returned None on page %d.", page_idx + 1)
                break

            items, next_cursor = extract_transactions_page(raw_page)
            if not items:
                break

            for raw_doc in items:
                parsed = parse_cumulative_country_donation(raw_doc, self.country_id, None)
                if parsed is None:
                    continue

                uid = parsed["user_id"]
                total_amt = parsed["total_amount"]
                upd_utc = parsed["updated_at_utc"]
                crt_utc = parsed["created_at_utc"]
                prev_amt = self.db.get_baseline(self.country_id, uid)
                doc_mu_id = self.mu_id if uid in member_ids else ""

                if prev_amt is None:
                    self.db.set_baseline(self.country_id, uid, total_amt, upd_utc)
                    # Only count a brand-new donor's first donation if created after baseline init
                    if not is_bootstrap and boot_dt is not None and crt_utc >= boot_dt:
                        to_insert.append(
                            DonationRecord(
                                transaction_id=f"don_{parsed['doc_id']}_{total_amt}",
                                user_id=uid,
                                username_snapshot=roster.get(uid, uid),
                                mu_id=doc_mu_id,
                                country_id=self.country_id,
                                amount=total_amt,
                                currency="gold",
                                tx_type="countryDonation",
                                donated_at_utc=upd_utc,
                                raw_json=parsed["raw_json"],
                            )
                        )
                elif total_amt > prev_amt:
                    delta = total_amt - prev_amt
                    self.db.set_baseline(self.country_id, uid, total_amt, upd_utc)
                    to_insert.append(
                        DonationRecord(
                            transaction_id=f"don_{parsed['doc_id']}_{total_amt}",
                            user_id=uid,
                            username_snapshot=roster.get(uid, uid),
                            mu_id=doc_mu_id,
                            country_id=self.country_id,
                            amount=delta,
                            currency="gold",
                            tx_type="countryDonation",
                            donated_at_utc=upd_utc,
                            raw_json=parsed["raw_json"],
                        )
                    )

            if not next_cursor:
                break
            cursor = next_cursor

        if to_insert:
            total_inserted = self.db.insert_donations(to_insert)

        if is_bootstrap:
            self.db.set_state(
                f"baseline_init:{self.country_id}",
                self.db._to_utc_iso(datetime.now(timezone.utc)),
            )

        return total_inserted

    def build_daily_report(self, local_date: Optional[date] = None) -> str:
        tz = _resolve_timezone(self.timezone_name)
        target_date = local_date or datetime.now(tz).date()
        start_utc, end_utc = get_local_day_bounds(target_date, self.timezone_name)
        rows = self.db.aggregate_donations(
            country_id=self.country_id,
            start_utc=start_utc,
            end_utc=end_utc,
            mu_id=self.mu_id or None,
            roster=self._roster or None,
        )
        return format_daily_report(target_date, rows)

    def build_weekly_report(self, local_date: Optional[date] = None) -> str:
        tz = _resolve_timezone(self.timezone_name)
        target_date = local_date or datetime.now(tz).date()
        week_start, week_end, start_utc, end_utc = get_local_week_bounds(target_date, self.timezone_name)
        rows = self.db.aggregate_donations(
            country_id=self.country_id,
            start_utc=start_utc,
            end_utc=end_utc,
            mu_id=self.mu_id or None,
            roster=self._roster or None,
        )
        return format_weekly_report(week_start, week_end, rows)

    async def search_clans(self, query: str) -> List[Dict[str, Any]]:
        """
        Case-insensitive search for military units (clans) by name or tag.
        Cached in memory for `clan_cache_ttl_seconds` (20 min) to avoid HTTP 429 rate limits.
        """
        clean_q = (query or "").strip()
        if not clean_q:
            return []
        q_lower = clean_q.lower()
        now = time.time()

        cached = self._clan_search_cache.get(q_lower)
        if cached and (now - cached[0]) < self.clan_cache_ttl_seconds:
            return cached[1]

        try:
            raw_items = await self.client.search_military_units(clean_q)
        except Exception as e:
            logger.warning("Clan search failed for '%s': %s", clean_q, e)
            return cached[1] if cached else []

        results: List[Dict[str, Any]] = []
        seen_ids: Set[str] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            cid = _extract_id(item.get("_id") or item.get("id") or item.get("muId"))
            if not cid or cid in seen_ids:
                continue
            name = str(item.get("name") or "").strip()
            tag = str(item.get("tag") or item.get("shortName") or item.get("code") or item.get("abbreviation") or "").strip()
            if not name and not tag:
                continue
            # Match case-insensitively on name or tag (if server returned broader results)
            name_l = name.lower()
            tag_l = tag.lower()
            if q_lower not in name_l and q_lower not in tag_l:
                continue
            seen_ids.add(cid)
            members_raw = item.get("members")
            members_count = len(members_raw) if isinstance(members_raw, list) else int(item.get("memberCount") or item.get("membersCount") or 0)
            results.append({
                "mu_id": cid,
                "name": name or tag,
                "tag": tag,
                "members_count": members_count,
            })

        def _rank(entry: Dict[str, Any]) -> Tuple[int, str]:
            nl = entry["name"].lower()
            tl = entry["tag"].lower()
            if tl == q_lower or nl == q_lower:
                return (0, nl)
            if tl.startswith(q_lower) or nl.startswith(q_lower):
                return (1, nl)
            return (2, nl)

        results.sort(key=_rank)
        self._clan_search_cache[q_lower] = (now, results)
        return results

    async def resolve_clan_roster(self, mu_id: str, force: bool = False) -> Optional[Dict[str, Any]]:
        """
        Resolves clan metadata and current member `{user_id: username}` roster via `mu.getById`.
        Caches both `mu_id -> roster` and `user_id -> mu_id` for 20 min (`clan_cache_ttl_seconds`).
        """
        clean_id = (mu_id or "").strip()
        if not clean_id:
            return None
        now = time.time()

        cached = self._clan_roster_cache.get(clean_id)
        if not force and cached and (now - cached[0]) < self.clan_cache_ttl_seconds:
            return cached[1]

        try:
            mu = await self.client.get_military_unit(clean_id)
        except Exception as e:
            logger.warning("Failed to resolve clan roster (%s): %s", clean_id, e)
            return cached[1] if cached else None

        if not isinstance(mu, dict):
            return cached[1] if cached else None

        clan_name = str(mu.get("name") or "").strip() or clean_id
        clan_tag = str(mu.get("tag") or mu.get("shortName") or mu.get("code") or mu.get("abbreviation") or "").strip()

        raw_members = list(mu.get("members") or [])
        for role_key in ("owner", "commander", "leader"):
            rv = mu.get(role_key)
            if rv:
                raw_members.append(rv)
        for list_key in ("officers", "roles"):
            lv = mu.get(list_key)
            if isinstance(lv, list):
                raw_members.extend(lv)

        roster: Dict[str, str] = {}
        for entry in raw_members:
            if isinstance(entry, str) and entry.strip():
                uid = entry.strip()
                uname = await self.client.get_user_name(uid, fallback=uid)
                roster[uid] = uname
            elif isinstance(entry, dict):
                uid = _extract_id(entry.get("_id") or entry.get("user") or entry.get("userId") or entry.get("id"))
                if uid:
                    uname = entry.get("username") or entry.get("name")
                    if not isinstance(uname, str) or not uname.strip():
                        uname = await self.client.get_user_name(uid, fallback=uid)
                    roster[uid] = uname.strip()

        for uid in roster:
            self._user_mu_cache[uid] = (now, clean_id)

        resolved = {
            "mu_id": clean_id,
            "name": clan_name,
            "tag": clan_tag,
            "roster": roster,
        }
        self._clan_roster_cache[clean_id] = (now, resolved)
        return resolved

    def get_cached_user_mu(self, user_id: str) -> Optional[str]:
        """Returns cached `mu_id` for `user_id` if within TTL, else `None`."""
        entry = self._user_mu_cache.get(str(user_id).strip())
        if not entry:
            return None
        if (time.time() - entry[0]) >= self.clan_cache_ttl_seconds:
            return None
        return entry[1]

    def build_clan_report(
        self,
        clan_info: Dict[str, Any],
        period: str = "today",
        local_date: Optional[date] = None,
    ) -> str:
        """Builds a Ukrainian HTML donation report for a resolved clan (today / week / all)."""
        tz = _resolve_timezone(self.timezone_name)
        target_date = local_date or datetime.now(tz).date()
        roster: Dict[str, str] = clan_info.get("roster") or {}
        clan_name = str(clan_info.get("name") or clan_info.get("mu_id") or "Клан")
        clan_tag = str(clan_info.get("tag") or "")

        week_start: Optional[date] = None
        week_end: Optional[date] = None
        start_utc: Optional[datetime] = None
        end_utc: Optional[datetime] = None

        if period == "today":
            start_utc, end_utc = get_local_day_bounds(target_date, self.timezone_name)
        elif period == "week":
            week_start, week_end, start_utc, end_utc = get_local_week_bounds(target_date, self.timezone_name)
        else:
            period = "all"

        rows = self.db.aggregate_donations_by_users(
            country_id=self.country_id,
            user_ids=list(roster.keys()),
            start_utc=start_utc,
            end_utc=end_utc,
            roster=roster or None,
        )
        return format_clan_report(
            clan_name=clan_name,
            clan_tag=clan_tag,
            period=period,
            rows=rows,
            report_date=target_date if period == "today" else None,
            week_start=week_start,
            week_end=week_end,
        )

    async def send_telegram_report(
        self,
        chat_id: str,
        text: str,
        message_thread_id: Optional[int] = None,
    ) -> bool:
        from telegram_base import TelegramSender
        token = config.TELEGRAM_SNIPER_BOT_TOKEN or config.TELEGRAM_BOT_TOKEN
        if not token or not chat_id:
            return False
        sender = TelegramSender(token=token, timeout=15.0)
        try:
            msg_id = await sender.send_message(
                chat_id=str(chat_id),
                text=text,
                message_thread_id=message_thread_id,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            return msg_id is not None
        finally:
            await sender.close()

    async def run_scheduled_tick(self, now_utc: Optional[datetime] = None) -> None:
        """Single scheduler tick: periodic sync + 23:59 daily & Sunday 23:59:30 weekly reports."""
        now = now_utc or datetime.now(timezone.utc)
        tz = _resolve_timezone(self.timezone_name)
        local_now = now.astimezone(tz)
        local_date = local_now.date()

        # 1. Periodic incremental poll
        mono_now = time.time()
        if (mono_now - self._last_poll_at) >= self.poll_interval_seconds:
            self._last_poll_at = mono_now
            await self.sync_transactions()

        # 2. Pre-report sync at 23:58:45+
        in_pre_sync_window = (
            local_now.hour == 23
            and (
                (local_now.minute == 58 and local_now.second >= 45)
                or local_now.minute == 59
            )
        )
        if in_pre_sync_window and self._last_pre_sync_date != local_date:
            self._last_pre_sync_date = local_date
            await self.sync_transactions(force_roster=True)

        # 3. Daily report at 23:59:00+ (plus bounded morning catch-up before 12:00 if missed)
        if local_now.hour == 23 and local_now.minute == 59:
            daily_key = f"daily:{local_date.isoformat()}"
            if not self.db.is_report_sent(daily_key):
                if self._last_pre_sync_date != local_date:
                    self._last_pre_sync_date = local_date
                    await self.sync_transactions(force_roster=True)
                chat_id, thread_id = self.resolve_report_target()
                if chat_id:
                    report_text = self.build_daily_report(local_date)
                    if await self.send_telegram_report(chat_id, report_text, message_thread_id=thread_id):
                        self.db.mark_report_sent(daily_key)

            # 4. Weekly report every Sunday at 23:59:30+ right after daily report
            if local_now.weekday() == 6 and local_now.second >= 30:
                iso_year, iso_week, _ = local_date.isocalendar()
                weekly_key = f"weekly:{iso_year}-W{iso_week:02d}"
                if not self.db.is_report_sent(weekly_key):
                    chat_id, thread_id = self.resolve_report_target()
                    if chat_id:
                        weekly_text = self.build_weekly_report(local_date)
                        if await self.send_telegram_report(chat_id, weekly_text, message_thread_id=thread_id):
                            self.db.mark_report_sent(weekly_key)
        elif local_now.hour < 12:
            yesterday = local_date - timedelta(days=1)
            daily_key = f"daily:{yesterday.isoformat()}"
            need_daily = not self.db.is_report_sent(daily_key)
            need_weekly = False
            weekly_key = ""
            if yesterday.weekday() == 6:
                iso_year, iso_week, _ = yesterday.isocalendar()
                weekly_key = f"weekly:{iso_year}-W{iso_week:02d}"
                need_weekly = not self.db.is_report_sent(weekly_key)
            if need_daily or need_weekly:
                chat_id, thread_id = self.resolve_report_target()
                if chat_id:
                    if need_daily:
                        report_text = self.build_daily_report(yesterday)
                        if await self.send_telegram_report(chat_id, report_text, message_thread_id=thread_id):
                            self.db.mark_report_sent(daily_key)
                    if need_weekly:
                        weekly_text = self.build_weekly_report(yesterday)
                        if await self.send_telegram_report(chat_id, weekly_text, message_thread_id=thread_id):
                            self.db.mark_report_sent(weekly_key)

    async def start(self) -> None:
        if self.is_running:
            return
        self.is_running = True
        logger.info(
            "WarEra Donation Monitor started (mu=%s, country=%s, tz=%s, poll=%sm).",
            self.mu_id,
            self.country_id,
            self.timezone_name,
            self.poll_interval_seconds // 60,
        )
        try:
            while self.is_running:
                try:
                    await self.run_scheduled_tick()
                except Exception as e:
                    logger.error("Unexpected error in DonationMonitorService loop: %s", e)
                await asyncio.sleep(10)
        finally:
            self.is_running = False
            await self.close()


_donation_service_instance: Optional[DonationMonitorService] = None


def get_donation_monitor_service() -> DonationMonitorService:
    global _donation_service_instance
    if _donation_service_instance is None:
        _donation_service_instance = DonationMonitorService()
    return _donation_service_instance
