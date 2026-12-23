"""
Deterministic offline unit tests for Clan Member Country Donation Monitoring & Scheduled Reports.
No external network requests are performed.
"""

from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from donation_adapter import DonationRecord, parse_country_donation
from donation_db import DonationDB
from donation_formatter import (
    format_daily_report,
    format_gold_amount,
    format_weekly_report,
    split_telegram_message,
)
from donation_service import DonationMonitorService, get_local_day_bounds, get_local_week_bounds


def _make_record(
    tx_id: str,
    user_id: str,
    username: str,
    amount: str,
    donated_at_utc: datetime,
    country_id: str = "c_ua",
    mu_id: str = "mu_1",
) -> DonationRecord:
    return DonationRecord(
        transaction_id=tx_id,
        user_id=user_id,
        username_snapshot=username,
        mu_id=mu_id,
        country_id=country_id,
        amount=Decimal(amount),
        currency="gold",
        tx_type="countryDonation",
        donated_at_utc=donated_at_utc,
        raw_json="{}",
    )


def test_deduplication_by_transaction_id(tmp_path):
    """Re-ingesting identical transaction_id records produces no duplicates or inflated sums."""
    db = DonationDB(db_path=tmp_path / "donations.db")
    rec = _make_record("tx_1", "u1", "Luc1fer", "50", datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))

    assert db.insert_donations([rec]) == 1
    assert db.insert_donations([rec]) == 0
    assert db.has_transaction("tx_1") is True

    start_utc, end_utc = get_local_day_bounds(date(2026, 12, 21), "Europe/Kyiv")
    rows = db.aggregate_donations("c_ua", start_utc, end_utc)
    assert len(rows) == 1
    assert rows[0]["total"] == Decimal("50")


def test_filtering_includes_only_mu_members_donating_to_target_country():
    """Excludes non-members, other countries, MU donations, transfers, market, and non-gold items."""
    members = {"u1", "u2"}
    base_ts = "2026-12-21T15:00:00Z"

    # Valid country donation from MU member
    ok = parse_country_donation(
        {"_id": "t_ok", "type": "countryDonation", "user": "u1", "country": "c_ua", "amount": 25.5, "currency": "gold", "createdAt": base_ts},
        target_country_id="c_ua",
        mu_member_ids=members,
        mu_id="mu_1",
    )
    assert ok is not None
    assert ok.amount == Decimal("25.5")

    # Live WarEra transaction.getPaginatedTransactions schema: sellerCountryId + buyerId + money
    live_schema_ok = parse_country_donation(
        {
            "_id": "6b2903be4eb33ac5996f11c3",
            "transactionType": "donation",
            "buyerId": "u1",
            "sellerCountryId": "c_ua",
            "money": 100,
            "createdAt": "2026-12-21T10:47:26.490Z",
        },
        target_country_id="c_ua",
        mu_member_ids=members,
        mu_id="mu_1",
    )
    assert live_schema_ok is not None
    assert live_schema_ok.amount == Decimal("100")

    # Non-member
    assert parse_country_donation(
        {"_id": "t_non_mem", "type": "countryDonation", "user": "u999", "country": "c_ua", "amount": 50, "currency": "gold", "createdAt": base_ts},
        "c_ua", members, "mu_1",
    ) is None

    # Wrong country
    assert parse_country_donation(
        {"_id": "t_other_c", "type": "countryDonation", "user": "u1", "country": "c_pl", "amount": 50, "currency": "gold", "createdAt": base_ts},
        "c_ua", members, "mu_1",
    ) is None

    # MU donation / P2P transfer / market / contract
    for bad_type in ("muDonation", "transfer", "market", "mercenaryContract"):
        assert parse_country_donation(
            {"_id": f"t_{bad_type}", "type": bad_type, "user": "u1", "country": "c_ua", "amount": 50, "currency": "gold", "createdAt": base_ts},
            "c_ua", members, "mu_1",
        ) is None

    # Non-gold currency
    assert parse_country_donation(
        {"_id": "t_cash", "type": "countryDonation", "user": "u1", "country": "c_ua", "amount": 50, "currency": "cash", "createdAt": base_ts},
        "c_ua", members, "mu_1",
    ) is None


