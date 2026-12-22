import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import bot_formatter
import config
import equipment_dashboard
import telegram_base
from combat_calculator import CombatDamageCalculator
from combat_constants import (
    ARMOR_SOFTCAP_K,
    MIN_HP_COST_PER_HIT,
    classify_pill_status,
    compute_strategy_economics,
    simulate_combat_metrics,
)
from equipment_data import detect_equipped_tier
from gear_optimizer import GearOptimizer
from telegram_base import TelegramSender, escape_html, format_int, pluralize_uk, split_telegram_message
from template_loader import get_template


def test_combat_ssot_armor_clamp_and_no_double_overflow():
    assert ARMOR_SOFTCAP_K == 32.0
    assert MIN_HP_COST_PER_HIT == 0.50

    # Extreme armor/dodge clamps at MIN_HP_COST_PER_HIT (0.50, not legacy 0.20)
    _, hp_cost, _, _, _, _ = simulate_combat_metrics(
        base_atk=100, curr_prec=100, curr_crit_ch=0, curr_crit_dmg=100,
        curr_armor_stat=500, curr_dodge_stat=500, rank_mult=1.0, battle_mult=1.0, ammo_mult=1.0,
    )
    assert hp_cost == MIN_HP_COST_PER_HIT

    # CombatDamageCalculator delegates to SSOT (no double-counting atk_overflow)
    skills = {
        "precision": {"value": 110},  # +10 overflow -> +40 atk inside SSOT
        "criticalChance": {"value": 0},
        "criticalDamages": {"value": 100},
        "armor": {"value": 0},
        "dodge": {"value": 0},
    }
    avg_calc, hp_calc, *_ = CombatDamageCalculator._simulate_tier_combat(
        skills=skills, base_atk=100, atk_overflow=40.0, rank_mult=1.0, battle_mult=1.0,
        w_atk=0, w_crit_ch=0, h_crit_dmg=0, c_armor=0, p_armor=0, b_dodge=0, g_prec=0, ammo_bonus_pct=0,
    )
    avg_ssot, hp_ssot, *_ = simulate_combat_metrics(
        base_atk=100, curr_prec=110, curr_crit_ch=0, curr_crit_dmg=100,
        curr_armor_stat=0, curr_dodge_stat=0, rank_mult=1.0, battle_mult=1.0, ammo_mult=1.0,
    )
    assert avg_calc == pytest.approx(round(avg_ssot, 1))
    assert hp_calc == pytest.approx(round(hp_ssot, 2))

    # GearOptimizer delegates to exact same simulator
    avg_opt, hp_opt, *_ = GearOptimizer._simulate_combat_metrics(
        base_atk=100, curr_prec=110, curr_crit_ch=0, curr_crit_dmg=100,
        curr_armor_stat=0, curr_dodge_stat=0, rank_mult=1.0, battle_mult=1.0, ammo_mult=1.0,
        w_atk=0, w_crit_ch=0, h_crit_dmg=0, g_prec=0, c_arm=0, p_arm=0, b_ddg=0,
    )
    assert avg_opt == avg_ssot
    assert hp_opt == hp_ssot


def test_detect_equipped_tier_t6_low_rolls():
    # Low-roll T6 Jet (atk=221, crit=41) must NOT be misclassified as T5 Tank
    tier, code, _, rarity = detect_equipped_tier("weapon", 221, 41)
    assert (tier, code, rarity) == (6, "jet", "mythic")

    # T6 Helmet at exact metadata minimum (121)
    h_tier, h_code, _, _ = detect_equipped_tier("helmet", 121)
    assert (h_tier, h_code) == (6, "helmet6")

    # T5 Tank minimum
    t_tier, t_code, _, _ = detect_equipped_tier("weapon", 141, 26)
    assert (t_tier, t_code) == (5, "tank")


