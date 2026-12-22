"""
WarEra Battle Sniper Background Worker
Continuously monitors active battles for the 15-20 min Sniper Window (when round drop data is accurate and settled).
Sends push notifications to all subscribed users via Telegram Bot without colliding with market gear monitoring.
"""

import asyncio
from datetime import datetime, timezone, timedelta
import json
import logging
import os
from pathlib import Path
import time
from typing import Optional, Set, Dict, Any, List
import httpx

import config
from battle_analyzer import get_shared_battle_analyzer, WarEraBattleAnalyzer
from data_manager import get_data_file
from equipment_data import resolve_drop_icon_url
from subscribers_db import SubscribersDB, get_shared_subscribers_db
from telegram_base import TelegramSender, escape_html, format_int

try:
    from zoneinfo import ZoneInfo
    _KYIV_TZ = ZoneInfo("Europe/Kyiv")
except Exception:
    _KYIV_TZ = timezone(timedelta(hours=2))

logger = logging.getLogger("WarEraBattleSniperWorker")


def _now_kyiv() -> datetime:
    return datetime.now(_KYIV_TZ)


class BattleSniperWorker:
    def __init__(self, check_interval: int = 50, dedup_path: Optional[str] = None):
        self.check_interval = check_interval
        self.is_running = False
        self.is_paused = False
        self.subscribers_db = get_shared_subscribers_db()
        self.analyzer = get_shared_battle_analyzer()
        self.max_damage = getattr(config, "SNIPER_MAX_DAMAGE", 75000)

        # Persistent dedup ledger to avoid duplicate alerts across restarts
        self._dedup_path = Path(dedup_path) if dedup_path else get_data_file("battle_sniper_dedup.json")
        self._dedup_ttl_seconds = 36 * 3600
        self.alerted_user_rounds: Set[str] = set()
        self.alerted_user_contracts: Set[str] = set()
        self.alerted_group_bounties: Set[str] = set()
        self.alerted_user_auctions: Set[str] = set()
        self.alerted_won_contracts: Set[str] = set()
        self.alerted_tier_drops: Set[str] = set()
        self._missing_battle_cycles: Dict[str, int] = {}
        self.base_tick_seconds: int = 10
        self.tick_count: int = 0
        self.contract_scheduler_state: str = "OFF"
        self.priority_orders: List[Dict[str, Any]] = []
        self._country_orders: Optional[List[Dict[str, Any]]] = None
        self._saw_shared_active_contract: bool = False
        self._last_pill_check_hour: Optional[str] = None
        self.cycle_count = 0
        self.total_alerts_sent = 0
        self.last_check_time: Optional[str] = None
        self._http_client: Optional[httpx.AsyncClient] = None
        self._tg_sender: Optional[TelegramSender] = None
        self._load_dedup_state()

    def _load_dedup_state(self) -> None:
        if not self._dedup_path.exists():
            return
        try:
            data = json.loads(self._dedup_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            self._last_pill_check_hour = data.get("last_pill_check_hour")
            for attr in (
                "alerted_user_rounds",
                "alerted_user_contracts",
                "alerted_group_bounties",
                "alerted_user_auctions",
                "alerted_won_contracts",
                "alerted_tier_drops",
            ):
                vals = data.get(attr, [])
                if isinstance(vals, list):
                    setattr(self, attr, {str(v) for v in vals if v})
        except Exception as e:
            logger.debug(f"Failed to load sniper dedup state: {e}")

    def _save_dedup_state(self) -> None:
        try:
            self._dedup_path.parent.mkdir(parents=True, exist_ok=True)
            # Bound each set to avoid unbounded JSON growth
            def _trim(items: Set[str], limit: int = 500) -> List[str]:
                lst = sorted(items)
                return lst[-limit:] if len(lst) > limit else lst

            payload = {
                "updated_at": time.time(),
                "last_pill_check_hour": self._last_pill_check_hour,
                "alerted_user_rounds": _trim(self.alerted_user_rounds),
                "alerted_user_contracts": _trim(self.alerted_user_contracts),
                "alerted_group_bounties": _trim(self.alerted_group_bounties),
                "alerted_user_auctions": _trim(self.alerted_user_auctions),
                "alerted_won_contracts": _trim(self.alerted_won_contracts),
                "alerted_tier_drops": _trim(self.alerted_tier_drops),
            }
            tmp_path = self._dedup_path.with_name(f".{self._dedup_path.name}.{os.getpid()}.tmp")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self._dedup_path)
        except Exception as e:
            logger.debug(f"Failed to save sniper dedup state: {e}")

    async def get_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=15.0)
        return self._http_client

    async def close(self):
        if self._tg_sender:
            await self._tg_sender.close()
        if self._http_client and not self._http_client.is_closed:
            await self._http_client.aclose()
        await self.analyzer.close()

    def format_dmg(self, val: Optional[int]) -> str:
        return format_int(val)

    @staticmethod
    def build_drop_icon_preview(tier: str, item_code: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Builds Telegram Bot API 7.0+ link_preview_options for a compact item/case icon."""
        icon_url = resolve_drop_icon_url(tier, item_code)
        if not icon_url:
            return None
        return {
            "is_disabled": False,
            "url": icon_url,
            "prefer_small_media": True,
            "show_above_text": False,
        }

    async def send_telegram_alert(
        self,
        chat_id: str,
        text: str,
        battle_url: str,
        btn_text: str = "⚔️ Відкрити битву на WarEra ↗",
        reply_markup: Optional[Dict[str, Any]] = None,
        message_thread_id: Optional[int] = None,
        link_preview_options: Optional[Dict[str, Any]] = None,
    ):
        if not str(chat_id).startswith("-") and self.subscribers_db.is_in_quiet_hours(str(chat_id)):
            logger.debug(f"Skipping DM alert to {chat_id} due to quiet hours (22:00-10:00)")
            return
        token = config.TELEGRAM_SNIPER_BOT_TOKEN or config.TELEGRAM_BOT_TOKEN
        if not token:
            return
        if reply_markup is None:
            reply_markup = {
                "inline_keyboard": [
                    [{"text": btn_text, "url": battle_url}]
                ]
            }
        if self._tg_sender is None or self._tg_sender.token != token:
            self._tg_sender = TelegramSender(token=token, timeout=15.0)
        if self._http_client is not None and self._tg_sender._http_client is None:
            self._tg_sender._http_client = self._http_client
        msg_id = await self._tg_sender.send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=reply_markup,
            message_thread_id=message_thread_id,
            parse_mode="HTML",
            disable_web_page_preview=False,
            link_preview_options=link_preview_options,
        )
        if msg_id is not None:
            self.total_alerts_sent += 1

    async def _maybe_send_group_ping(
        self,
        cid: str,
        event_type: str,
        text: str,
        battle_url: str,
        btn_text: str = "⚔️ Відкрити битву на WarEra ↗",
        link_preview_options: Optional[Dict[str, Any]] = None,
    ):
        """Sends a duplicate alert with user ping to the configured group chat/topic if enabled."""
        try:
            gs = self.subscribers_db.get_user_group_settings(cid)
            if not gs.get("enabled") or not gs.get("group_chat_id"):
                return
            default_ev = False if event_type in ("t5", "t6") else True
            if not gs.get("events", {}).get(event_type, default_ev):
                return
            ping = self.subscribers_db.format_user_ping(cid)
            group_text = f"🔔 {ping}\n\n{text}"
            await self.send_telegram_alert(
                gs["group_chat_id"],
                group_text,
                battle_url,
                btn_text=btn_text,
                message_thread_id=gs.get("topic_id"),
                link_preview_options=link_preview_options,
            )
        except Exception as e:
            logger.error(f"Failed to send group ping for {cid}: {e}")

    async def _get_clan_report(self) -> Optional[Dict[str, Any]]:
        """Fetches full clan report from clan_analyzer (with 5-min fresh & stale cache fallback)."""
        cached = None
        try:
            from clan_analyzer import WarEraClanAnalyzer, _CLAN_CACHE, _CLAN_CACHE_TIME
            cached = _CLAN_CACHE.get("default")
            cached_t = _CLAN_CACHE_TIME.get("default", 0)
            if cached and (time.time() - cached_t) < 300:
                return cached
            analyzer = WarEraClanAnalyzer()
            try:
                return await analyzer.analyze_clan()
            finally:
                await analyzer.close()
        except Exception as e:
            logger.debug(f"Could not fetch clan report: {e}")
            return cached if isinstance(cached, dict) else None

    async def _get_clan_potential_damage(self) -> Optional[int]:
        """Fetches current possible clan damage from clan_analyzer (with fresh & stale cache fallback)."""
        report = await self._get_clan_report()
        if isinstance(report, dict):
            val = report.get("summary", {}).get("clan_pill_available_salvo")
            return int(val) if val is not None else None
        return None

    @staticmethod
    def compute_salvo_breakdown_for_horizon(
        clan_report: Optional[Dict[str, Any]],
        horizon_minutes: Optional[float],
        now_utc: Optional[Any] = None,
        full_battle: bool = False,
    ) -> Optional[Dict[str, int]]:
        """Estimates WAR-only clan damage within `horizon_minutes` (or until 02:00 reset when full_battle=True), split into active-pill vs if-drink."""
        if not isinstance(clan_report, dict) or (not full_battle and horizon_minutes is None):
            return None
        members = clan_report.get("members")
        if not isinstance(members, list):
            return None
        from datetime import datetime, timedelta, timezone
        now = now_utc or datetime.now(timezone.utc)
        horizon_h = max(0.0, float(horizon_minutes) / 60.0) if horizon_minutes is not None else 0.0
        round_end = now + timedelta(hours=horizon_h)
        active_instant_total = 0
        active_regen_total = 0
        if_drink_total = 0

        for m in members:
            if not isinstance(m, dict) or m.get("build_type") != "WAR":
                continue
            status = m.get("pill_status")
            if status == "ACTIVE":
                instant = float(m.get("pill_instant_fish_dmg", 0) or 0)
                regen = float(m.get("pill_regen_fish_dmg", 0) or 0)
                active_instant_total += round(instant)
                if full_battle:
                    active_regen_total += round(regen)
                else:
                    rem_h = float(m.get("pill_remaining_hours", 0) or 0)
                    frac = min(1.0, horizon_h / rem_h) if rem_h > 0 else 0.0
                    active_regen_total += round(regen * frac)
            elif status == "READY":
                instant = float(m.get("pill_instant_fish_dmg", 0) or 0)
                regen = float(m.get("pill_regen_fish_dmg", 0) or 0)
                frac = 1.0 if full_battle else min(1.0, horizon_h / 7.5)
                if_drink_total += round(instant + regen * frac)
            elif status == "COOLDOWN":
                if full_battle:
                    if m.get("can_drink_before_reset"):
                        full_pill = m.get("pill_fish_dmg")
                        if full_pill is None:
                            full_pill = float(m.get("start_salvo_dmg", 0) or 0) + float(m.get("regen_salvo_dmg", 0) or 0)
                        if_drink_total += round(float(full_pill or 0))
                    continue
                debuff_end_at = m.get("debuff_end_at")
                if not debuff_end_at:
                    continue
                try:
                    deb_dt = datetime.fromisoformat(str(debuff_end_at).replace("Z", "+00:00"))
                    if deb_dt.tzinfo is None:
                        deb_dt = deb_dt.replace(tzinfo=timezone.utc)
                    if deb_dt <= round_end:
                        wait_h = max(0.0, (deb_dt - now).total_seconds() / 3600.0)
                        avail_h = max(0.0, horizon_h - wait_h)
                        start_dmg = float(m.get("start_salvo_dmg", 0) or 0)
                        regen_dmg = float(m.get("regen_salvo_dmg", 0) or 0)
                        if_drink_total += round(start_dmg + regen_dmg * min(1.0, avail_h / 7.5))
                except Exception:
                    continue

        active_total = active_instant_total + active_regen_total
        return {
            "active_instant": active_instant_total,
            "active_regen": active_regen_total,
            "active": active_total,
            "if_drink": if_drink_total,
            "total": active_total + if_drink_total,
        }

    @staticmethod
    def compute_salvo_for_horizon(
        clan_report: Optional[Dict[str, Any]],
        horizon_minutes: Optional[float],
        now_utc: Optional[Any] = None,
    ) -> Optional[int]:
        """Estimates WAR-only clan damage achievable within `horizon_minutes` (until round end)."""
        bd = BattleSniperWorker.compute_salvo_breakdown_for_horizon(
            clan_report, horizon_minutes, now_utc=now_utc
        )
        return bd["total"] if bd is not None else None

    async def _check_pill_regen_overflow(self):
        """Hourly check at XX:55 (Europe/Kyiv) for HP and Hunger regen overflow under active pill (no debuff)."""
        now = _now_kyiv()
        if now.minute < 55:
            return
        hour_key = now.strftime("%Y-%m-%d_%H")
        if self._last_pill_check_hour == hour_key:
            return
        self._last_pill_check_hour = hour_key
        self._save_dedup_state()

        subs = self.subscribers_db.get_pill_regen_subscribers()
        if not subs:
            return

        try:
            from clan_analyzer import WarEraClanAnalyzer
            analyzer = WarEraClanAnalyzer()
            try:
                res = await analyzer.analyze_clan()
            finally:
                await analyzer.close()
        except Exception as e:
            logger.error(f"Pill regen check failed to fetch clan data: {e}")
            return

        members = res.get("members", [])
        by_name = {str(m.get("username", "")).strip().lower(): m for m in members if m.get("username")}

        for sub in subs:
            cid = sub["chat_id"]
            fname = sub["fighter_username"].strip().lower()
            m = by_name.get(fname)
            if not m:
                continue
            if m.get("pill_status") != "ACTIVE" or float(m.get("debuff_pct", 0.0) or 0.0) > 0.0:
                continue

            hp_curr = float(m.get("health_curr", 0) or 0)
            hp_max = float(m.get("health_max", 0) or 0)
            hp_regen = round(float(m.get("health_regen") or (hp_max * 0.1)), 1)
            hp_lost = round(max(0.0, hp_curr + hp_regen - hp_max), 1)

            hg_curr = float(m.get("hunger_curr", 0) or 0)
            hg_max = float(m.get("hunger_max", 0) or 0)
            hg_regen = round(float(m.get("hunger_regen") or (hg_max * 0.1)), 1)
            hg_lost = round(max(0.0, hg_curr + hg_regen - hg_max), 1)

            if hp_lost <= 0 and hg_lost <= 0:
                continue

            parts = [
                f"💊 <b>РЕГЕН ПІД ПІГУЛКОЮ • {escape_html(m.get('username'))}</b>",
                "<blockquote>",
            ]
            if hp_lost > 0:
                parts.append(
                    f"❤️ HP: <code>{hp_curr:g}/{hp_max:g}</code> (+<code>{hp_regen:g}</code>/год) • втрата <code>{hp_lost:g}</code>"
                )
            if hg_lost > 0:
                parts.append(
                    f"🥪 Ситість: <code>{hg_curr:g}/{hg_max:g}</code> (+<code>{hg_regen:g}</code>/год) • втрата <code>{hg_lost:g}</code>"
                )
            parts.append("Злийте реген до XX:00, щоб не втратити ресурс.")
            parts.append("</blockquote>")
            msg = "\n".join(parts)

            try:
                await self.send_telegram_alert(cid, msg, "https://app.warera.io/battles")
                await asyncio.sleep(0.05)
            except Exception as e:
                logger.error(f"Failed to send pill regen alert to {cid}: {e}")

    def build_contract_alert_message(
        self,
        contract: Dict[str, Any],
        is_focused: bool = False,
        focused_side: str = "all",
        order_color_label: Optional[str] = None,
    ) -> str:
        reg = escape_html(contract.get("region", "Невідомий регіон"))
        btype = "Війна" if contract.get("type") == "war" else "Повстання"
        side_label = "Атака" if contract.get("side") == "attacker" else "Оборона"
        country = f"{contract.get('flag', '🏳️')} {escape_html(contract.get('country', 'Unknown'))}"
        rate = contract.get("ratePer1k", 0.0)
        pool = contract.get("pool", 0.0)
        r_num = contract.get("roundNumber", 1)
        eta = contract.get("etaMinutes", 0)
        pool_formatted = format_int(int(round(float(pool or 0))))

        source_tag = "🎯 Свій фокус" if is_focused else (
            f"🗺 Ордер країни ({escape_html(order_color_label)})" if order_color_label else "🗺 Ордер країни"
        )
        sniper_dot = " 🔴" if contract.get("isSniperWindow") else ""

        lines = [
            f"💰 <b>БАУНТІ • {reg}</b>{sniper_dot}",
            "<blockquote>",
            f"Джерело: <b>{source_tag}</b> • <i>{btype}</i>",
            f"Сторона: <b>{side_label}</b> ({country}) • Р#<code>{r_num}</code> • <code>~{eta} хв</code>",
            f"Ставка: <code>{rate}g / 1k</code> • Пул: <code>{pool_formatted}g</code>",
            "</blockquote>",
        ]
        return "\n".join(lines)

    def build_auction_alert_message(
        self,
        auction: Dict[str, Any],
        clan_potential_dmg: Optional[int] = None,
        order_color_label: Optional[str] = None,
        round_salvo_dmg: Optional[int] = None,
        round_salvo_breakdown: Optional[Dict[str, int]] = None,
    ) -> str:
        reg = auction.get("region", "Невідомий регіон")
        btype = "Війна" if auction.get("type") == "war" else "Повстання"
        side_label = "Атака" if auction.get("side") == "attacker" else "Оборона"
        country = f"{auction.get('flag', '🏳️')} {auction.get('country', 'Unknown')}"
        budget = auction.get("budget", 0)
        min_dmg = int(auction.get("minimumDamage", 0) or 0)
        rate = auction.get("ratePer1k", 0.0)
        r_num = auction.get("roundNumber")
        is_full_battle = bool(auction.get("isFullBattle")) or (
            auction.get("roundId") is None and r_num is None
        )
        scope_label = "Вся битва" if is_full_battle else f"Р#{r_num or 1}"
        mins_left = max(0, int(auction.get("timeRemainingSec", 0) // 60))
        secs_left = max(0, int(auction.get("timeRemainingSec", 0) % 60))
        time_left_str = f"~{mins_left} хв {secs_left} с" if mins_left > 0 else f"{secs_left} с"

        round_eta_mins = auction.get("roundEtaMinutes")
        horizon_total = (
            round_salvo_breakdown["total"]
            if round_salvo_breakdown is not None
            else round_salvo_dmg
        )
        effective_salvo = horizon_total if horizon_total is not None else clan_potential_dmg

        if effective_salvo is not None:
            if min_dmg > 0 and effective_salvo >= min_dmg:
                badge = "✅"
            elif min_dmg > 0:
                diff = min_dmg - effective_salvo
                badge = f"⚠️ (бракує {self.format_dmg(diff)})"
            else:
                badge = ""

            if not is_full_battle and horizon_total is not None and round_eta_mins is not None:
                eta_m = max(0, int(round(float(round_eta_mins))))
                if eta_m >= 60:
                    h, m_rem = divmod(eta_m, 60)
                    eta_lbl = f"~{h} год" if m_rem == 0 else f"~{h} год {m_rem} хв"
                else:
                    eta_lbl = f"~{eta_m} хв"
                reset_note = f" (до 02:00: ~{self.format_dmg(clan_potential_dmg)})" if clan_potential_dmg is not None else ""
                summary_line = f"⚔️ Залп за {eta_lbl}: <code>~{self.format_dmg(horizon_total)}</code> {badge}{reset_note}".strip()
                if round_salvo_breakdown is not None:
                    act_inst = round_salvo_breakdown.get("active_instant", round_salvo_breakdown.get("active", 0))
                    act_reg = round_salvo_breakdown.get("active_regen", 0)
                    salvo_line = (
                        f"   ├ ⚡ Прямо зараз під бафом (WAR): <code>~{self.format_dmg(act_inst)}</code>\n"
                        f"   ├ 💊 Реген під бафом (WAR): <code>~{self.format_dmg(act_reg)}</code>\n"
                        f"   └ ➕ Без бафу, якщо вип'ють (WAR): <code>~{self.format_dmg(round_salvo_breakdown['if_drink'])}</code>\n"
                        f"{summary_line}"
                    )
                else:
                    salvo_line = summary_line
            else:
                salvo_val = horizon_total if (is_full_battle and horizon_total is not None) else clan_potential_dmg
                summary_line = f"⚔️ Залп клану (до 02:00): <code>~{self.format_dmg(salvo_val)}</code> {badge}".strip()
                if is_full_battle and round_salvo_breakdown is not None:
                    act_inst = round_salvo_breakdown.get("active_instant", round_salvo_breakdown.get("active", 0))
                    act_reg = round_salvo_breakdown.get("active_regen", 0)
                    salvo_line = (
                        f"   ├ ⚡ Прямо зараз під бафом (WAR): <code>~{self.format_dmg(act_inst)}</code>\n"
                        f"   ├ 💊 Реген під бафом (WAR): <code>~{self.format_dmg(act_reg)}</code>\n"
                        f"   └ ➕ Без бафу, якщо вип'ють (WAR): <code>~{self.format_dmg(round_salvo_breakdown['if_drink'])}</code>\n"
                        f"{summary_line}"
                    )
                else:
                    salvo_line = summary_line
        else:
            salvo_line = "⚔️ Залп клану: <i>тимчасово недоступно</i>"

        order_prefix = f" ({escape_html(order_color_label)})" if order_color_label else ""
        safe_reg = escape_html(reg)
        safe_country = escape_html(country)
        budget_fmt = format_int(int(round(float(budget or 0))))
        lines = [
            f"🛡 <b>АУКЦІОН КОНТРАКТУ • {safe_reg}</b>{order_prefix}",
            "<blockquote>",
            f"<i>{btype}</i> • <code>{scope_label}</code> • <b>{side_label}</b> ({safe_country}) • <code>{time_left_str}</code>",
            f"Бюджет: <code>{budget_fmt}g</code> (<code>{rate}g/1k</code>) • Вимога: <code>{self.format_dmg(min_dmg)}</code> шкоди",
            salvo_line,
            "</blockquote>",
        ]
        return "\n".join(lines)

    def build_alert_message(self, battle: Dict[str, Any]) -> str:
        reg = battle.get("region", {}).get("name") or "Невідомий регіон"
        raw_type = battle.get("type", "war")
        if raw_type == "war":
            btype = "Війна"
        elif raw_type == "resistance":
            btype = "Повстання"
        elif raw_type == "tournament":
            btype = "Турнір"
        else:
            btype = str(raw_type).capitalize()

        r_num = battle.get("round", {}).get("number", 1)
        att = battle.get("attacker", {}).get("name", "Атакуючі")
        dff = battle.get("defender", {}).get("name", "Захисники")
        att_pts = battle.get("attacker", {}).get("roundPoints", 0)
        def_pts = battle.get("defender", {}).get("roundPoints", 0)
        
        tm = battle.get("timing", {})
        eta = tm.get("formattedEta", "15–20 хв")
        clean_eta = eta.replace("🎯", "").replace("до кінця", "").strip()
        mins = tm.get("minutesLeft", 18)
        
        rc = battle.get("roundCutoff") or {}
        if not rc.get("has_purple") and battle.get("battleCutoff", {}).get("has_purple"):
            rc = battle.get("battleCutoff") or {}

        min_dmg = rc.get("min_damage_for_purple") or 0
        cutoff_rank = rc.get("cutoff_rank") or "?"
        item_info = rc.get("last_purple_item") or {}
        item_name = item_info.get("name") or "Фіолетовий предмет (Epic+)"
        player_info = rc.get("last_purple_player") or {}
        holder = player_info.get("username") or "Вільний слот"
        gap = rc.get("gap_to_next", 0)
        total_purple = rc.get("total_purple_plus_items", 1)

        urgent_tag = "🔴 " if min_dmg < 100_000 else ""
        safe_reg = escape_html(reg)
        safe_item = escape_html(item_name)
        safe_holder = escape_html(holder)

        lines = [
            f"🟣 {urgent_tag}<b>ФІОЛЕТОВИЙ ДРОП • {safe_reg}</b>",
            f"<blockquote><i>{btype}</i> • Р#<code>{r_num}</code> • До кінця: <code>~{mins} хв</code>\n"
            f"Поріг: <code>{self.format_dmg(min_dmg)}</code> шкоди (ранг #<code>{cutoff_rank}</code>)\n"
            f"Лут: {safe_item} • Тримає: <code>{safe_holder}</code>\n"
            f"Для перехоплення: від <code>{self.format_dmg(min_dmg + 1)}</code> шкоди</blockquote>",
        ]
        return "\n".join(lines)

    @staticmethod
    def _extract_tier_target(battle: Dict[str, Any], tier: str) -> Optional[Dict[str, Any]]:
        dt = (battle.get("dropTargets") or {}).get(tier)
        if isinstance(dt, dict) and dt.get("has_drop"):
            return dt
        rc_tc = (battle.get("roundCutoff") or {}).get("tier_cutoffs") or {}
        bc_tc = (battle.get("battleCutoff") or {}).get("tier_cutoffs") or {}
        chosen = rc_tc.get(tier) if (rc_tc.get(tier) or {}).get("has_drop") else bc_tc.get(tier)
        if isinstance(chosen, dict) and chosen.get("has_drop"):
            return {
                "tier": tier,
                "side": "merged",
                "has_drop": True,
                "min_damage": int(chosen.get("min_damage") or 0),
                "needed_damage": int(chosen.get("needed_damage") or 1),
                "cutoff_rank": chosen.get("cutoff_rank"),
                "item_code": chosen.get("item_code"),
                "item_name": chosen.get("item_name"),
                "icon_url": chosen.get("icon_url") or resolve_drop_icon_url(tier, chosen.get("item_code")),
                "holder": chosen.get("holder"),
                "eta_minutes": (battle.get("timing") or {}).get("minutesLeft", 999),
            }
        return None

    def _get_fighter_readiness_text(self, cid: str, threshold_dmg: int, clan_report: Optional[Dict[str, Any]]) -> str:
        prefs = self.subscribers_db.get_user_prefs(cid)
        fname = str(prefs.get("fighter_username") or "").strip().lower()
        if not fname:
            return "боєць не прив'язаний (налаштуй у <code>Мої алерти</code>)"
        members = (clan_report or {}).get("members") if isinstance(clan_report, dict) else None
        if not isinstance(members, list):
            return f"<code>{escape_html(prefs.get('fighter_username'))}</code> (очікую дані клану)"
        m = next((x for x in members if str(x.get("username") or "").strip().lower() == fname), None)
        if not m:
            return f"<code>{escape_html(prefs.get('fighter_username'))}</code> (не знайдено в складі)"
        hp_curr = int(round(float(m.get("health_curr") or 0)))
        hp_max = int(round(float(m.get("health_max") or 0)))
        salvo = int(round(float(m.get("pill_instant_fish_dmg") or m.get("start_salvo_dmg") or 0)))
        ready_icon = "🟢" if salvo >= threshold_dmg else "🟡"
        return f"{ready_icon} HP <code>{hp_curr}/{hp_max}</code> • залп <code>{self.format_dmg(salvo)}</code>"

    @staticmethod
    def _eligible_clan_mentions(threshold_dmg: int, clan_report: Optional[Dict[str, Any]]) -> List[str]:
        members = (clan_report or {}).get("members") if isinstance(clan_report, dict) else None
        if not isinstance(members, list):
            return []
        eligible = []
        for m in members:
            if not isinstance(m, dict):
                continue
            salvo = float(m.get("pill_instant_fish_dmg") or m.get("start_salvo_dmg") or 0)
            hp_curr = float(m.get("health_curr") or 0)
            if salvo >= threshold_dmg and hp_curr > 0 and m.get("username"):
                eligible.append(f"<code>{escape_html(m['username'])}</code>")
        return eligible[:12]

    def build_tier_drop_alert_message(
        self,
        battle: Dict[str, Any],
        tier: str,
        target: Dict[str, Any],
        user_limit: Optional[int] = None,
        fighter_status: Optional[str] = None,
        is_group: bool = False,
        clan_mentions: Optional[List[str]] = None,
    ) -> str:
        t = str(tier or "t5").lower()
        header_icon, tier_title, tier_tag = (
            ("🔴", "МІФІЧНИЙ ДРОП", "T6")
            if t == "t6"
            else ("🟡", "ЛЕГЕНДАРНИЙ ДРОП", "T5")
        )
        reg = escape_html((battle.get("region") or {}).get("name") or "Невідомий регіон")
        r_num = (battle.get("round") or {}).get("number", 1)
        eta = target.get("eta_minutes", (battle.get("timing") or {}).get("minutesLeft", 0))
        side = str(target.get("side") or "merged").lower()
        if side == "attacker":
            side_uk = "Атака"
            country = escape_html((battle.get("attacker") or {}).get("name") or "—")
        elif side == "defender":
            side_uk = "Оборона"
            country = escape_html((battle.get("defender") or {}).get("name") or "—")
        else:
            side_uk = "Обидві"
            att = escape_html((battle.get("attacker") or {}).get("name") or "—")
            dff = escape_html((battle.get("defender") or {}).get("name") or "—")
            country = f"{att} / {dff}"
        min_dmg = int(target.get("min_damage") or 0)

        header = f"{header_icon} <b>{tier_title} • {reg}</b>"
        line1 = f"Сторона: <b>{side_uk}</b> ({country}) • Р#<code>{r_num}</code> • <code>~{eta} хв</code>"
        if is_group:
            line2 = f"Поріг {tier_tag}: <code>{self.format_dmg(min_dmg)}</code> шкоди"
            msg = f"{header}\n<blockquote>{line1}\n{line2}</blockquote>"
            if clan_mentions:
                msg += "\n" + "Готові бійці: " + ", ".join(clan_mentions)
            return msg

        lim_str = self.format_dmg(user_limit) if user_limit is not None else "—"
        line2 = f"Поріг {tier_tag}: <code>{self.format_dmg(min_dmg)}</code> шкоди (твій ліміт: <code>{lim_str}</code>)"
        line3 = f"Твій стан: {fighter_status or 'не прив\'язаний'}"
        return f"{header}\n<blockquote>{line1}\n{line2}\n{line3}</blockquote>"

    async def check_battles_cycle(self):
        """Single check cycle of all active battles."""
        if self.is_paused:
            return

        self.last_check_time = time.strftime("%H:%M:%S")
        self.cycle_count += 1

        # Hourly XX:55 pill regen overflow check
        await self._check_pill_regen_overflow()

        try:
            max_sniper_mins = self.subscribers_db.get_max_active_sniper_minutes()
            battles = await self.analyzer.get_all_battles_intel(
                force_refresh=True,
                max_sniper_window_minutes=max_sniper_mins,
            )
        except Exception as e:
            logger.error(f"Error fetching battles intel: {e}")
            return

        # 0. Guard cleanup against failed/degraded API responses & use 2-cycle grace delay
        fetch_ok = getattr(self.analyzer, "last_fetch_ok", True)
        active_battle_ids = {
            b.get("battleId")
            for b in battles
            if b.get("battleId") and b.get("timing", {}).get("status") != "finished"
        }

        if not battles and not fetch_ok:
            logger.warning("Skipping focus/contract cleanup: battle intel fetch failed or degraded.")
        else:
            # Reset miss counters for battles currently visible as active
            for bid in active_battle_ids:
                self._missing_battle_cycles.pop(str(bid), None)

            missing_grace_cycles = 2
            confirmed_finished_ids: Set[str] = set()

            def _mark_missing_and_check(b_id: str) -> bool:
                key = str(b_id)
                if key in active_battle_ids:
                    self._missing_battle_cycles.pop(key, None)
                    return False
                if key in confirmed_finished_ids:
                    return True
                misses = self._missing_battle_cycles.get(key, 0) + 1
                self._missing_battle_cycles[key] = misses
                if misses >= missing_grace_cycles:
                    confirmed_finished_ids.add(key)
                    return True
                return False

            users_with_focus = self.subscribers_db.get_users_with_focused_battles()
            users_with_contracts = self.subscribers_db.get_users_with_contract_battles()
            tracked_focus_ids = {
                str(f.get("battle_id"))
                for items in list(users_with_focus.values()) + list(users_with_contracts.values())
                for f in items
                if f.get("battle_id")
            }
            for tid in tracked_focus_ids:
                _mark_missing_and_check(tid)

            async def _cleanup_finished_list(users_map: Dict[str, List[Dict[str, str]]], remove_fn, label: str, menu_cb: str):
                for cid, items in list(users_map.items()):
                    for f_info in items:
                        b_id = f_info.get("battle_id")
                        b_name = f_info.get("battle_name") or "Битва"
                        if b_id and str(b_id) in confirmed_finished_ids:
                            logger.info(f"🏁 Battle {b_id} ({b_name}) finished! Auto-clearing {label} focus for user {cid}")
                            remove_fn(cid, b_id)
                            reset_text = (
                                f"🏁 <b>Битва завершилась!</b>\n\n"
                                f"Битва <b>{escape_html(b_name)}</b> завершилася.\n"
                                f"🎯 <b>Фокус ({label}) автоматично знято.</b>"
                            )
                            try:
                                await self.send_telegram_alert(
                                    cid,
                                    reset_text,
                                    "https://app.warera.io/battles",
                                    btn_text="⚔️ Список активних битв ↗",
                                    reply_markup={
                                        "inline_keyboard": [
                                            [{"text": f"📋 Меню {label}", "callback_data": menu_cb}],
                                            [{"text": "⚔️ Список активних битв ↗", "url": "https://app.warera.io/battles"}]
                                        ]
                                    }
                                )
                                await asyncio.sleep(0.05)
                            except Exception as e:
                                logger.error(f"Failed to notify {cid} about finished {label} battle: {e}")

            if users_with_focus:
                await _cleanup_finished_list(users_with_focus, self.subscribers_db.remove_user_focused_battle, "Баунті", "menu_bounties")

            if users_with_contracts:
                await _cleanup_finished_list(users_with_contracts, self.subscribers_db.remove_user_contract_battle, "Контракти", "menu_auctions")

            # Clean up confirmed finished IDs from miss tracker
            for fid in confirmed_finished_ids:
                self._missing_battle_cycles.pop(fid, None)

            if active_battle_ids or fetch_ok:
                self.subscribers_db.cleanup_ignored_battles(active_battle_ids)
                self.subscribers_db.cleanup_contract_pause(active_battle_ids)

        # Find all battles in the sniper window with purple drops (round or battle level)
        sniper_candidates = []
        active_round_keys = set()

        for b in battles:
            b_id = b.get("battleId")
            r_id = b.get("round", {}).get("id")
            if not b_id or not r_id:
                continue

            # Tournaments are closed matches between pre-registered squads; general players cannot hit or snipe loot there
            if b.get("type") == "tournament":
                continue

            alert_key = f"{b_id}_{r_id}"
            active_round_keys.add(alert_key)

            tm = b.get("timing", {})
            rc = b.get("roundCutoff", {})
            bc = b.get("battleCutoff", {})
            has_purple = bool(rc.get("has_purple") or bc.get("has_purple"))

            # Collect battles with purple items; per-user sniper_minutes is checked below
            if has_purple and tm.get("status") != "finished":
                sniper_candidates.append((alert_key, b))

        # Cleanup alerted_user_rounds for rounds that have finished
        self.alerted_user_rounds = {
            k for k in self.alerted_user_rounds 
            if any(k.startswith(f"{active_k}_") for active_k in active_round_keys)
        }

        # 1. Process sniper window purple drops
        if sniper_candidates:
            target_chat_ids = self.subscribers_db.get_sniper_chat_ids()
            if target_chat_ids:
                for alert_key, battle in sniper_candidates:
                    rc = battle.get("roundCutoff") or {}
                    if not rc.get("has_purple") and battle.get("battleCutoff", {}).get("has_purple"):
                        rc = battle.get("battleCutoff") or {}
                    min_dmg = rc.get("min_damage_for_purple") or 0
                    t4_item_code = (rc.get("last_purple_player") or {}).get("item_code")
                    t4_preview = self.build_drop_icon_preview("t4", t4_item_code)
                    url = battle.get("wareraUrl", f"https://app.warera.io/battle/{battle.get('battleId')}")
                    cached_msg: Optional[str] = None

                    for cid in target_chat_ids:
                        if self.subscribers_db.is_drop_battle_ignored(cid, "t4", battle.get("battleId", "")):
                            continue
                        user_alert_key = f"{alert_key}_{cid}"
                        if user_alert_key in self.alerted_user_rounds:
                            continue

                        user_th = self.subscribers_db.get_user_threshold(cid)
                        user_mins = self.subscribers_db.get_user_sniper_minutes(cid)
                        mins_left = battle.get("timing", {}).get("minutesLeft", 999)
                        if min_dmg <= user_th and mins_left <= user_mins:
                            if cached_msg is None:
                                cached_msg = self.build_alert_message(battle)
                            logger.info(f"🚨 Firing sniper alert for {battle.get('region', {}).get('name', 'Battle')} to {cid} (min_dmg: {min_dmg} <= th: {user_th}, mins: {mins_left} <= {user_mins})")
                            try:
                                await self.send_telegram_alert(cid, cached_msg, url, link_preview_options=t4_preview)
                                await self._maybe_send_group_ping(cid, "sniper", cached_msg, url, link_preview_options=t4_preview)
                                self.alerted_user_rounds.add(user_alert_key)
                                await asyncio.sleep(0.05)  # Telegram broadcast throttling
                            except Exception as e:
                                logger.error(f"Failed to deliver to {cid}: {e}")
                        else:
                            logger.debug(f"Skipping alert for {cid}: min_dmg {min_dmg} > {user_th} or mins {mins_left} > {user_mins}")

        # 1b. Process T5 (Legendary) & T6 (Mythic) drop sniper alerts (tier-scoped persistent dedup)
        active_tier_prefixes: Set[str] = set()
        t5_cids = self.subscribers_db.get_tier_sniper_chat_ids("t5")
        t6_cids = self.subscribers_db.get_tier_sniper_chat_ids("t6")
        auth_for_groups = self.subscribers_db.get_all_authorized_chat_ids()
        tier_group_targets: Dict[str, List[tuple[str, Optional[int], str]]] = {"t5": [], "t6": []}
        seen_tg = {"t5": set(), "t6": set()}
        for cid in auth_for_groups:
            gs = self.subscribers_db.get_user_group_settings(cid)
            g_chat = gs.get("group_chat_id")
            if not gs.get("enabled") or not g_chat:
                continue
            topic_id = gs.get("topic_id")
            for tk in ("t5", "t6"):
                if gs.get("events", {}).get(tk, False):
                    g_key = (str(g_chat), topic_id)
                    if g_key not in seen_tg[tk]:
                        seen_tg[tk].add(g_key)
                        tier_group_targets[tk].append((str(g_chat), topic_id, cid))

        if t5_cids or t6_cids or tier_group_targets["t5"] or tier_group_targets["t6"]:
            cached_clan_report = None
            from clan_analyzer import _CLAN_CACHE
            if isinstance(_CLAN_CACHE.get("default"), dict):
                cached_clan_report = _CLAN_CACHE.get("default")

            for b in battles:
                b_id = b.get("battleId")
                r_id = (b.get("round") or {}).get("id")
                if not b_id or not r_id or b.get("type") == "tournament":
                    continue
                if (b.get("timing") or {}).get("status") == "finished":
                    continue
                url = b.get("wareraUrl", f"https://app.warera.io/battle/{b_id}")

                for tk, dm_cids in (("t5", t5_cids), ("t6", t6_cids)):
                    target = self._extract_tier_target(b, tk)
                    if not target:
                        continue
                    side = str(target.get("side") or "merged")
                    prefix = f"drop:{tk}:{b_id}:{r_id}:{side}"
                    active_tier_prefixes.add(prefix)
                    min_dmg = int(target.get("min_damage") or 0)
                    eta_mins = int(target.get("eta_minutes", (b.get("timing") or {}).get("minutesLeft", 999)))
                    preview = self.build_drop_icon_preview(tk, target.get("item_code"))
                    reply_markup = {
                        "inline_keyboard": [
                            [
                                {"text": "🔗 Відкрити битву", "url": url},
                                {"text": "🔕 Ігнор", "callback_data": f"drop_ignore_{tk}_{b_id}"},
                            ]
                        ]
                    }

                    for cid in dm_cids:
                        if self.subscribers_db.is_drop_battle_ignored(cid, tk, b_id):
                            continue
                        dedup_key = f"{prefix}:{cid}"
                        if dedup_key in self.alerted_tier_drops:
                            continue
                        user_th = self.subscribers_db.get_user_tier_threshold(cid, tk)
                        user_mins = self.subscribers_db.get_user_tier_minutes(cid, tk)
                        if min_dmg <= user_th and eta_mins <= user_mins:
                            fighter_status = self._get_fighter_readiness_text(cid, min_dmg, cached_clan_report)
                            msg = self.build_tier_drop_alert_message(
                                b, tk, target, user_limit=user_th, fighter_status=fighter_status, is_group=False
                            )
                            try:
                                await self.send_telegram_alert(
                                    cid, msg, url, reply_markup=reply_markup, link_preview_options=preview
                                )
                                self.alerted_tier_drops.add(dedup_key)
                                await asyncio.sleep(0.05)
                            except Exception as e:
                                logger.error(f"Failed to deliver {tk} drop alert to {cid}: {e}")

                    for g_chat, topic_id, owner_cid in tier_group_targets[tk]:
                        g_dedup_key = f"{prefix}:g:{g_chat}:{topic_id}"
                        if g_dedup_key in self.alerted_tier_drops:
                            continue
                        owner_th = self.subscribers_db.get_user_tier_threshold(owner_cid, tk)
                        owner_mins = self.subscribers_db.get_user_tier_minutes(owner_cid, tk)
                        if min_dmg <= owner_th and eta_mins <= owner_mins:
                            mentions = self._eligible_clan_mentions(min_dmg, cached_clan_report)
                            g_msg = self.build_tier_drop_alert_message(
                                b, tk, target, is_group=True, clan_mentions=mentions
                            )
                            try:
                                await self.send_telegram_alert(
                                    g_chat,
                                    g_msg,
                                    url,
                                    reply_markup=reply_markup,
                                    message_thread_id=topic_id,
                                    link_preview_options=preview,
                                )
                                self.alerted_tier_drops.add(g_dedup_key)
                                await asyncio.sleep(0.05)
                            except Exception as e:
                                logger.error(f"Failed to deliver {tk} group drop alert to {g_chat}: {e}")

            self.alerted_tier_drops = {
                k for k in self.alerted_tier_drops
                if any(k.startswith(f"{pfx}:") for pfx in active_tier_prefixes)
            }

        # 2. Process active battle contracts (bounties) with Manual-Override Auto-Bounties:
        #    - Priority country-order bounties go to configured Telegram groups (deduplicated per group/topic).
        #    - Users with manual focus receive DM alerts ONLY for their focused battles (override mode).
        #    - Users WITHOUT manual focus who enabled bounty alerts (contract_alerts=True) receive DM alerts
        #      for priority country-order bounties meeting their min_bounty_rate (auto mode).
        auth_cids = self.subscribers_db.get_all_authorized_chat_ids()
        group_targets: List[tuple[str, Optional[int]]] = []
        seen_groups = set()
        focused_chat_ids: List[str] = []
        auto_bounty_chat_ids: List[str] = []
        for cid in auth_cids:
            if self.subscribers_db.get_user_focused_battles(cid):
                focused_chat_ids.append(cid)
            elif self.subscribers_db.get_user_prefs(cid).get("contract_alerts", False):
                auto_bounty_chat_ids.append(cid)
            gs = self.subscribers_db.get_user_group_settings(cid)
            g_chat = gs.get("group_chat_id")
            if gs.get("enabled") and g_chat and gs.get("events", {}).get("bounty", True):
                topic_id = gs.get("topic_id")
                g_key = (str(g_chat), topic_id)
                if g_key not in seen_groups:
                    seen_groups.add(g_key)
                    group_targets.append((str(g_chat), topic_id))

        if group_targets or focused_chat_ids or auto_bounty_chat_ids:
            try:
                active_contracts = await self.analyzer.get_active_contracts()
                active_contract_keys = set()

                global_cfg = self.subscribers_db.get_global_contract_config()
                auto_orders = bool(global_cfg.get("auto_focus_country_orders", True))
                if self._country_orders is not None:
                    orders_source = self._country_orders
                elif self.priority_orders:
                    orders_source = self.priority_orders
                else:
                    raw_orders = await self.analyzer.get_priority_country_orders()
                    orders_source = [
                        o for o in raw_orders
                        if not self.subscribers_db.is_battle_ignored(o.get("battleId", ""))
                    ]
                order_map = {
                    (o["battleId"], o["side"]): o.get("colorLabel")
                    for o in orders_source
                    if o.get("battleId") and o.get("side")
                }

                for c in active_contracts:
                    b_id = c.get("battleId")
                    r_id = c.get("roundId") or "r"
                    side = c.get("side", "")
                    eff = c.get("effectiveAt") or "init"
                    rate = float(c.get("ratePer1k", 0.0) or 0.0)
                    c_key = f"{b_id}_{r_id}_{side}_{eff}_{rate}"
                    active_contract_keys.add(c_key)

                    url = c.get("wareraUrl", f"https://app.warera.io/battle/{b_id}")
                    order_color_label = order_map.get((b_id, side))
                    is_priority_order = bool(order_color_label)

                    # 2a. Group broadcast strictly aligned with countryOrders (battleId + side)
                    if group_targets and not (b_id and self.subscribers_db.is_battle_ignored(b_id)):
                        if (not auto_orders) or is_priority_order:
                            group_msg: Optional[str] = None
                            for g_chat, topic_id in group_targets:
                                group_bounty_key = f"{c_key}_{g_chat}_{topic_id}"
                                if group_bounty_key in self.alerted_group_bounties:
                                    continue
                                if group_msg is None:
                                    group_msg = self.build_contract_alert_message(
                                        c,
                                        order_color_label=order_color_label,
                                    )
                                try:
                                    await self.send_telegram_alert(
                                        g_chat,
                                        group_msg,
                                        url,
                                        btn_text="💰 Відкрити баунті на WarEra ↗",
                                        message_thread_id=topic_id,
                                    )
                                    self.alerted_group_bounties.add(group_bounty_key)
                                    await asyncio.sleep(0.05)
                                except Exception as e:
                                    logger.error(f"Failed to deliver group bounty alert to {g_chat}: {e}")

                    # 2b. Auto-bounty DMs for users WITHOUT manual focus (strictly priority country orders)
                    if auto_bounty_chat_ids and is_priority_order and not (b_id and self.subscribers_db.is_battle_ignored(b_id)):
                        auto_msg: Optional[str] = None
                        for cid in auto_bounty_chat_ids:
                            user_contract_key = f"{c_key}_{cid}"
                            if user_contract_key in self.alerted_user_contracts:
                                continue
                            user_min_rate = float(self.subscribers_db.get_user_min_bounty_rate(cid) or 0.0)
                            if rate < user_min_rate:
                                continue
                            if auto_msg is None:
                                auto_msg = self.build_contract_alert_message(
                                    c,
                                    is_focused=False,
                                    order_color_label=order_color_label,
                                )
                            kb = [
                                [
                                    {"text": "💰 Відкрити баунті ↗", "url": url},
                                    {"text": "⚙️ Баунті", "callback_data": "menu_bounties"},
                                ],
                            ]
                            try:
                                await self.send_telegram_alert(
                                    cid,
                                    auto_msg,
                                    url,
                                    btn_text="💰 Відкрити баунті ↗",
                                    reply_markup={"inline_keyboard": kb},
                                )
                                self.alerted_user_contracts.add(user_contract_key)
                                await asyncio.sleep(0.05)
                            except Exception as e:
                                logger.error(f"Failed to deliver auto bounty alert to {cid}: {e}")

                    # 2c. Personal focused battle DMs (manual override replaces country orders)
                    for cid in focused_chat_ids:
                        user_contract_key = f"{c_key}_{cid}"
                        if user_contract_key in self.alerted_user_contracts:
                            continue

                        user_focused_list = self.subscribers_db.get_user_focused_battles(cid)
                        matched_focus = next((f for f in user_focused_list if f.get("battle_id") == b_id), None)
                        if not matched_focus:
                            continue
                        focused_side = matched_focus.get("side", "all")
                        if focused_side in ("attacker", "defender") and side != focused_side:
                            logger.debug(f"Skipping bounty alert for {cid}: bounty side '{side}' != focused side '{focused_side}'")
                            continue

                        logger.info(f"🎯 Firing FOCUSED bounty alert for {c.get('region')} ({side}) to {cid} (rate: {rate}, side: {focused_side})")
                        msg = self.build_contract_alert_message(c, is_focused=True, focused_side=focused_side)
                        kb = [
                            [{"text": "💰 Відкрити баунті ↗", "url": url}],
                            [
                                {"text": "🔄 Сторона", "callback_data": f"focus_select_side_{b_id}"},
                                {"text": "↩️ Ордери країни", "callback_data": "bounty_unfocus"},
                            ],
                        ]
                        try:
                            await self.send_telegram_alert(
                                cid,
                                msg,
                                url,
                                btn_text="💰 Відкрити баунті ↗",
                                reply_markup={"inline_keyboard": kb}
                            )
                            self.alerted_user_contracts.add(user_contract_key)
                            await asyncio.sleep(0.05)
                        except Exception as e:
                            logger.error(f"Failed to deliver focused bounty alert to {cid}: {e}")

                # Cleanup old contract/bounty keys
                self.alerted_user_contracts = {
                    k for k in self.alerted_user_contracts
                    if any(k.startswith(f"{active_k}_") for active_k in active_contract_keys)
                }
                self.alerted_group_bounties = {
                    k for k in self.alerted_group_bounties
                    if any(k.startswith(f"{active_k}_") for active_k in active_contract_keys)
                }
            except Exception as e:
                logger.error(f"Error checking active contracts in worker cycle: {e}")

    async def _broadcast_contract_won(self, contract: Dict[str, Any]):
        """Stage 2: Mass combat alert to ALL authorized subscribers when MU acquires a contract."""
        c_id = contract.get("contractId")
        if not c_id or c_id in self.alerted_won_contracts:
            return
        self.alerted_won_contracts.add(c_id)
        b_name = contract.get("battleName") or "Битва"
        side = contract.get("side", "all")
        side_label = "Атака" if side == "attacker" else ("Оборона" if side == "defender" else "Усі сторони")
        b_id = contract.get("battleId", "")
        url = f"https://app.warera.io/battle/{b_id}" if b_id else "https://app.warera.io/battles"
        msg = (
            f"⚔️ <b>КОНТРАКТ ВЗЯТО • {escape_html(b_name)}</b>\n"
            f"<blockquote>Сторона: <b>{side_label}</b>\nВливаємо шкоду за наказом клану.</blockquote>"
        )
        auth_cids = self.subscribers_db.get_all_authorized_chat_ids()
        # Send a single deduplicated announcement ONLY to configured group chats/topics (no DMs)
        sent_groups = set()
        for cid in auth_cids:
            try:
                gs = self.subscribers_db.get_user_group_settings(cid)
                g_chat = gs.get("group_chat_id")
                if not gs.get("enabled") or not g_chat:
                    continue
                if not gs.get("events", {}).get("contract_won", True):
                    continue
                g_key = (str(g_chat), gs.get("topic_id"))
                if g_key in sent_groups:
                    continue
                sent_groups.add(g_key)
                await self.send_telegram_alert(
                    str(g_chat),
                    msg,
                    url,
                    btn_text="⚔️ У бій на WarEra ↗",
                    message_thread_id=gs.get("topic_id"),
                )
                await asyncio.sleep(0.05)
            except Exception as e:
                logger.error(f"Failed to send contract-won push to group {g_chat}: {e}")

    async def _process_contract_auctions(self):
        """Stage 1: Polls contract auctions in TURBO_10S and DMs ONLY is_contract_officer subscribers."""
        if self.subscribers_db.is_contract_paused():
            return
        officer_cids = self.subscribers_db.get_contract_officer_chat_ids()
        if not officer_cids:
            return
        global_cfg = self.subscribers_db.get_global_contract_config()
        min_budget = float(global_cfg.get("min_budget", 0.0) or 0.0)
        min_rate = float(global_cfg.get("min_rate_per_1k", 0.0) or 0.0)
        auto_orders = bool(global_cfg.get("auto_focus_country_orders", True))
        order_map = {
            (o["battleId"], o["side"]): o.get("colorLabel")
            for o in self.priority_orders
            if o.get("battleId") and o.get("side")
        }

        try:
            active_auctions = await self.analyzer.get_active_contract_auctions()
            active_auction_ids = {a["auctionId"] for a in active_auctions if a.get("auctionId")}
            clan_potential_dmg = await self._get_clan_potential_damage() if active_auctions else None
            clan_report = await self._get_clan_report() if active_auctions else None

            for a in active_auctions:
                a_id = a.get("auctionId")
                if not a_id:
                    continue
                if a.get("expiresAt") and float(a.get("timeRemainingSec", 0) or 0) <= 0:
                    continue
                a_bid = a.get("battleId")
                if a_bid and self.subscribers_db.is_battle_ignored(a_bid):
                    continue
                a_side = a.get("side", "")
                budget = float(a.get("budget", 0.0) or 0.0)
                rate = float(a.get("ratePer1k", 0.0) or 0.0)
                if budget < min_budget or rate < min_rate:
                    continue

                order_color_label = order_map.get((a_bid, a_side))
                if auto_orders and order_map and not order_color_label:
                    continue

                url = a.get("wareraUrl", f"https://app.warera.io/battle/{a_bid}")
                cached_auction_msg: Optional[str] = None

                for cid in officer_cids:
                    user_auction_key = f"{a_id}_{cid}"
                    if user_auction_key in self.alerted_user_auctions:
                        continue

                    if cached_auction_msg is None:
                        is_full = bool(a.get("isFullBattle")) or (
                            a.get("roundId") is None and a.get("roundNumber") is None
                        )
                        round_salvo_bd = self.compute_salvo_breakdown_for_horizon(
                            clan_report,
                            a.get("roundEtaMinutes"),
                            full_battle=is_full,
                        )
                        cached_auction_msg = self.build_auction_alert_message(
                            a,
                            clan_potential_dmg=clan_potential_dmg,
                            order_color_label=order_color_label,
                            round_salvo_dmg=round_salvo_bd["total"] if round_salvo_bd is not None else None,
                            round_salvo_breakdown=round_salvo_bd,
                        )

                    auction_markup = {
                        "inline_keyboard": [
                            [{"text": "📝 Відкрити аукціон у грі ↗", "url": url}],
                            [
                                {"text": "✅ Я зробив ставку", "callback_data": f"auction_claim_{a_id}"},
                                {"text": "🚫 Ігнорувати битву", "callback_data": f"auction_ignore_{a_bid}"},
                            ],
                            [
                                {"text": "🏆 Контракт взято (стоп)", "callback_data": f"auction_won_{a_bid}"},
                            ],
                        ]
                    }
                    try:
                        await self.send_telegram_alert(
                            cid,
                            cached_auction_msg,
                            url,
                            btn_text="📝 Відкрити аукціон у грі ↗",
                            reply_markup=auction_markup,
                        )
                        await self._maybe_send_group_ping(cid, "auction", cached_auction_msg, url, btn_text="📝 Відкрити аукціон у грі ↗")
                        self.alerted_user_auctions.add(user_auction_key)
                        await asyncio.sleep(0.05)
                    except Exception as e:
                        logger.error(f"Failed to deliver auction alert to {cid}: {e}")

            self.alerted_user_auctions = {
                k for k in self.alerted_user_auctions
                if k.rsplit("_", 1)[0] in active_auction_ids
            }
        except Exception as e:
            logger.error(f"Error checking contract auctions in worker cycle: {e}")

    def _read_shared_contract_state(self) -> tuple[bool, Optional[Dict[str, Any]]]:
        """Safely reads the shared active contract file written by warera_contract_watcher."""
        read_shared = getattr(self.analyzer, "_read_shared_active_contract", None)
        if not callable(read_shared):
            return False, None
        try:
            import os as _os
            import config as _cfg
            target_mu = (
                _os.getenv("WARERA_MU_ID")
                or getattr(_cfg, "MY_CLAN_ID", None)
                or getattr(_cfg, "DEFAULT_MU_ID", None)
                or ""
            )
            res = read_shared(str(target_mu))
            if isinstance(res, tuple) and len(res) == 2:
                return bool(res[0]), res[1]
        except Exception:
            pass
        return False, None

    async def run_scheduler_tick(self):
        """10s base tick: manages OFF (50s regular) vs TURBO_10S (10s auction, 90s regular)."""
        self.tick_count += 1
        regular_period = 8 if self.contract_scheduler_state == "TURBO_10S" else 5
        should_run_regular = (self.tick_count - 1) % regular_period == 0

        if should_run_regular:
            is_fresh_shared, shared_c = self._read_shared_contract_state()
            if is_fresh_shared and shared_c:
                self._saw_shared_active_contract = True
            elif is_fresh_shared and shared_c is None and self._saw_shared_active_contract:
                self._saw_shared_active_contract = False
                if self.subscribers_db.is_contract_paused():
                    logger.info("Shared watcher reports contract closed -> auto-resuming contract auctions.")
                    self.subscribers_db.set_contract_paused(False)

            orders_fetched = False
            if self.subscribers_db.is_contract_paused():
                self.contract_scheduler_state = "OFF"
                self.priority_orders = []
            else:
                active_contract = await self.analyzer.has_active_clan_contract()
                if active_contract:
                    self.contract_scheduler_state = "OFF"
                    self.priority_orders = []
                    await self._broadcast_contract_won(active_contract)
                else:
                    raw_orders = await self.analyzer.get_priority_country_orders()
                    orders_fetched = True
                    self.priority_orders = [
                        o for o in raw_orders
                        if not self.subscribers_db.is_battle_ignored(o.get("battleId", ""))
                    ]
                    self._country_orders = self.priority_orders
                    global_cfg = self.subscribers_db.get_global_contract_config()
                    has_orders = bool(self.priority_orders) and bool(global_cfg.get("auto_focus_country_orders", True))
                    manual_ovr = bool(global_cfg.get("manual_override", False))
                    self.contract_scheduler_state = "TURBO_10S" if (has_orders or manual_ovr) else "OFF"

            if not orders_fetched:
                raw_orders = await self.analyzer.get_priority_country_orders()
                self._country_orders = [
                    o for o in raw_orders
                    if not self.subscribers_db.is_battle_ignored(o.get("battleId", ""))
                ]

            await self.check_battles_cycle()

        if self.contract_scheduler_state == "TURBO_10S":
            # Fast-path local file check (0 API calls): stop TURBO_10S immediately if watcher reports active contract
            is_fresh, shared_c = self._read_shared_contract_state()
            if is_fresh and shared_c:
                self._saw_shared_active_contract = True
                self.contract_scheduler_state = "OFF"
                self.priority_orders = []
                await self._broadcast_contract_won(shared_c)
                self._save_dedup_state()
                return
            await self._process_contract_auctions()
        self._save_dedup_state()

    async def start(self):
        """Main loop of the background sniper worker (10s base tick)."""
        if self.is_running:
            return
        self.is_running = True
        logger.info(f"WarEra Battle Sniper Worker started (base tick: {self.base_tick_seconds}s).")
        try:
            while self.is_running:
                try:
                    await self.run_scheduler_tick()
                except Exception as e:
                    logger.error(f"Unexpected error in BattleSniperWorker loop: {e}")
                await asyncio.sleep(self.base_tick_seconds)
        except asyncio.CancelledError:
            logger.info("BattleSniperWorker cancelled.")
        finally:
            self.is_running = False
            await self.close()

    def stop(self):
        self.is_running = False


# Global singleton instance
_GLOBAL_SNIPER_WORKER: Optional[BattleSniperWorker] = None

def get_sniper_worker() -> BattleSniperWorker:
    global _GLOBAL_SNIPER_WORKER
    if _GLOBAL_SNIPER_WORKER is None:
        _GLOBAL_SNIPER_WORKER = BattleSniperWorker()
    return _GLOBAL_SNIPER_WORKER