def test_member_rename_and_left_mu_attribution(tmp_path):
    """User rename updates display name under single user_id sum; left member still appears in period report."""
    db = DonationDB(db_path=tmp_path / "donations.db")
    db.insert_donations([
        _make_record("tx_1", "u1", "OldName", "30", datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)),
        _make_record("tx_2", "u1", "OldName", "20", datetime(2026, 12, 21, 11, 0, tzinfo=timezone.utc)),
        _make_record("tx_3", "u_left", "Leaver", "15", datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)),
    ])
    # Roster refresh renames u1 -> NewName and no longer contains u_left
    db.update_username_snapshots({"u1": "NewName"})

    start_utc, end_utc = get_local_day_bounds(date(2026, 12, 21), "Europe/Kyiv")
    rows = db.aggregate_donations("c_ua", start_utc, end_utc)
    assert [(r["user_id"], r["username"], r["total"]) for r in rows] == [
        ("u1", "NewName", Decimal("50")),
        ("u_left", "Leaver", Decimal("15")),
    ]

    # When roster includes non-donating MU members, they appear with 0g sorted alphabetically at bottom
    rows_with_zeros = db.aggregate_donations(
        "c_ua", start_utc, end_utc, roster={"u1": "NewName", "u_zero_b": "Zorro", "u_zero_a": "Alpha"}
    )
    assert [(r["username"], r["total"]) for r in rows_with_zeros] == [
        ("NewName", Decimal("50")),
        ("Leaver", Decimal("15")),
        ("Alpha", Decimal("0")),
        ("Zorro", Decimal("0")),
    ]


def test_timezone_boundaries_kyiv_day_and_iso_week(tmp_path):
    """23:58:59 and 00:00:01 in Europe/Kyiv (UTC+2 in Dec) map to the correct local day and Mon–Sun week."""
    db = DonationDB(db_path=tmp_path / "donations.db")
    # 2026-12-20 is Sunday; 23:58:59 Kyiv = 21:58:59 UTC
    # 2026-12-21 is Monday; 00:00:01 Kyiv = 22:00:01 UTC on Dec 20
    db.insert_donations([
        _make_record("tx_sun", "u1", "SunDonor", "10", datetime(2026, 12, 20, 21, 58, 59, tzinfo=timezone.utc)),
        _make_record("tx_mon", "u2", "MonDonor", "25", datetime(2026, 12, 20, 22, 0, 1, tzinfo=timezone.utc)),
    ])

    sun_start, sun_end = get_local_day_bounds(date(2026, 12, 20), "Europe/Kyiv")
    mon_start, mon_end = get_local_day_bounds(date(2026, 12, 21), "Europe/Kyiv")
    assert [r["username"] for r in db.aggregate_donations("c_ua", sun_start, sun_end)] == ["SunDonor"]
    assert [r["username"] for r in db.aggregate_donations("c_ua", mon_start, mon_end)] == ["MonDonor"]

    w_start, w_end, w_start_utc, w_end_utc = get_local_week_bounds(date(2026, 12, 27), "Europe/Kyiv")
    assert w_start == date(2026, 12, 21)
    assert w_end == date(2026, 12, 27)
    assert [r["username"] for r in db.aggregate_donations("c_ua", w_start_utc, w_end_utc)] == ["MonDonor"]


def test_formatting_daily_weekly_sorting_and_empty_states():
    """Verifies exact DD.MM.YY formatting, Decimal gold formatting, sorting/tie-breaks, and empty states."""
    assert format_gold_amount(Decimal("50.0")) == "50g"
    assert format_gold_amount(Decimal("12.500")) == "12.5g"

    daily = format_daily_report(
        date(2026, 12, 21),
        [
            {"username": "M1ph", "total": Decimal("20.0")},
            {"username": "alpha", "total": Decimal("50.0")},
            {"username": "Luc1fer", "total": Decimal("50")},
        ],
    )
    assert daily == (
        "🏛 <b>ДОНАТИ В КРАЇНУ • 21.12.26</b>\n"
        "<blockquote>1. alpha — <code>50g</code>\n"
        "2. Luc1fer — <code>50g</code>\n"
        "3. M1ph — <code>20g</code></blockquote>\n"
        "Всього: <code>120g</code>"
    )
    assert format_daily_report(date(2026, 12, 21), []) == (
        "🏛 <b>ДОНАТИ В КРАЇНУ • 21.12.26</b>\n"
        "<blockquote>⚪️ Донатів у країну за день не зафіксовано.</blockquote>"
    )

    weekly = format_weekly_report(
        date(2026, 12, 21),
        date(2026, 12, 27),
        [
            {"username": "Luc1fer", "total": Decimal("350")},
            {"username": "M1ph", "total": Decimal("140")},
        ],
    )
    assert weekly == (
        "🏛 <b>ТИЖНЕВИЙ ЗВІТ • 21.12.26 – 27.12.26</b>\n"
        "<blockquote>1. Luc1fer — <code>350g</code>\n"
        "2. M1ph — <code>140g</code></blockquote>\n"
        "Всього: <code>490g</code>"
    )
    assert format_weekly_report(date(2026, 12, 21), date(2026, 12, 27), []) == (
        "🏛 <b>ТИЖНЕВИЙ ЗВІТ • 21.12.26 – 27.12.26</b>\n"
        "<blockquote>⚪️ Донатів у країну за тиждень не зафіксовано.</blockquote>"
    )


