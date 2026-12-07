"""
WarEra Weekly League Analyzer.
Fetches a player's private Weekly League via `league.getUserLeague`,
enriches all 10 competitors with `user.getUserLite` (skills, HP, hunger, pill status, total damage)
and `rankingSnapshot.getHistory` (last week's exact damage & daily average, plus 2-weeks-ago total),
and calculates place reward values (Coins + Cases) and damage gaps.
"""

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from market_cache import load_market_cheapest_cache
from warera_client import get_warera_client
from combat_constants import extract_mastery_points

logger = logging.getLogger("WarEraLeagueAnalyzer")


def _parse_iso_utc(raw: Optional[str]) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception:
        return None


def _extract_pill_status(user_obj: Dict[str, Any], now_utc: datetime) -> Tuple[str, str]:
    buffs = user_obj.get("buffs") or {}
    buff_codes = buffs.get("buffCodes") or []
    debuff_codes = buffs.get("debuffCodes") or []
    buff_end = _parse_iso_utc(buffs.get("buffEndAt"))
    debuff_end = _parse_iso_utc(buffs.get("debuffEndAt"))

    if "cocain" in buff_codes or (buff_end and buff_end > now_utc and "cocain" not in debuff_codes):
        if buff_end and buff_end > now_utc:
            rem_h = (buff_end - now_utc).total_seconds() / 3600.0
            return "ACTIVE", f"💊 Активна ({rem_h:.1f}г)"
        return "ACTIVE", "💊 Активна"
    if "cocain" in debuff_codes or (debuff_end and debuff_end > now_utc):
        if debuff_end and debuff_end > now_utc:
            rem_h = (debuff_end - now_utc).total_seconds() / 3600.0
            return "COOLDOWN", f"⏳ Дебаф ({rem_h:.1f}г)"
        return "COOLDOWN", "⏳ Дебаф"
    return "READY", "⚪ Готовий"


def _is_today_pill_used(
    user_obj: Dict[str, Any],
    pill_status: str,
    current_day_end_utc: datetime,
) -> int:
    """
    Returns 1 if today's pill slot is already consumed, else 0.
    - ACTIVE: currently under pill buff today -> 1.
    - COOLDOWN: 1 only if debuff lasts past the end of the current game day (00:00 UTC / 02:00 Kyiv),
      meaning the player cannot take another pill today. If debuff ends earlier today, it's from
      yesterday's pill and today's pill is still available -> 0.
    - READY: no buff/debuff -> 0.
    """
    if pill_status == "ACTIVE":
        return 1
    if pill_status == "COOLDOWN":
        buffs = user_obj.get("buffs") or {}
        debuff_end = _parse_iso_utc(buffs.get("debuffEndAt"))
        if debuff_end is not None and debuff_end < current_day_end_utc:
            return 0
        return 1
    return 0


