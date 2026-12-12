"""
WarEra Battle Sniper Background Worker
Continuously monitors active battles for the 15-20 min Sniper Window (when round drop data is accurate and settled).
Sends push notifications to all subscribed users via Telegram Bot without colliding with market gear monitoring.
"""

import asyncio
import logging
import time
from typing import Optional, Set, Dict, Any, List
import httpx

import config
from battle_analyzer import get_shared_battle_analyzer, WarEraBattleAnalyzer
from subscribers_db import SubscribersDB

logger = logging.getLogger("WarEraBattleSniperWorker")

class BattleSniperWorker:
    def __init__(self, check_interval: int = 50):
        self.check_interval = check_interval
        self.is_running = False
        self.is_paused = False
        self.subscribers_db = SubscribersDB()
        self.analyzer = get_shared_battle_analyzer()
        self.max_damage = getattr(config, "SNIPER_MAX_DAMAGE", 75000)
        
        # Track alerted rounds per user so:
        # 1. A user is alerted only once per battle round.
        # 2. If an alert was skipped because damage exceeded personal threshold, and the user
        #    subsequently raises their threshold, they can still receive it while in the sniper window.
        self.alerted_user_rounds: Set[str] = set()
        self.alerted_user_contracts: Set[str] = set()
        self.alerted_user_auctions: Set[str] = set()
        self._last_pill_check_hour: Optional[str] = None
        self.cycle_count = 0
        self.total_alerts_sent = 0
        self.last_check_time: Optional[str] = None
        self._http_client: Optional[httpx.AsyncClient] = None

    async def get_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=15.0)
        return self._http_client

    async def close(self):
        if self._http_client and not self._http_client.is_closed:
            await self._http_client.aclose()
        await self.analyzer.close()

    def format_dmg(self, val: Optional[int]) -> str:
        if val is None:
            return "—"
        return f"{val:,}".replace(",", " ")

    async def send_telegram_alert(self, chat_id: str, text: str, battle_url: str, btn_text: str = "⚔️ Відкрити битву на WarEra ↗", reply_markup: Optional[Dict[str, Any]] = None, message_thread_id: Optional[int] = None):
        token = config.TELEGRAM_SNIPER_BOT_TOKEN or config.TELEGRAM_BOT_TOKEN
        if not token:
            return
        client = await self.get_client()
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        
        if reply_markup is None:
            reply_markup = {
                "inline_keyboard": [
                    [{"text": btn_text, "url": battle_url}]
                ]
            }

        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": False,
            "reply_markup": reply_markup
        }
        if message_thread_id is not None:
            payload["message_thread_id"] = message_thread_id
        try:
            r = await client.post(url, json=payload)
            if r.status_code == 200:
                self.total_alerts_sent += 1
            else:
                logger.error(f"Failed to send sniper alert to {chat_id}: {r.text}")
        except Exception as e:
            logger.error(f"Error sending sniper alert to {chat_id}: {e}")

    async def _maybe_send_group_ping(self, cid: str, event_type: str, text: str, battle_url: str, btn_text: str = "⚔️ Відкрити битву на WarEra ↗"):
        """Sends a duplicate alert with user ping to the configured group chat/topic if enabled."""
        try:
            gs = self.subscribers_db.get_user_group_settings(cid)
            if not gs.get("enabled") or not gs.get("group_chat_id"):
                return
            if not gs.get("events", {}).get(event_type, True):
                return
            ping = self.subscribers_db.format_user_ping(cid)
            group_text = f"🔔 {ping}\n\n{text}"
            await self.send_telegram_alert(
                gs["group_chat_id"],
                group_text,
                battle_url,
                btn_text=btn_text,
                message_thread_id=gs.get("topic_id"),
            )
        except Exception as e:
            logger.error(f"Failed to send group ping for {cid}: {e}")

    async def _get_clan_potential_damage(self) -> Optional[int]:
        """Fetches current possible clan damage from clan_analyzer (with cache fallback)."""
        try:
            from clan_analyzer import WarEraClanAnalyzer, _CLAN_CACHE, _CLAN_CACHE_TIME
            cached = _CLAN_CACHE.get("default")
            cached_t = _CLAN_CACHE_TIME.get("default", 0)
            if cached and (time.time() - cached_t) < 300:
                val = cached.get("summary", {}).get("clan_pill_available_salvo")
                return int(val) if val is not None else None
            analyzer = WarEraClanAnalyzer()
            try:
                res = await analyzer.analyze_clan()
                val = res.get("summary", {}).get("clan_pill_available_salvo")
                return int(val) if val is not None else None
            finally:
                await analyzer.close()
        except Exception as e:
            logger.debug(f"Could not fetch clan potential damage: {e}")
            return None

    async def _check_pill_regen_overflow(self):
        """Hourly check at XX:55 for HP and Hunger regen overflow under active pill (no debuff)."""
        from datetime import datetime
        now = datetime.now()
        if now.minute < 55:
            return
        hour_key = now.strftime("%Y-%m-%d_%H")
        if self._last_pill_check_hour == hour_key:
            return
        self._last_pill_check_hour = hour_key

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
            hp_regen = round(hp_max * 0.1, 1)
            hp_lost = round(max(0.0, hp_curr + hp_regen - hp_max), 1)

            hg_curr = float(m.get("hunger_curr", 0) or 0)
            hg_max = float(m.get("hunger_max", 0) or 0)
            hg_regen = round(hg_max * 0.1, 1)
            hg_lost = round(max(0.0, hg_curr + hg_regen - hg_max), 1)

            if hp_lost <= 0 and hg_lost <= 0:
                continue

            parts = [f"💊 <b>Увага! За 5 хв реген під таблеткою ({m.get('username')}).</b>\n"]
            if hp_lost > 0:
                parts.append(
                    f"❤️ <b>ХП:</b> <code>{hp_curr:g}/{hp_max:g}</code> (+{hp_regen:g}/год) — згорить <b>{hp_lost:g} ХП</b>"
                )
            if hg_lost > 0:
                parts.append(
                    f"🍖 <b>Голод:</b> <code>{hg_curr:g}/{hg_max:g}</code> (+{hg_regen:g}/год) — згорить <b>{hg_lost:g} голоду</b>"
                )
            parts.append("\n<i>Не забудь злити реген до XX:00!</i>")
            msg = "\n".join(parts)

            try:
                await self.send_telegram_alert(cid, msg, "https://app.warera.io/battles")
                await asyncio.sleep(0.05)
            except Exception as e:
                logger.error(f"Failed to send pill regen alert to {cid}: {e}")

    def build_contract_alert_message(self, contract: Dict[str, Any], is_focused: bool = False, focused_side: str = "all") -> str:
        reg = contract.get("region", "Невідомий регіон")
        btype = "Війна" if contract.get("type") == "war" else "Повстання"
        side_badge = "🔴 АТАКА" if contract.get("side") == "attacker" else "🛡 ОБОРОНА"
        country = f"{contract.get('flag', '🏳️')} {contract.get('country', 'Unknown')}"
        rate = contract.get("ratePer1k", 0.0)
        pool = contract.get("pool", 0.0)
        r_num = contract.get("roundNumber", 1)
        eta = contract.get("etaMinutes", 0)
        time_str = f"~{eta} хв до кінця" if eta > 0 else "йде зараз"
        sniper_tag = " 🎯 [15–20 хв]" if contract.get("isSniperWindow") else ""

        pool_formatted = f"{pool:,.2f} монет".replace(",", " ")
        header = f"🎯 <b>ФОКУС-БИТВА · Нове Баунті!</b>{sniper_tag}" if is_focused else f"💰 <b>Нове Баунті у битві!</b>{sniper_tag}"
        lines = [
            header,
            "",
            f"⚔️ <b>Битва:</b> {reg} (<i>{btype}</i>)",
            f"🏳️ <b>Сторона:</b> <b>{side_badge}</b> ({country})",
            f"💵 <b>Виплата:</b> <code>{rate} монет / 1k dmg</code>",
            f"🏦 <b>Пул баунті:</b> <code>{pool_formatted}</code>",
            f"⏱ <b>Статус:</b> Раунд #{r_num} • {time_str}"
        ]
        if is_focused:
            lines.append("")
            if focused_side == "attacker":
                lines.append("🎯 <i>Ви відстежуєте цю битву (тільки АТАКА). Баунті противника та інші битви приховані.</i>")
            elif focused_side == "defender":
                lines.append("🎯 <i>Ви відстежуєте цю битву (тільки ОБОРОНА). Баунті противника та інші битви приховані.</i>")
            else:
                lines.append("🎯 <i>Ви відстежуєте цю битву (будь-яке баунті). Інші битви приховані.</i>")
        return "\n".join(lines)

    def build_auction_alert_message(self, auction: Dict[str, Any], clan_potential_dmg: Optional[int] = None) -> str:
        reg = auction.get("region", "Невідомий регіон")
        btype = "Війна" if auction.get("type") == "war" else "Повстання"
        side_badge = "🔴 АТАКА" if auction.get("side") == "attacker" else "🛡 ОБОРОНА"
        country = f"{auction.get('flag', '🏳️')} {auction.get('country', 'Unknown')}"
        budget = auction.get("budget", 0)
        min_dmg = auction.get("minimumDamage", 0)
        rate = auction.get("ratePer1k", 0.0)
        r_num = auction.get("roundNumber", 1)
        mins_left = max(0, int(auction.get("timeRemainingSec", 0) // 60))
        secs_left = max(0, int(auction.get("timeRemainingSec", 0) % 60))
        time_left_str = f"~{mins_left} хв {secs_left} с" if mins_left > 0 else f"{secs_left} с"

        clan_dmg_str = (
            f"<code>~{self.format_dmg(clan_potential_dmg)} dmg</code>"
            if clan_potential_dmg is not None
            else "<i>тимчасово недоступно</i>"
        )

        lines = [
            f"📜 <b>Новий аукціон контракту для підрозділів! ⏱</b>",
            "",
            f"⚔️ <b>Битва:</b> {reg} (<i>{btype}</i> · Раунд #{r_num})",
            f"🏳️ <b>Сторона:</b> <b>{side_badge}</b> ({country})",
            f"💰 <b>Бюджет:</b> <code>{budget:,.2f} монет</code>".replace(",", " "),
            f"🎯 <b>Вимога урону:</b> <code>{self.format_dmg(min_dmg)} dmg</code>",
            f"🛡 <b>Можливий урон клану зараз:</b> {clan_dmg_str}",
            f"💵 <b>Ставка:</b> <code>{rate} монет / 1k dmg</code>",
            f"⏱ <b>До кінця прийому ставок:</b> <b>{time_left_str}</b>",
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

        fire_tag = "🔥 <b>СУПЕР ЛОТ!</b> " if min_dmg < 100_000 else ""

        lines = [
            f"🎯 {fire_tag}<b>Шанс на фіол: {clean_eta} до кінця!</b>",
            f"",
            f"⚔️ <b>Битва:</b> {reg} (<i>{btype}</i>)",
            f"🏳️ <b>Раунд #{r_num}:</b> {att} (<b>{att_pts}</b>) vs {dff} (<b>{def_pts}</b>) / 300 очок",
            f"⏱ <b>До нагородження:</b> <b>~{mins} хвилин</b>",
            f"",
            f"🎁 <b>Мінімальний поріг для фіолу:</b> <code>{self.format_dmg(min_dmg)} dmg</code>",
            f"📦 <b>Предмет на кону:</b> <b>{item_name}</b> (Ранг #{cutoff_rank})",
            f"👤 <b>Останній слот тримає:</b> <code>{holder}</code>",
            f"",
            f"💡 <i>Порада: нанесіть від <b>{self.format_dmg(min_dmg + 1)} dmg</b> прямо зараз, щоб вибити цей слот і забрати фіол!</i>"
        ]
        return "\n".join(lines)

    async def check_battles_cycle(self):
        """Single check cycle of all active battles."""
        if self.is_paused:
            return

        self.last_check_time = time.strftime("%H:%M:%S")
        self.cycle_count += 1

        # Hourly XX:55 pill regen overflow check
        await self._check_pill_regen_overflow()

        try:
            battles = await self.analyzer.get_all_battles_intel(force_refresh=True)
        except Exception as e:
            logger.error(f"Error fetching battles intel: {e}")
            return

        # 0. Check focused battles (bounty & contracts) for completion / ending immediately
        active_battle_ids = {
            b.get("battleId")
            for b in battles
            if b.get("battleId") and b.get("timing", {}).get("status") != "finished"
        }

        async def _cleanup_finished_list(users_map: Dict[str, List[Dict[str, str]]], remove_fn, label: str, menu_cb: str):
            for cid, items in list(users_map.items()):
                for f_info in items:
                    b_id = f_info.get("battle_id")
                    b_name = f_info.get("battle_name") or "Битва"
                    if b_id and b_id not in active_battle_ids:
                        logger.info(f"🏁 Battle {b_id} ({b_name}) finished! Auto-clearing {label} focus for user {cid}")
                        remove_fn(cid, b_id)
                        reset_text = (
                            f"🏁 <b>Битва завершилась!</b>\n\n"
                            f"Битва <b>{b_name}</b> підійшла до кінця.\n"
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

        users_with_focus = self.subscribers_db.get_users_with_focused_battles()
        if users_with_focus:
            await _cleanup_finished_list(users_with_focus, self.subscribers_db.remove_user_focused_battle, "Баунті", "menu_bounties")

        users_with_contracts = self.subscribers_db.get_users_with_contract_battles()
        if users_with_contracts:
            await _cleanup_finished_list(users_with_contracts, self.subscribers_db.remove_user_contract_battle, "Контракти", "menu_auctions")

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
                    url = battle.get("wareraUrl", f"https://app.warera.io/battle/{battle.get('battleId')}")
                    cached_msg: Optional[str] = None

                    for cid in target_chat_ids:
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
                                await self.send_telegram_alert(cid, cached_msg, url)
                                await self._maybe_send_group_ping(cid, "sniper", cached_msg, url)
                                self.alerted_user_rounds.add(user_alert_key)
                                await asyncio.sleep(0.05)  # Telegram broadcast throttling
                            except Exception as e:
                                logger.error(f"Failed to deliver to {cid}: {e}")
                        else:
                            logger.debug(f"Skipping alert for {cid}: min_dmg {min_dmg} > {user_th} or mins {mins_left} > {user_mins}")

        # 2. Process active battle contracts (bounties) for users who opted in or focused
        target_contract_chat_ids = self.subscribers_db.get_contract_chat_ids()
        if target_contract_chat_ids:
            try:
                active_contracts = await self.analyzer.get_active_contracts()
                active_contract_keys = set()

                for c in active_contracts:
                    b_id = c.get("battleId")
                    r_id = c.get("roundId") or "r"
                    side = c.get("side", "")
                    eff = c.get("effectiveAt") or "init"
                    rate = float(c.get("ratePer1k", 0.0) or 0.0)
                    c_key = f"{b_id}_{r_id}_{side}_{eff}_{rate}"
                    active_contract_keys.add(c_key)

                    url = c.get("wareraUrl", f"https://app.warera.io/battle/{b_id}")

                    for cid in target_contract_chat_ids:
                        user_contract_key = f"{c_key}_{cid}"
                        if user_contract_key in self.alerted_user_contracts:
                            continue

                        user_focused_list = self.subscribers_db.get_user_focused_battles(cid)
                        is_focused_user = bool(user_focused_list)
                        matched_focus = next((f for f in user_focused_list if f.get("battle_id") == b_id), None) if is_focused_user else None
                        focused_side = matched_focus.get("side", "all") if matched_focus else "all"

                        if is_focused_user:
                            if not matched_focus:
                                # User is focusing on other battles -> skip to prevent spam!
                                continue
                            if focused_side in ("attacker", "defender") and side != focused_side:
                                logger.debug(f"Skipping bounty alert for {cid}: bounty side '{side}' != focused side '{focused_side}'")
                                continue
                            # In focused battle: ALWAYS notify about ANY bounty on the chosen side!
                            logger.info(f"🎯 Firing FOCUSED bounty alert for {c.get('region')} ({side}) to {cid} (rate: {rate}, side: {focused_side})")
                        else:
                            # User is NOT focusing on a specific battle
                            if not self.subscribers_db.get_user_prefs(cid).get("contract_alerts", False):
                                continue
                            user_min_rate = self.subscribers_db.get_user_min_bounty_rate(cid)
                            if rate < user_min_rate:
                                logger.debug(f"Skipping bounty alert for {cid}: rate {rate} < min {user_min_rate}")
                                continue
                            logger.info(f"💰 Firing bounty alert for {c.get('region')} ({side}) to {cid} (rate: {rate} >= min: {user_min_rate})")

                        msg = self.build_contract_alert_message(c, is_focused=is_focused_user, focused_side=focused_side)

                        kb = [
                            [{"text": "💰 Відкрити баунті на WarEra ↗", "url": url}]
                        ]
                        if is_focused_user:
                            kb.append([
                                {"text": "🔄 Змінити сторону", "callback_data": f"focus_select_side_{b_id}"},
                                {"text": "❌ Зняти фокус", "callback_data": "bounty_unfocus"}
                            ])
                        else:
                            kb.append([{"text": f"🎯 Слідкувати за цією битвою", "callback_data": f"focus_select_side_{b_id}"}])

                        try:
                            await self.send_telegram_alert(
                                cid,
                                msg,
                                url,
                                btn_text="💰 Відкрити баунті на WarEra ↗",
                                reply_markup={"inline_keyboard": kb}
                            )
                            await self._maybe_send_group_ping(cid, "bounty", msg, url, btn_text="💰 Відкрити баунті на WarEra ↗")
                            self.alerted_user_contracts.add(user_contract_key)
                            await asyncio.sleep(0.05)
                        except Exception as e:
                            logger.error(f"Failed to deliver bounty alert to {cid}: {e}")

                # Cleanup old contract keys
                self.alerted_user_contracts = {
                    k for k in self.alerted_user_contracts
                    if any(k.startswith(f"{active_k}_") for active_k in active_contract_keys)
                }
            except Exception as e:
                logger.error(f"Error checking active contracts in worker cycle: {e}")

        # 3. Process active mercenary contract auctions for users who opted in
        target_auction_chat_ids = self.subscribers_db.get_auction_chat_ids()
        if target_auction_chat_ids:
            try:
                active_auctions = await self.analyzer.get_active_contract_auctions()
                active_auction_ids = {a["auctionId"] for a in active_auctions if a.get("auctionId")}
                clan_potential_dmg = await self._get_clan_potential_damage() if active_auctions else None

                for a in active_auctions:
                    a_id = a.get("auctionId")
                    if not a_id:
                        continue
                    a_bid = a.get("battleId")
                    a_side = a.get("side", "")
                    budget = float(a.get("budget", 0.0) or 0.0)
                    url = a.get("wareraUrl", f"https://app.warera.io/battle/{a_bid}")
                    cached_auction_msg: Optional[str] = None

                    for cid in target_auction_chat_ids:
                        user_auction_key = f"{a_id}_{cid}"
                        if user_auction_key in self.alerted_user_auctions:
                            continue

                        user_contract_battles = self.subscribers_db.get_user_contract_battles(cid)
                        if user_contract_battles:
                            matched_cb = next((cb for cb in user_contract_battles if cb.get("battle_id") == a_bid), None)
                            if not matched_cb:
                                continue
                            cb_side = matched_cb.get("side", "all")
                            if cb_side in ("attacker", "defender") and a_side and a_side != cb_side:
                                continue
                        else:
                            if not self.subscribers_db.get_user_prefs(cid).get("auction_alerts", False):
                                continue
                            user_min_budget = self.subscribers_db.get_user_min_contract_budget(cid)
                            if budget < user_min_budget:
                                logger.debug(f"Skipping auction {a_id} for {cid}: budget {budget} < min {user_min_budget}")
                                continue

                        if cached_auction_msg is None:
                            cached_auction_msg = self.build_auction_alert_message(a, clan_potential_dmg=clan_potential_dmg)

                        logger.info(f"📢 Firing auction alert {a_id} to {cid} (budget: {budget})")
                        try:
                            await self.send_telegram_alert(cid, cached_auction_msg, url, btn_text="📝 Відкрити аукціон у грі ↗")
                            await self._maybe_send_group_ping(cid, "auction", cached_auction_msg, url, btn_text="📝 Відкрити аукціон у грі ↗")
                            self.alerted_user_auctions.add(user_auction_key)
                            await asyncio.sleep(0.05)
                        except Exception as e:
                            logger.error(f"Failed to deliver auction alert to {cid}: {e}")

                # Cleanup old auction keys
                self.alerted_user_auctions = {
                    k for k in self.alerted_user_auctions
                    if any(k.startswith(f"{aid}_") for aid in active_auction_ids)
                }
            except Exception as e:
                logger.error(f"Error checking contract auctions in worker cycle: {e}")

    async def start(self):
        """Main loop of the background sniper worker."""
        if self.is_running:
            return
        self.is_running = True
        logger.info(f"WarEra Battle Sniper Worker started (poll interval: {self.check_interval}s).")
        try:
            while self.is_running:
                try:
                    await self.check_battles_cycle()
                except Exception as e:
                    logger.error(f"Unexpected error in BattleSniperWorker loop: {e}")
                await asyncio.sleep(self.check_interval)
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