def test_telegram_message_splitting():
    """Oversized reports split cleanly on newline boundaries under 4096 chars."""
    lines = ["21.12.26"] + [f"Player_{i:04d} - {i}g" for i in range(400)]
    full = "\n".join(lines)
    assert len(full) > 4096
    chunks = split_telegram_message(full, max_len=4096)
    assert len(chunks) >= 2
    assert all(len(c) <= 4096 for c in chunks)
    assert "\n".join(chunks) == full


@pytest.mark.anyio
async def test_restart_idempotency_and_failed_send_retry(tmp_path):
    """Already-sent daily/weekly keys are skipped across restarts; failed send allows retry; preview does not mark sent."""
    db = DonationDB(db_path=tmp_path / "donations.db")
    client = MagicMock()
    client.close = AsyncMock()
    client.get_military_unit = AsyncMock(return_value={"members": ["u1"]})
    client.get_user_name = AsyncMock(return_value="Luc1fer")
    client.call_trpc = AsyncMock(return_value={"items": []})

    svc = DonationMonitorService(db=db, client=client)
    svc.resolve_report_target = MagicMock(return_value=("-100123", 7))

    # Manual preview must NOT mark report keys as sent
    with patch("donation_service.config.DONATION_COUNTRY_ID", "c_ua"), \
         patch("donation_service.config.DONATION_MU_ID", "mu_1"):
        _ = svc.build_daily_report(date(2026, 12, 27))
        _ = svc.build_weekly_report(date(2026, 12, 27))
    assert db.is_report_sent("daily:2026-12-27") is False
    assert db.is_report_sent("weekly:2026-W52") is False

    # Sunday 2026-12-27 23:59:35 Kyiv = 21:59:35 UTC
    sun_utc = datetime(2026, 12, 27, 21, 59, 35, tzinfo=timezone.utc)

    # First attempt fails -> report keys MUST NOT be marked sent
    svc.send_telegram_report = AsyncMock(return_value=False)
    with patch("donation_service.config.DONATION_COUNTRY_ID", "c_ua"), \
         patch("donation_service.config.DONATION_MU_ID", "mu_1"):
        await svc.run_scheduled_tick(now_utc=sun_utc)
    assert db.is_report_sent("daily:2026-12-27") is False
    assert db.is_report_sent("weekly:2026-W52") is False

    # Second attempt succeeds -> both daily and weekly sent and marked
    svc.send_telegram_report = AsyncMock(return_value=True)
    with patch("donation_service.config.DONATION_COUNTRY_ID", "c_ua"), \
         patch("donation_service.config.DONATION_MU_ID", "mu_1"):
        await svc.run_scheduled_tick(now_utc=sun_utc)
    assert svc.send_telegram_report.await_count == 2
    assert db.is_report_sent("daily:2026-12-27") is True
    assert db.is_report_sent("weekly:2026-W52") is True

    # Simulated bot restart with same DB -> no duplicate sends
    svc2 = DonationMonitorService(db=DonationDB(db_path=tmp_path / "donations.db"), client=client)
    svc2.resolve_report_target = MagicMock(return_value=("-100123", 7))
    svc2.send_telegram_report = AsyncMock(return_value=True)
    with patch("donation_service.config.DONATION_COUNTRY_ID", "c_ua"), \
         patch("donation_service.config.DONATION_MU_ID", "mu_1"):
        await svc2.run_scheduled_tick(now_utc=sun_utc)
    svc2.send_telegram_report.assert_not_awaited()