def _format_last_seen(last_conn_raw: Optional[str], now_utc: datetime) -> Tuple[str, float]:
    dt = _parse_iso_utc(last_conn_raw)
    if not dt:
        return "—", 999.0
    hours = max(0.0, (now_utc - dt).total_seconds() / 3600.0)
    if hours < 1.0:
        mins = max(1, int(hours * 60))
        return f"{mins} хв тому", hours
    if hours < 24.0:
        return f"{int(hours)} год тому", hours
    days = int(hours // 24)
    return f"{days} д тому", hours


def _extract_weekly_history(
    history_rows: Any,
    week_start_utc: datetime,
) -> Tuple[float, float, List[float]]:
    """
    Extracts (last_week_damage, prev_week_damage, last_week_daily_deltas)
    from `rankingSnapshot.getHistory` (`weeklyUserDamages`, `30d`).
    """
    if not isinstance(history_rows, list) or not history_rows:
        return 0.0, 0.0, []

    by_day: Dict[str, float] = {}
    for item in history_rows:
        if isinstance(item, dict) and item.get("day"):
            try:
                by_day[str(item["day"])] = float(item.get("value") or 0.0)
            except (TypeError, ValueError):
                pass

    last_week_days = [(week_start_utc - timedelta(days=offset)).strftime("%Y-%m-%d") for offset in range(7, 0, -1)]
    prev_week_days = [(week_start_utc - timedelta(days=offset)).strftime("%Y-%m-%d") for offset in range(14, 7, -1)]

    # Last week's cumulative total is the latest available day in last_week_days (typically Sunday)
    last_week_total = 0.0
    for d in reversed(last_week_days):
        if d in by_day:
            last_week_total = by_day[d]
            break

    prev_week_total = 0.0
    for d in reversed(prev_week_days):
        if d in by_day:
            prev_week_total = by_day[d]
            break

    # Daily deltas for last week (Mon..Sun)
    daily_deltas: List[float] = []
    prev_cum = 0.0
    for d in last_week_days:
        if d in by_day:
            val = by_day[d]
            daily_deltas.append(max(0.0, val - prev_cum))
            prev_cum = max(prev_cum, val)
        else:
            daily_deltas.append(0.0)

    return round(last_week_total, 0), round(prev_week_total, 0), [round(x, 0) for x in daily_deltas]


class LeagueAnalyzer:
    """Analyzes a fighter's Weekly League and competitor weekly damage history."""

    CACHE_TTL_SECONDS = 60.0

    def __init__(self, client=None):
        self.client = client or get_warera_client()
        self._cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}

    async def get_user_league_intel(
        self,
        user_id: Optional[str] = None,
        username: Optional[str] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        # Resolve user_id via clan_analyzer if only username (or neither) was provided
        if not user_id:
            from clan_analyzer import WarEraClanAnalyzer

            clan_data = await WarEraClanAnalyzer(client=self.client).analyze_clan()
            members = clan_data.get("members") or []
            if username:
                for m in members:
                    if (m.get("username") or "").lower() == username.lower():
                        user_id = m.get("user_id") or m.get("id")
                        break
            if not user_id and members:
                user_id = members[0].get("user_id") or members[0].get("id")

        if not user_id:
            return {"status": "error", "message": "Не вдалося визначити userId бійця"}

        now_ts = time.time()
        if not force and user_id in self._cache:
            cached_ts, cached_payload = self._cache[user_id]
            if (now_ts - cached_ts) < self.CACHE_TTL_SECONDS:
                return cached_payload

        league_raw = None
        for attempt in range(3):
            league_raw = await self.client.call_trpc("league.getUserLeague", {"userId": user_id})
            if isinstance(league_raw, dict) and league_raw.get("rows"):
                break
            if attempt < 2:
                await asyncio.sleep(0.45)

        if league_raw is None:
            return {"status": "error", "message": "API гри тимчасово перевантажене — оновіть через 2–3 секунди"}
        if not isinstance(league_raw, dict) or not league_raw.get("rows"):
            return {"status": "error", "message": "Ліга ще не сформована для цього бійця"}

        now_utc = datetime.now(timezone.utc)
        week_ends_dt = _parse_iso_utc(league_raw.get("weekEndsAt"))
        if not week_ends_dt:
            # Fallback to next Monday 00:00 UTC
            days_until_mon = (7 - now_utc.weekday()) % 7 or 7
            week_ends_dt = (now_utc + timedelta(days=days_until_mon)).replace(hour=0, minute=0, second=0, microsecond=0)

        week_start_dt = week_ends_dt - timedelta(days=7)
        elapsed_hours = max(1.0, min(168.0, (now_utc - week_start_dt).total_seconds() / 3600.0))
        remaining_hours = max(0.0, (week_ends_dt - now_utc).total_seconds() / 3600.0)

        rows_raw = league_raw.get("rows") or []
        place_rewards = league_raw.get("placeRewards") or []

        # Live case prices for ROI calculation
        market_cache = load_market_cheapest_cache()
        consumables = market_cache.get("consumables") or {}
        case1_price = float(consumables.get("case1", 3.89) or 3.89)
        case2_price = float(consumables.get("case2", 27.19) or 27.19)

        async def _fetch_competitor(uid: str, sem: asyncio.Semaphore):
            async with sem:
                u_res = None
                for attempt, delay in enumerate((0.35, 0.8, 1.2)):
                    u_res = await self.client.call_trpc("user.getUserById", {"userId": uid})
                    if isinstance(u_res, dict) and u_res.get("username"):
                        break
                    await asyncio.sleep(delay)
                if not (isinstance(u_res, dict) and u_res.get("username")):
                    u_res = await self.client.call_trpc("user.getUserLite", {"userId": uid})

                h_res = None
                for attempt, delay in enumerate((0.3, 0.7)):
                    h_res = await self.client.call_trpc(
                        "rankingSnapshot.getHistory",
                        {"entityId": uid, "rankingType": "weeklyUserDamages", "range": "30d"},
                    )
                    if isinstance(h_res, list):
                        break
                    await asyncio.sleep(delay)

                if not isinstance(u_res, dict):
                    logger.warning(f"LeagueAnalyzer: failed to fetch user profile for {uid}")
                return uid, (u_res if isinstance(u_res, dict) else {}), (h_res if isinstance(h_res, list) else [])

        comp_sem = asyncio.Semaphore(2)
        competitor_results = await asyncio.gather(
            *[_fetch_competitor(str(r.get("user")), comp_sem) for r in rows_raw if r.get("user")],
            return_exceptions=True,
        )
        comp_map: Dict[str, Tuple[Dict[str, Any], List[Any]]] = {}
        for item in competitor_results:
            if isinstance(item, tuple):
                comp_map[item[0]] = (item[1], item[2])

        me_points = float((league_raw.get("me") or {}).get("points") or 0.0)
        me_rank = int((league_raw.get("me") or {}).get("rank") or 0)
        me_username = username or "Боєць"

        enriched_rows: List[Dict[str, Any]] = []
        for idx, r in enumerate(rows_raw):
            uid = str(r.get("user") or "")
            rank = int(r.get("rank") or (idx + 1))
            points = float(r.get("points") or 0.0)
            is_me = uid == user_id
            u_obj, h_list = comp_map.get(uid, ({}, []))

            uname = u_obj.get("username") or f"Player_{uid[:6]}"
            if is_me:
                me_username = uname

            skills = u_obj.get("skills") or {}
            level = int((u_obj.get("leveling") or {}).get("level") or u_obj.get("level") or 0)
            mastery_points = extract_mastery_points(u_obj)
            prestige = mastery_points
            health_curr = round(float((skills.get("health") or {}).get("currentBarValue") or 0.0), 0)
            health_max = round(float((skills.get("health") or {}).get("total") or 100.0), 0)
            hunger_curr = round(float((skills.get("hunger") or {}).get("currentBarValue") or 0.0), 1)
            hunger_max = round(float((skills.get("hunger") or {}).get("total") or 4.0), 1)
            total_damage = float((u_obj.get("rankings") or {}).get("userDamages", {}).get("value") or (u_obj.get("stats") or {}).get("damagesCount") or 0.0)

            pill_status, pill_label = _extract_pill_status(u_obj, now_utc)
            last_seen_label, hours_offline = _format_last_seen((u_obj.get("dates") or {}).get("lastConnectionAt"), now_utc)
            last_week_dmg, prev_week_dmg, last_week_daily = _extract_weekly_history(h_list, week_start_dt)

            last_week_avg_day = round(last_week_dmg / 7.0, 0) if last_week_dmg > 0 else 0.0
            days_completed = int(elapsed_hours // 24.0)
            current_day_end_utc = week_start_dt + timedelta(days=days_completed + 1)
            today_pill_used = _is_today_pill_used(u_obj, pill_status, current_day_end_utc)
            pills_used = max(1, days_completed + today_pill_used) if points > 0 else 0
            pace_7d = round((points / pills_used) * 7.0, 0) if points > 0 and pills_used > 0 else 0.0

            reward_raw = place_rewards[rank - 1] if 0 <= (rank - 1) < len(place_rewards) else None
            reward_money = float((reward_raw or {}).get("money") or 0.0)
            reward_case1 = int((reward_raw or {}).get("case1") or 0)
            reward_case2 = int((reward_raw or {}).get("case2") or 0)
            reward_total_coins = round(reward_money + reward_case1 * case1_price + reward_case2 * case2_price, 1)

            enriched_rows.append({
                "rank": rank,
                "user_id": uid,
                "username": uname,
                "avatar_url": u_obj.get("avatarUrl") or "",
                "level": level,
                "prestige": prestige,
                "mastery_points": mastery_points,
                "points": round(points, 0),
                "is_me": is_me,
                "is_eligible": bool(r.get("isEligible", points > 0)),
                "gap_from_me": round(max(0.0, points - me_points), 0),
                "last_week_damage": last_week_dmg,
                "last_week_avg_day": last_week_avg_day,
                "prev_week_damage": prev_week_dmg,
                "last_week_daily": last_week_daily,
                "pace_7d": pace_7d,
                "total_damage": round(total_damage, 0),
                "pill_status": pill_status,
                "pill_label": pill_label,
                "health_curr": health_curr,
                "health_max": health_max,
                "hunger_curr": hunger_curr,
                "hunger_max": hunger_max,
                "last_seen_label": last_seen_label,
                "hours_offline": round(hours_offline, 1),
                "reward_money": reward_money,
                "reward_case1": reward_case1,
                "reward_case2": reward_case2,
                "reward_total_coins": reward_total_coins,
            })

        enriched_rows.sort(key=lambda x: x["rank"])
        league_meta = league_raw.get("league") or {}

        payload = {
            "status": "ok",
            "year_week": league_raw.get("yearWeek") or "",
            "week_ends_at": league_raw.get("weekEndsAt") or "",
            "elapsed_hours": round(elapsed_hours, 1),
            "remaining_hours": round(remaining_hours, 1),
            "league": {
                "level_avg": league_meta.get("levelAvg", 0),
                "rating_avg": league_meta.get("ratingAvg", 0),
                "multiplier": round(float(league_meta.get("multiplier") or 1.0), 2),
                "members_count": league_meta.get("membersCount", len(enriched_rows)),
                "group_index": league_meta.get("groupIndex", 0),
            },
            "me": {
                "user_id": user_id,
                "username": me_username,
                "rank": me_rank,
                "points": round(me_points, 0),
            },
            "case1_price": round(case1_price, 2),
            "case2_price": round(case2_price, 2),
            "rows": enriched_rows,
            "updated_at": now_utc.strftime("%H:%M:%S"),
        }
        # Only cache if all competitor profiles were successfully enriched
        if enriched_rows and all(not r["username"].startswith("Player_") for r in enriched_rows):
            self._cache[user_id] = (now_ts, payload)
        return payload


_shared_league_analyzer: Optional[LeagueAnalyzer] = None


def get_shared_league_analyzer() -> LeagueAnalyzer:
    global _shared_league_analyzer
    if _shared_league_analyzer is None:
        _shared_league_analyzer = LeagueAnalyzer()
    return _shared_league_analyzer
