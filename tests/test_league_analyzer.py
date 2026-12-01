from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from league_analyzer import LeagueAnalyzer, _extract_weekly_history, _is_today_pill_used
from template_loader import get_template


def test_extract_weekly_history_parses_last_and_prev_weeks():
    week_start = datetime(2026, 11, 30, 0, 0, 0, tzinfo=timezone.utc)
    history_rows = [
        {"day": "2026-11-22", "value": 15_919_042},
        {"day": "2026-11-23", "value": 910_466},
        {"day": "2026-11-28", "value": 26_976_418},
        {"day": "2026-11-29", "value": 29_465_999},
    ]

    last_wk, prev_wk, daily = _extract_weekly_history(history_rows, week_start)
    assert last_wk == 29_465_999
    assert prev_wk == 15_919_042
    assert len(daily) == 7
    assert daily[0] == 910_466


@pytest.mark.anyio
async def test_league_analyzer_enriches_rows_and_rewards():
    mock_client = MagicMock()

    async def fake_trpc(endpoint, payload=None):
        if endpoint == "league.getUserLeague":
            return {
                "yearWeek": "2026-49",
                "weekEndsAt": "2026-12-07T00:00:00.000Z",
                "league": {"levelAvg": 40, "multiplier": 1.44, "membersCount": 2, "groupIndex": 1830},
                "me": {"points": 3000, "rank": 2},
                "rows": [
                    {"user": "u1", "rank": 1, "points": 1_000_000, "isEligible": True},
                    {"user": "u2", "rank": 2, "points": 3000, "isEligible": True},
                ],
                "placeRewards": [
                    {"money": 216, "case1": 10, "case2": 2},
                    {"money": 151, "case1": 5, "case2": 1},
                ],
            }
        if endpoint in ("user.getUserById", "user.getUserLite"):
            uid = payload["userId"]
            return {
                "username": "Leader" if uid == "u1" else "Luc1fer",
                "leveling": {"level": 41 if uid == "u1" else 36, "prestige": 1},
                "skills": {
                    "health": {"currentBarValue": 140, "total": 160},
                    "hunger": {"currentBarValue": 6, "total": 8},
                },
                "buffs": {},
                "rankings": {"userDamages": {"value": 45_000_000}},
                "dates": {},
            }
        if endpoint == "rankingSnapshot.getHistory":
            uid = payload["entityId"]
            if uid == "u1":
                return [{"day": "2026-11-29", "value": 21_000_000}]
            return [{"day": "2026-11-29", "value": 7_000_000}]
        return {}

    mock_client.call_trpc = AsyncMock(side_effect=fake_trpc)
    mock_cache = {"consumables": {"case1": 4.0, "case2": 25.0}}

    with patch("league_analyzer.load_market_cheapest_cache", return_value=mock_cache):
        res = await LeagueAnalyzer(client=mock_client).get_user_league_intel(user_id="u2", force=True)

    assert res["status"] == "ok"
    assert res["year_week"] == "2026-49"
    assert len(res["rows"]) == 2
    leader = res["rows"][0]
    assert leader["username"] == "Leader"
    assert leader["last_week_damage"] == 21_000_000
    assert leader["last_week_avg_day"] == 3_000_000
    assert leader["gap_from_me"] == 997_000
    # 216 + 10*4 + 2*25 = 306.0
    assert leader["reward_total_coins"] == 306.0


def test_league_template_loads():
    html = get_template("league.html")
    assert "Калькулятор Ліги" in html
    assert "api/league" in html


def test_is_today_pill_used_respects_debuff_end_before_day_reset():
    # Day 2 ends at 2026-12-02T00:00:00Z (02:00 Kyiv time)
    day_end = datetime(2026, 12, 2, 0, 0, 0, tzinfo=timezone.utc)

    # Debuff ends at 10:00 UTC today -> player can still drink today's pill
    user_debuff_ends_today = {"buffs": {"debuffEndAt": "2026-12-01T10:00:00.000Z"}}
    assert _is_today_pill_used(user_debuff_ends_today, "COOLDOWN", day_end) == 0

    # Debuff ends at 02:00 UTC tomorrow -> player cannot drink today's pill before reset
    user_debuff_past_reset = {"buffs": {"debuffEndAt": "2026-12-02T02:00:00.000Z"}}
    assert _is_today_pill_used(user_debuff_past_reset, "COOLDOWN", day_end) == 1

    # Active buff today -> 1; Ready -> 0
    assert _is_today_pill_used({}, "ACTIVE", day_end) == 1
    assert _is_today_pill_used({}, "READY", day_end) == 0