@pytest.mark.anyio
async def test_pagination_stop_conditions(tmp_path):
    """Verifies transaction.getPaginatedTransactions stop conditions AND fallback to donation.getManyPaginated."""
    db = DonationDB(db_path=tmp_path / "donations.db")

    client = MagicMock()
    client.close = AsyncMock()
    client.get_military_unit = AsyncMock(return_value={"members": ["u1", "u2"]})
    client.get_user_name = AsyncMock(side_effect=lambda uid, fallback="": {"u1": "Luc1fer", "u2": "M1ph"}.get(uid, fallback))

    # A) Primary transaction.getPaginatedTransactions returns None (401) -> falls back to donation.getManyPaginated
    async def fake_trpc_fallback(endpoint, payload, method="GET"):
        if endpoint == "transaction.getPaginatedTransactions":
            return None
        return {
            "items": [
                {"_id": "d1", "userId": "u1", "countryId": "c_ua", "muId": None, "partyId": None, "amount": 1000, "createdAt": "2026-03-09T10:00:00Z", "updatedAt": "2026-12-20T10:00:00Z"},
                {"_id": "d_mu", "userId": "u1", "countryId": "c_ua", "muId": "mu_1", "partyId": None, "amount": 500, "createdAt": "2026-03-09T10:00:00Z", "updatedAt": "2026-12-21T10:00:00Z"},
                {"_id": "d_out", "userId": "u_outsider", "countryId": "c_ua", "muId": None, "partyId": None, "amount": 900, "createdAt": "2026-03-09T10:00:00Z", "updatedAt": "2026-12-21T10:00:00Z"},
            ],
        }

    client.call_trpc = AsyncMock(side_effect=fake_trpc_fallback)
    svc = DonationMonitorService(db=db, client=client)
    with patch("donation_service.config.DONATION_COUNTRY_ID", "c_ua"), \
         patch("donation_service.config.DONATION_MU_ID", "mu_1"):
        assert await svc.sync_transactions(max_pages=5) == 0

    # Second poll via fallback: u1 donated +50g (1000 -> 1050) -> 1 delta record of 50g inserted!
    async def fake_trpc_fallback_2(endpoint, payload, method="GET"):
        if endpoint == "transaction.getPaginatedTransactions":
            return None
        return {
            "items": [
                {"_id": "d1", "userId": "u1", "countryId": "c_ua", "muId": None, "partyId": None, "amount": 1050, "createdAt": "2026-03-09T10:00:00Z", "updatedAt": "2026-12-21T12:00:00Z"},
            ],
        }

    client.call_trpc = AsyncMock(side_effect=fake_trpc_fallback_2)
    with patch("donation_service.config.DONATION_COUNTRY_ID", "c_ua"), \
         patch("donation_service.config.DONATION_MU_ID", "mu_1"):
        assert await svc.sync_transactions(max_pages=5) == 1

    start_utc, end_utc = get_local_day_bounds(date(2026, 12, 21), "Europe/Kyiv")
    rows = db.aggregate_donations("c_ua", start_utc, end_utc)
    assert len(rows) == 1
    assert rows[0]["username"] == "Luc1fer"
    assert rows[0]["total"] == Decimal("50")

    # B) When transaction.getPaginatedTransactions succeeds, it stops at known transaction_id & respects max_pages
    db2 = DonationDB(db_path=tmp_path / "donations_tx.db")
    db2.insert_donations([
        _make_record("tx_known", "u1", "Luc1fer", "10", datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc))
    ])
    client.call_trpc = AsyncMock(side_effect=[
        {
            "items": [
                {"_id": "tx_new", "type": "donation", "user": "u1", "country": "c_ua", "amount": 5, "currency": "gold", "createdAt": "2026-12-21T12:25:00Z"},
                {"_id": "tx_known", "type": "donation", "user": "u1", "country": "c_ua", "amount": 10, "currency": "gold", "createdAt": "2026-12-21T10:00:00Z"},
            ],
            "nextCursor": "cur_2",
        },
        {"items": [], "nextCursor": None},
    ])
    svc2 = DonationMonitorService(db=db2, client=client)
    with patch("donation_service.config.DONATION_COUNTRY_ID", "c_ua"), \
         patch("donation_service.config.DONATION_MU_ID", "mu_1"):
        assert await svc2.sync_transactions(max_pages=5) == 1
    assert client.call_trpc.await_count == 1


@pytest.mark.anyio
async def test_shared_country_donations_file_backfills_without_double_counting(tmp_path, monkeypatch):
    """Reads /share/warera_country_donations.json from watcher, backfills pre-baseline tx, and avoids double-counting synthetic deltas."""
    import sys
    from pathlib import Path

    watcher_dir = str(Path(__file__).resolve().parent.parent / "warera_contract_watcher")
    if watcher_dir not in sys.path:
        sys.path.insert(0, watcher_dir)
    from watcher import write_shared_donations

    db = DonationDB(db_path=tmp_path / "donations_shared.db")
    boot_dt = datetime(2026, 12, 21, 10, 20, 0, tzinfo=timezone.utc)
    db.set_state("baseline_init:c_ua", db._to_utc_iso(boot_dt))
    # Synthetic +5g delta already recorded after baseline_init
    db.insert_donations([
        _make_record("don_d1_10579.01", "u1", "Luc1fer", "5", datetime(2026, 12, 21, 10, 22, 0, tzinfo=timezone.utc)),
    ])

    shared_file = tmp_path / "warera_country_donations.json"
    write_shared_donations(shared_file, "c_ua", [
        # Pre-baseline 50g -> MUST be backfilled
        {"_id": "tx_am", "type": "donation", "user": "u1", "country": "c_ua", "amount": 50, "currency": "gold", "createdAt": "2026-12-21T08:00:00Z"},
        # Post-baseline 5g -> MUST be skipped because don_d1_10579.01 already recorded it
        {"_id": "tx_pm", "type": "donation", "user": "u1", "country": "c_ua", "amount": 5, "currency": "gold", "createdAt": "2026-12-21T10:22:00Z"},
    ])
    monkeypatch.setenv("WARERA_COUNTRY_DONATIONS_FILE", str(shared_file))

    client = MagicMock()
    client.close = AsyncMock()
    client.get_military_unit = AsyncMock(return_value={"members": ["u1"]})
    client.get_user_name = AsyncMock(return_value="Luc1fer")
    client.call_trpc = AsyncMock(side_effect=AssertionError("Should not call API when shared file is fresh"))

    svc = DonationMonitorService(db=db, client=client)
    with patch("donation_service.config.DONATION_COUNTRY_ID", "c_ua"), \
         patch("donation_service.config.DONATION_MU_ID", "mu_1"):
        inserted = await svc.sync_transactions()

    assert inserted == 1
    start_utc, end_utc = get_local_day_bounds(date(2026, 12, 21), "Europe/Kyiv")
    rows = db.aggregate_donations("c_ua", start_utc, end_utc)
    assert len(rows) == 1
    assert rows[0]["total"] == Decimal("55")


