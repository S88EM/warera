"""Offline unit tests for WarEra Contract Watcher cursor pagination & backfill."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from unittest.mock import MagicMock

WATCHER_DIR = str(Path(__file__).resolve().parent.parent / "warera_contract_watcher")
if WATCHER_DIR not in sys.path:
    sys.path.insert(0, WATCHER_DIR)

import watcher


def _make_resp(status_code: int, items=None, next_cursor=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = ""
    resp.json.return_value = {
        "result": {
            "data": {
                "json": {
                    "items": items or [],
                    "nextCursor": next_cursor,
                }
            }
        }
    }
    return resp


def test_watcher_paginates_back_to_kyiv_midnight_and_deduplicates(tmp_path):
    # 2026-12-22 10:00 Kyiv (UTC+2) = 08:00 UTC
    # Today 00:00 Kyiv = 2026-12-21 22:00 UTC
    now_utc = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)
    out = tmp_path / "donations.json"

    page1 = [
        {"_id": "tx_0930", "createdAt": "2026-12-22T07:30:00Z", "money": 10},
        {"_id": "tx_dup", "createdAt": "2026-12-22T06:00:00Z", "money": 5},
    ]
    page2 = [
        {"_id": "tx_dup", "createdAt": "2026-12-22T06:00:00Z", "money": 5},
        {"_id": "tx_0703", "createdAt": "2026-12-22T05:03:00Z", "money": 20},
    ]
    page3 = [
        {"_id": "tx_prev_day", "createdAt": "2026-12-21T21:59:00Z", "money": 15},
    ]
    page4_should_not_fetch = [
        {"_id": "tx_ancient", "createdAt": "2026-12-19T12:00:00Z", "money": 99},
    ]

    client = MagicMock()
    client.get.side_effect = [
        _make_resp(200, page1, next_cursor="c2"),
        _make_resp(200, page2, next_cursor="c3"),
        _make_resp(200, page3, next_cursor="c4"),
        _make_resp(200, page4_should_not_fetch, next_cursor=None),
    ]

    count = watcher.poll_donations_once(
        client,
        "https://api3.warera.io/trpc/transaction.getPaginatedTransactions",
        "c_ua",
        out,
        now_utc=now_utc,
        page_delay_sec=0.0,
    )
    assert client.get.call_count == 3  # stopped right after crossing 00:00 Kyiv
    saved = json.loads(out.read_text(encoding="utf-8"))
    ids = [it["_id"] for it in saved["items"]]
    assert ids == ["tx_0930", "tx_dup", "tx_0703", "tx_prev_day"]
    assert count == 4
    assert saved["backfill_date"] == "2026-12-22"
    assert saved["backfill_complete"] is True


def test_watcher_incremental_stop_on_known_id(tmp_path):
    now_utc = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    out = tmp_path / "donations.json"
    watcher.write_shared_donations(
        out,
        "c_ua",
        [{"_id": "tx_known", "createdAt": "2026-12-22T07:00:00Z", "money": 10}],
        backfill_date="2026-12-22",
        backfill_complete=True,
    )

    client = MagicMock()
    client.get.side_effect = [
        _make_resp(
            200,
            [
                {"_id": "tx_new", "createdAt": "2026-12-22T09:50:00Z", "money": 25},
                {"_id": "tx_known", "createdAt": "2026-12-22T07:00:00Z", "money": 10},
            ],
            next_cursor="c2",
        ),
    ]

    count = watcher.poll_donations_once(
        client,
        "https://api3.warera.io/trpc/transaction.getPaginatedTransactions",
        "c_ua",
        out,
        now_utc=now_utc,
        page_delay_sec=0.0,
    )
    assert client.get.call_count == 1
    assert count == 2
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert [it["_id"] for it in saved["items"]] == ["tx_new", "tx_known"]
    assert saved["backfill_complete"] is True


def test_watcher_max_pages_guard_and_error_preserves_existing_file(tmp_path):
    now_utc = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    out = tmp_path / "donations.json"

    # 1. Safety cap stops after max_pages and marks backfill_complete=False
    client = MagicMock()
    client.get.side_effect = [
        _make_resp(200, [{"_id": f"tx_{i}", "createdAt": "2026-12-22T09:00:00Z", "money": 1}], next_cursor=f"c{i+1}")
        for i in range(5)
    ]
    count = watcher.poll_donations_once(
        client,
        "https://api3.warera.io/trpc/transaction.getPaginatedTransactions",
        "c_ua",
        out,
        max_pages=2,
        now_utc=now_utc,
        page_delay_sec=0.0,
    )
    assert client.get.call_count == 2
    assert count == 2
    saved_before = out.read_text(encoding="utf-8")
    parsed = json.loads(saved_before)
    assert parsed["backfill_complete"] is False

    # 2. HTTP 429 on page 2 MUST NOT overwrite existing file with truncated page 1
    for err_code in (429, 401):
        client2 = MagicMock()
        client2.get.side_effect = [
            _make_resp(200, [{"_id": "tx_partial", "createdAt": "2026-12-22T09:30:00Z", "money": 5}], next_cursor="c2"),
            _make_resp(err_code),
        ]
        res = watcher.poll_donations_once(
            client2,
            "https://api3.warera.io/trpc/transaction.getPaginatedTransactions",
            "c_ua",
            out,
            now_utc=now_utc,
            page_delay_sec=0.0,
        )
        assert res == 0
        assert out.read_text(encoding="utf-8") == saved_before


def test_watcher_backfill_since_monday_and_8day_retention(tmp_path):
    """One-time backfill with `since_utc` crosses today's midnight all the way back to Monday 00:00 Kyiv
    (2026-12-20T22:00:00Z), and default 8-day retention keeps those items on subsequent normal polls."""
    now_utc = datetime(2026, 12, 23, 19, 30, tzinfo=timezone.utc)
    monday_start_utc = datetime(2026, 12, 20, 22, 0, tzinfo=timezone.utc)
    out = tmp_path / "donations.json"

    # Pre-seed a newer Wed tx to confirm backfill does NOT early-stop on known IDs
    watcher.write_shared_donations(
        out,
        "c_ua",
        [{"_id": "tx_wed_known", "createdAt": "2026-12-23T10:00:00Z", "money": 10}],
        backfill_date="2026-12-23",
        backfill_complete=True,
    )

    client = MagicMock()
    client.get.side_effect = [
        _make_resp(
            200,
            [
                {"_id": "tx_wed_known", "createdAt": "2026-12-23T10:00:00Z", "money": 10},
                {"_id": "tx_tue", "createdAt": "2026-12-22T12:00:00Z", "money": 20},
            ],
            next_cursor="c2",
        ),
        _make_resp(
            200,
            [
                {"_id": "tx_mon", "createdAt": "2026-12-21T08:00:00Z", "money": 50},
                {"_id": "tx_sun_old", "createdAt": "2026-12-20T21:55:00Z", "money": 99},
            ],
            next_cursor="c3",
        ),
    ]

    count = watcher.poll_donations_once(
        client,
        "https://api3.warera.io/trpc/transaction.getPaginatedTransactions",
        "c_ua",
        out,
        max_pages=10,
        page_delay_sec=0.0,
        since_utc=monday_start_utc,
        now_utc=now_utc,
    )
    assert client.get.call_count == 2
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert [it["_id"] for it in saved["items"]] == ["tx_wed_known", "tx_tue", "tx_mon", "tx_sun_old"]
    assert count == 4

    # Subsequent normal poll with default 8-day (192h) retention MUST retain tx_mon & tx_tue
    client_inc = MagicMock()
    client_inc.get.side_effect = [
        _make_resp(
            200,
            [
                {"_id": "tx_wed_new", "createdAt": "2026-12-23T19:00:00Z", "money": 5},
                {"_id": "tx_wed_known", "createdAt": "2026-12-23T10:00:00Z", "money": 10},
            ],
            next_cursor="c2",
        ),
    ]
    count_after = watcher.poll_donations_once(
        client_inc,
        "https://api3.warera.io/trpc/transaction.getPaginatedTransactions",
        "c_ua",
        out,
        now_utc=now_utc,
        page_delay_sec=0.0,
    )
    assert count_after == 5
    saved_after = json.loads(out.read_text(encoding="utf-8"))
    assert [it["_id"] for it in saved_after["items"]] == ["tx_wed_new", "tx_wed_known", "tx_tue", "tx_mon", "tx_sun_old"]