def test_classify_pill_status_respects_expiry():
    now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    past = (now - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    future = (now + timedelta(hours=2)).isoformat().replace("+00:00", "Z")

    # Expired buffEndAt must classify as READY, not ACTIVE
    st_exp, _, _ = classify_pill_status({"buffCodes": ["cocain"], "buffEndAt": past}, now, buff_pct=60.0)
    assert st_exp == "READY"

    # Active future buffEndAt -> ACTIVE
    st_act, _, _ = classify_pill_status({"buffCodes": ["cocain"], "buffEndAt": future}, now, buff_pct=60.0)
    assert st_act == "ACTIVE"

    # Active future debuffEndAt -> COOLDOWN
    st_cd, _, _ = classify_pill_status({"debuffCodes": ["cocain"], "debuffEndAt": future}, now, debuff_pct=60.0)
    assert st_cd == "COOLDOWN"


def test_telegram_sender_thread_splitting_retry_and_logging(caplog):
    # HTML-safe split keeps <b> balanced
    long_html = "<b>" + ("Рядок звіту з даними\n" * 260) + "</b>"
    chunks = split_telegram_message(long_html, max_len=4096, parse_mode="HTML")
    assert len(chunks) >= 2
    assert all(len(c) <= 4096 for c in chunks)
    assert chunks[0].startswith("<b>") and chunks[0].endswith("</b>")
    assert chunks[1].startswith("<b>") and chunks[1].endswith("</b>")

    sent_payloads = []
    sleeps = []

    async def fake_sleep(s):
        sleeps.append(s)

    async def _run():
        r429 = MagicMock(status_code=429)
        r429.json.return_value = {"parameters": {"retry_after": 0.5}}
        r200 = MagicMock(status_code=200)
        r200.json.return_value = {"result": {"message_id": 42}}
        r400 = MagicMock(status_code=400, text="bad")
        r400.json.return_value = {"description": "Bad Request: can't parse entities"}

        mock_http = MagicMock(is_closed=False)

        async def fake_post(url, json=None):
            sent_payloads.append(json)
            if len(sent_payloads) == 1:
                return r429
            if len(sent_payloads) == 2:
                return r200
            return r400

        mock_http.post = AsyncMock(side_effect=fake_post)
        sender = TelegramSender(token="12345:SECRET_TOKEN_XYZ")
        sender._http_client = mock_http

        with patch.object(telegram_base.asyncio, "sleep", side_effect=fake_sleep):
            msg_id = await sender.send_message("-1001", "Привіт", message_thread_id=77)
            assert msg_id == 42
            err_id = await sender.send_message("-1001", "Зламаний HTML")
            assert err_id is None

    with caplog.at_level("ERROR"):
        asyncio.run(_run())

    assert sent_payloads[0]["message_thread_id"] == 77
    assert sleeps == [0.5]
    # Must log description and never leak token
    assert "Bad Request" in caplog.text
    assert "SECRET_TOKEN_XYZ" not in caplog.text


def test_escaping_copy_and_pluralization():
    assert escape_html('<a "b">&c') == "&lt;a &quot;b&quot;&gt;&amp;c"
    assert format_int(75000) == "75 000"
    assert pluralize_uk(1, "битва", "битви", "битв") == "битва"
    assert pluralize_uk(3, "битва", "битви", "битв") == "битви"
    assert pluralize_uk(5, "битва", "битви", "битв") == "битв"

    fake_db = MagicMock()
    fake_db.get_user_prefs.return_value = {"sniper_alerts": True}
    fake_db.get_user_threshold.return_value = 75000
    fake_db.get_user_sniper_minutes.return_value = 10
    fake_db.get_user_tier_settings.side_effect = lambda _cid, tier: (
        {"enabled": False, "max_damage": 350000, "minutes": 20}
        if tier == "t5"
        else {"enabled": False, "max_damage": 1000000, "minutes": 25}
    )
    fake_db.is_quiet_hours_enabled.return_value = False
    txt = bot_formatter.build_sniper_menu_text(fake_db, "123")
    assert "15–10" not in txt
    assert "≤ <code>10 хв</code>" in txt


def test_refresh_live_gear_prices_updates_economics():
    opt_result = {
        "target_damage": 2_000_000.0,
        "best_strategy": {
            "roll_quality": 0.50,
            "ammo_cost": 10.0,
            "food_cost": 5.0,
            "pill_cost": 20.0,
            "scrap_recovery_value": 15.0,
            "case_recovery_value": 5.0,
            "build_slots": [{"slot": "weapon", "item_code": "sniper", "qty_needed": 2, "unit_price": 40.0, "total_price": 80.0}],
        },
        "strategies": [],
    }
    mock_client = MagicMock()
    mock_client.get_equipment_offers = AsyncMock(return_value=[{"price": 50.0}])

    with patch("market_cache.save_market_cheapest_cache"):
        asyncio.run(equipment_dashboard._refresh_live_gear_prices(mock_client, opt_result, GearOptimizer))

    bs = opt_result["best_strategy"]
    # New total: 2*50 + 10 + 5 + 20 = 135; recovery = 20 -> net_cost = 115
    assert bs["grand_total_cost"] == 135.0
    assert bs["net_cost"] == 115.0
    assert bs["net_profit"] == -115.0
    assert bs["cost_per_1m"] == 57.5


def test_templates_and_config_consolidation():
    get_template.cache_clear()
    for name in ("clan.html", "battles.html", "league.html"):
        rendered = get_template(name)
        assert "escapeHtml" in rendered
        assert "/market" not in rendered

    league_html = get_template("league.html")
    assert "remaining_hours == null" in league_html

    for attr in (
        "MY_CLAN_ID",
        "MY_COUNTRY_ID",
        "SNIPER_WINDOW_MINUTES",
        "WARERA_ACTIVE_CONTRACT_FILE",
        "WARERA_COUNTRY_DONATIONS_FILE",
        "TRUSTED_INGRESS_IPS",
    ):
        assert hasattr(config, attr), f"Missing {attr} in api/config.py"