@pytest.mark.anyio
async def test_luc1fer_25g_not_suppressed_by_old_synthetic_delta_and_backfill_idempotent(tmp_path, monkeypatch):
    """Regression: an old synthetic don_* row from a previous day MUST NOT suppress Luc1fer's real 25g donation,
    and backfilled transactions older than already-stored rows must still be ingested without double-counting."""
    import sys
    from pathlib import Path

    watcher_dir = str(Path(__file__).resolve().parent.parent / "warera_contract_watcher")
    if watcher_dir not in sys.path:
        sys.path.insert(0, watcher_dir)
    from watcher import write_shared_donations

    lucifer_id = "69ac307162639a4c2ec5a0a5"
    country_id = "6813b6d546e731854c7ac865"

    db = DonationDB(db_path=tmp_path / "donations_lucifer.db")
    boot_dt = datetime(2026, 12, 21, 10, 20, 0, tzinfo=timezone.utc)
    db.set_state(f"baseline_init:{country_id}", db._to_utc_iso(boot_dt))
    # Previous-day synthetic delta row for Luc1fer (10g on Dec 21) AND a newer real tx on Dec 22 (05:45Z)
    db.insert_donations([
        _make_record("don_old_10", lucifer_id, "Luc1fer", "10", datetime(2026, 12, 21, 10, 22, 0, tzinfo=timezone.utc), country_id=country_id),
        _make_record("tx_newer", "u_other", "Other", "250", datetime(2026, 12, 22, 5, 45, 0, tzinfo=timezone.utc), country_id=country_id),
    ])

    shared_file = tmp_path / "warera_country_donations.json"
    write_shared_donations(shared_file, country_id, [
        # Already-stored newer tx comes FIRST in the file (must NOT cause early break!)
        {
            "_id": "tx_newer",
            "money": 250,
            "buyerId": "u_other",
            "sellerCountryId": country_id,
            "transactionType": "donation",
            "createdAt": "2026-12-22T05:45:00.000Z",
        },
        # Exact Luc1fer morning donation from production (older than tx_newer!)
        {
            "_id": "6b2a041ef7ee9ac24ecb34d9",
            "money": 25,
            "buyerId": lucifer_id,
            "sellerCountryId": country_id,
            "transactionType": "donation",
            "createdAt": "2026-12-22T05:01:18.093Z",
        },
    ])
    monkeypatch.setenv("WARERA_COUNTRY_DONATIONS_FILE", str(shared_file))

    client = MagicMock()
    client.close = AsyncMock()
    client.get_military_unit = AsyncMock(return_value={"members": [lucifer_id, "u_other"]})
    client.get_user_name = AsyncMock(side_effect=lambda uid, fallback="": {lucifer_id: "Luc1fer", "u_other": "Other"}.get(uid, fallback))
    client.call_trpc = AsyncMock(side_effect=AssertionError("Should use fresh shared file"))

    svc = DonationMonitorService(db=db, client=client)
    with patch("donation_service.config.DONATION_COUNTRY_ID", country_id), \
         patch("donation_service.config.DONATION_MU_ID", "mu_1"):
        inserted_first = await svc.sync_transactions()
        inserted_second = await svc.sync_transactions()

    assert inserted_first == 1
    assert inserted_second == 0  # idempotent!

    start_utc, end_utc = get_local_day_bounds(date(2026, 12, 22), "Europe/Kyiv")
    rows = db.aggregate_donations(country_id, start_utc, end_utc)
    by_user = {r["username"]: r["total"] for r in rows}
    assert by_user["Luc1fer"] == Decimal("25")
    assert by_user["Other"] == Decimal("250")


@pytest.mark.anyio
async def test_mandatory_sync_before_render_order_non_officer_concurrency_and_fallback(tmp_path, monkeypatch):
    """Covers strict sync->query->render order, first-click freshness, non-officer access,
    asyncio.Lock concurrency serialization, clean header, and error fallback."""
    import asyncio
    import sys
    from pathlib import Path
    import bot_handlers
    from subscribers_db import SubscribersDB

    watcher_dir = str(Path(__file__).resolve().parent.parent / "warera_contract_watcher")
    if watcher_dir not in sys.path:
        sys.path.insert(0, watcher_dir)
    from watcher import write_shared_donations

    # 1. Execution order + non-officer access + clean header
    events = []
    subs = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    subs.register_user("u_reg", "Regular")
    subs._subscribers["u_reg"]["authorized"] = True
    subs.save()

    bot = MagicMock()
    bot.subscribers_db = subs
    bot._is_admin = MagicMock(return_value=False)
    bot.answer_callback = AsyncMock()
    bot.edit_message = AsyncMock()
    bot.send_message = AsyncMock()

    svc_mock = MagicMock()
    svc_mock.country_id = "c_ua"

    async def fake_sync(**kwargs):
        events.append("sync")
        return 1

    def fake_daily():
        events.append("daily")
        return "🏛 <b>ДОНАТИ В КРАЇНУ • 22.12.26</b>\n<blockquote>1. Luc1fer — <code>25g</code></blockquote>"

    def fake_weekly():
        events.append("weekly")
        return "🏛 <b>ТИЖНЕВИЙ ЗВІТ • 21.12.26 – 27.12.26</b>\n<blockquote>1. Luc1fer — <code>25g</code></blockquote>"

    svc_mock.sync_transactions = AsyncMock(side_effect=fake_sync)
    svc_mock.build_daily_report = MagicMock(side_effect=fake_daily)
    svc_mock.build_weekly_report = MagicMock(side_effect=fake_weekly)

    with patch("donation_service.get_donation_monitor_service", return_value=svc_mock):
        await bot_handlers.handle_callback_query(bot, {
            "id": "cb1", "data": "donations_today",
            "from": {"id": 1}, "message": {"chat": {"id": "u_reg"}, "message_id": 10},
        })
        await bot_handlers.handle_callback_query(bot, {
            "id": "cb2", "data": "donations_week",
            "from": {"id": 1}, "message": {"chat": {"id": "u_reg"}, "message_id": 10},
        })
        await bot_handlers.handle_text_message(bot, {
            "text": "/donations_today", "from": {"id": 1}, "chat": {"id": "u_reg"},
        })

    assert events == ["sync", "daily", "sync", "weekly", "sync", "daily"]
    bot.answer_callback.assert_any_await("cb1", "🔄 Синхронізація...")
    rendered_today = bot.edit_message.await_args_list[0].args[2]
    assert "Синхронізовано" not in rendered_today

    # 2. Failure fallback shows warning banner + cached report
    svc_mock.sync_transactions = AsyncMock(side_effect=RuntimeError("boom"))
    bot.edit_message.reset_mock()
    with patch("donation_service.get_donation_monitor_service", return_value=svc_mock):
        await bot_handlers.handle_callback_query(bot, {
            "id": "cb3", "data": "donations_today",
            "from": {"id": 1}, "message": {"chat": {"id": "u_reg"}, "message_id": 10},
        })
    fallback_txt = bot.edit_message.await_args.args[2]
    assert "⚠️ Не вдалося оновити базу — показано останні збережені дані." in fallback_txt
    assert "Luc1fer" in fallback_txt

    # 3. Real service: concurrency lock + first-click freshness + idempotency
    db = DonationDB(db_path=tmp_path / "donations_conc.db")
    shared_file = tmp_path / "warera_country_donations.json"
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    write_shared_donations(shared_file, "c_ua", [
        {"_id": "tx_fresh_1", "money": 40, "buyerId": "u1", "sellerCountryId": "c_ua", "transactionType": "donation", "createdAt": now_iso},
    ])
    monkeypatch.setenv("WARERA_COUNTRY_DONATIONS_FILE", str(shared_file))

    client = MagicMock()
    client.close = AsyncMock()
    client.get_military_unit = AsyncMock(return_value={"members": ["u1"]})
    client.get_user_name = AsyncMock(return_value="Luc1fer")
    client.call_trpc = AsyncMock(side_effect=AssertionError("Must not call remote API when shared JSON is fresh"))

    svc = DonationMonitorService(db=db, client=client)
    orig_sync_file = svc._sync_from_shared_donations_file
    sync_started = asyncio.Event()
    allow_finish = asyncio.Event()

    async def slow_first_sync():
        sync_started.set()
        await allow_finish.wait()
        return orig_sync_file({"u1"}, {"u1": "Luc1fer"})

    with patch("donation_service.config.DONATION_COUNTRY_ID", "c_ua"), \
         patch("donation_service.config.DONATION_MU_ID", "mu_1"):
        # Acquire lock to simulate an in-flight sync, then launch a report click concurrently
        lock = svc._get_sync_lock()
        await lock.acquire()
        report_task = asyncio.create_task(bot_handlers._sync_and_build_donation_report(svc, "today"))
        await asyncio.sleep(0.05)
        assert not report_task.done()  # MUST wait for in-flight sync!
        orig_sync_file({"u1"}, {"u1": "Luc1fer"})
        lock.release()
        report_text = await report_task
        assert "40g" in report_text
        assert "Синхронізовано" not in report_text

        # Second click must be idempotent (still 40g, not 80g)
        report_text_2 = await bot_handlers._sync_and_build_donation_report(svc, "today")
        assert "40g" in report_text_2
        assert "80g" not in report_text_2


def test_aggregate_donations_by_users_preserves_synthetic_and_all_time(tmp_path):
    """Filters by user_ids across different mu_ids, keeps synthetic don_* rows, supports all-time."""
    db = DonationDB(db_path=tmp_path / "donations_clan.db")
    db.insert_donations([
        _make_record("tx_real_1", "u_a", "Alice", "100", datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc), mu_id="mu_old"),
        _make_record("don_doc1_150", "u_a", "Alice", "50", datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc), mu_id="mu_1"),
        _make_record("tx_other", "u_other", "Bob", "999", datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc), mu_id="mu_1"),
    ])

    # All-time for [u_a, u_zero] includes real + synthetic don_* rows and excludes u_other
    rows_all = db.aggregate_donations_by_users(
        country_id="c_ua",
        user_ids=["u_a", "u_zero"],
        start_utc=None,
        end_utc=None,
        roster={"u_a": "Alice", "u_zero": "ZeroMember"},
    )
    assert [(r["user_id"], r["total"]) for r in rows_all] == [
        ("u_a", Decimal("150")),
        ("u_zero", Decimal("0")),
    ]

    # Daily filter for Dec 22 only picks up synthetic 50g (must NOT be dropped)
    d_start, d_end = get_local_day_bounds(date(2026, 12, 22), "Europe/Kyiv")
    rows_day = db.aggregate_donations_by_users(
        country_id="c_ua",
        user_ids=["u_a"],
        start_utc=d_start,
        end_utc=d_end,
    )
    assert [(r["user_id"], r["total"]) for r in rows_day] == [("u_a", Decimal("50"))]


@pytest.mark.anyio
async def test_clan_search_roster_cache_and_telegram_flow(tmp_path):
    """Verifies case-insensitive search, 20-min TTL caching, multi/single match UI, and period toggles."""
    import bot_handlers
    from subscribers_db import SubscribersDB

    db = DonationDB(db_path=tmp_path / "donations_flow.db")
    db.insert_donations([
        _make_record("tx_old", "u1", "Alpha", "100", datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc), mu_id="mu_alpha"),
        _make_record("don_1_125", "u1", "Alpha", "25", datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc), mu_id="mu_alpha"),
    ])

    client = MagicMock()
    client.close = AsyncMock()
    client.search_military_units = AsyncMock(return_value=[
        {"_id": "mu_alpha", "name": "Ukrainian Wolves", "tag": "UAW", "members": ["u1", "u2"]},
        {"_id": "mu_beta", "name": "Ukrainian Bears", "tag": "UAB", "members": ["u3"]},
    ])
    client.get_military_unit = AsyncMock(return_value={
        "_id": "mu_alpha", "name": "Ukrainian Wolves", "tag": "UAW", "members": ["u1", "u2"],
    })
    client.get_user_name = AsyncMock(side_effect=lambda uid, fallback="": {"u1": "Alpha", "u2": "Beta"}.get(uid, fallback))

    svc = DonationMonitorService(db=db, client=client)

    with patch("donation_service.config.DONATION_COUNTRY_ID", "c_ua"):
        # Search hits API once; repeated search with different case hits TTL cache
        res1 = await svc.search_clans("uaw")
        res2 = await svc.search_clans("UAW")
        assert len(res1) == 1 and res1[0]["mu_id"] == "mu_alpha"
        assert res1 == res2
        assert client.search_military_units.await_count == 1

        # Roster resolution caches mu_id -> roster and user_id -> mu_id
        info1 = await svc.resolve_clan_roster("mu_alpha")
        info2 = await svc.resolve_clan_roster("mu_alpha")
        assert info1 == info2
        assert svc.get_cached_user_mu("u1") == "mu_alpha"
        assert client.get_military_unit.await_count == 1

        # Telegram bot flow: button -> FSM -> multi-match -> select -> toggle period
        subs = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
        subs.register_user("u_reg", "Regular")
        subs._subscribers["u_reg"]["authorized"] = True
        subs.save()

        bot = MagicMock()
        bot.subscribers_db = subs
        bot._pending_input = {}
        bot._is_admin = MagicMock(return_value=False)
        bot.answer_callback = AsyncMock()
        bot.edit_message = AsyncMock()
        bot.send_message = AsyncMock()

        with patch("donation_service.get_donation_monitor_service", return_value=svc):
            await bot_handlers.handle_callback_query(bot, {
                "id": "cb_s", "data": "donations_clan_search",
                "from": {"id": 1}, "message": {"chat": {"id": "u_reg"}, "message_id": 10},
            })
            assert bot._pending_input["u_reg"] == "awaiting_clan_donation_search"

            # Multi-match shows selection buttons
            await bot_handlers.handle_text_message(bot, {
                "text": "ukrainian", "from": {"id": 1}, "chat": {"id": "u_reg"},
            })
            assert "u_reg" not in bot._pending_input
            sent_kb = bot.send_message.await_args.kwargs["reply_markup"]
            flat_cbs = [btn["callback_data"] for row in sent_kb["inline_keyboard"] for btn in row]
            assert "clan_don_sel_mu_alpha" in flat_cbs
            assert "clan_don_sel_mu_beta" in flat_cbs

            # Selecting clan renders report with period toggles
            await bot_handlers.handle_callback_query(bot, {
                "id": "cb_sel", "data": "clan_don_sel_mu_alpha",
                "from": {"id": 1}, "message": {"chat": {"id": "u_reg"}, "message_id": 10},
            })
            sel_kb = bot.edit_message.await_args.kwargs["reply_markup"]
            toggle_cbs = [btn["callback_data"] for row in sel_kb["inline_keyboard"] for btn in row]
            assert "clan_don_p_mu_alpha_today" in toggle_cbs
            assert "clan_don_p_mu_alpha_week" in toggle_cbs
            assert "clan_don_p_mu_alpha_all" in toggle_cbs

            # Toggle to all-time shows 125g (100 real + 25 synthetic)
            await bot_handlers.handle_callback_query(bot, {
                "id": "cb_all", "data": "clan_don_p_mu_alpha_all",
                "from": {"id": 1}, "message": {"chat": {"id": "u_reg"}, "message_id": 10},
            })
            all_txt = bot.edit_message.await_args.args[2]
            assert "УВЕСЬ ЧАС" in all_txt
            assert "125g" in all_txt


@pytest.mark.anyio
async def test_sync_ingests_other_clans_and_isolates_own_mu_reports(tmp_path, monkeypatch, caplog):
    """Regression: donations from other clans (e.g., MONOLITH) MUST be ingested into SQLite
    while keeping our own MU's daily/weekly reports isolated to `self.mu_id`."""
    import logging
    import sys
    from pathlib import Path

    watcher_dir = str(Path(__file__).resolve().parent.parent / "warera_contract_watcher")
    if watcher_dir not in sys.path:
        sys.path.insert(0, watcher_dir)
    from watcher import write_shared_donations

    db = DonationDB(db_path=tmp_path / "donations_multi_clan.db")
    shared_file = tmp_path / "warera_country_donations.json"
    now_dt = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    # Ensure both tx land on 23.12.26 Kyiv time while keeping file fresh
    write_shared_donations(shared_file, "c_ua", [
        {"_id": "tx_ours", "transactionType": "donation", "buyerId": "u_ours", "sellerCountryId": "c_ua", "money": 30, "createdAt": now_dt.isoformat().replace("+00:00", "Z")},
        {"_id": "tx_mono", "transactionType": "donation", "buyerId": "u_mono", "sellerCountryId": "c_ua", "money": 75, "createdAt": now_dt.isoformat().replace("+00:00", "Z")},
    ])
    # Update file timestamp to be fresh without changing tx createdAt
    import json
    payload = json.loads(shared_file.read_text(encoding="utf-8"))
    payload["updated_at"] = now_iso
    shared_file.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv("WARERA_COUNTRY_DONATIONS_FILE", str(shared_file))

    client = MagicMock()
    client.close = AsyncMock()
    client.get_military_unit = AsyncMock(return_value={"members": ["u_ours"]})
    client.get_user_name = AsyncMock(side_effect=lambda uid, fallback="": {"u_ours": "OurGuy", "u_mono": "MonoGuy"}.get(uid, fallback))
    client.call_trpc = AsyncMock(side_effect=AssertionError("Should use fresh shared file"))

    svc = DonationMonitorService(db=db, client=client)
    with patch("donation_service.config.DONATION_COUNTRY_ID", "c_ua"), \
         patch("donation_service.config.DONATION_MU_ID", "mu_ours"):
        inserted = await svc.sync_transactions()
        assert inserted == 2

        # Own MU daily report MUST contain only OurGuy (30g), NOT MonoGuy (75g)
        own_daily = svc.build_daily_report(date(2026, 12, 23))
        assert "OurGuy" in own_daily and "30g" in own_daily
        assert "MonoGuy" not in own_daily and "75g" not in own_daily

        # Querying MONOLITH MUST return real 75g total + diagnostic log
        with caplog.at_level(logging.INFO, logger="WarEraDonationDB"):
            mono_report = svc.build_clan_report(
                {"mu_id": "mu_mono", "name": "MONOLITH", "tag": "MONO", "roster": {"u_mono": "MonoGuy", "u_mono_zero": "IdleMono"}},
                period="today",
                local_date=date(2026, 12, 23),
            )
        assert "MonoGuy" in mono_report and "75g" in mono_report
        assert "IdleMono" in mono_report and "0g" in mono_report
        assert any("roster_size=2 matched_tx_rows=1 matched_users=1" in r.message for r in caplog.records)
