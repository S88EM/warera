"""Offline unit tests for compact OG drop previews, rounded badge PNG renderer, and single-dot push headers."""

import asyncio
import importlib
from io import BytesIO
import os
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

import config
import equipment_dashboard
import ha_launcher
from battle_sniper_worker import BattleSniperWorker
from equipment_data import resolve_drop_preview_url
from subscribers_db import SubscribersDB


def test_drop_push_headers_have_single_rarity_dot(tmp_path):
    db = SubscribersDB(storage_path=str(tmp_path / "subs.json"))
    with patch("battle_sniper_worker.get_shared_subscribers_db", return_value=db):
        worker = BattleSniperWorker(check_interval=50, dedup_path=str(tmp_path / "dedup.json"))

    battle_t4 = {
        "region": {"name": "Eastern Anatolia"},
        "type": "war",
        "round": {"number": 2},
        "timing": {"minutesLeft": 15, "formattedEta": "~15 хв"},
        "roundCutoff": {
            "has_purple": True,
            "min_damage_for_purple": 50_000,  # < 100k previously triggered redundant 🔴
            "cutoff_rank": 12,
            "last_purple_item": {"name": "Шолом T4 (Фіол)"},
            "last_purple_player": {"username": "Holder"},
        },
        "battleCutoff": {"has_purple": False},
    }
    t4_msg = worker.build_alert_message(battle_t4)
    assert t4_msg.startswith("🟣 <b>ФІОЛЕТОВИЙ ДРОП • Eastern Anatolia</b>\n")
    assert "🟣 🔴" not in t4_msg

    t5_msg = worker.build_tier_drop_alert_message(
        battle_t4, "t5", {"side": "merged", "min_damage": 250_000, "eta_minutes": 18}, user_limit=350_000
    )
    assert t5_msg.startswith("🟡 <b>ЛЕГЕНДАРНИЙ ДРОП • Eastern Anatolia</b>\n")
    assert "🟡 🔴" not in t5_msg

    t6_msg = worker.build_tier_drop_alert_message(
        battle_t4, "t6", {"side": "merged", "min_damage": 900_000, "eta_minutes": 20}, user_limit=1_000_000
    )
    assert t6_msg.startswith("🔴 <b>МІФІЧНИЙ ДРОП • Eastern Anatolia</b>\n")


def test_drop_preview_and_icon_endpoints_and_auth_exemption(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bot.example.com")
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "https://bot.example.com")
    monkeypatch.setattr(config, "DASHBOARD_API_TOKEN", "top-secret-token")

    async def _run():
        app = equipment_dashboard.create_app()
        async with TestClient(TestServer(app)) as client:
            # 1. Valid OG preview works unauthenticated
            r_og = await client.get("/preview/drop/t4/gloves")
            assert r_og.status == 200
            assert "text/html" in r_og.headers.get("Content-Type", "")
            body = await r_og.text()
            assert 'name="twitter:card" content="summary"' in body
            assert 'property="og:image" content="https://bot.example.com/api/drop-icon/t4/gloves.png"' in body
            assert 'property="og:image:width" content="256"' in body
            assert 'property="og:image:height" content="256"' in body

            # 2. Valid badge PNG returns 256x256 PNG unauthenticated
            r_png = await client.get("/api/drop-icon/t4/gloves.png")
            assert r_png.status == 200
            assert r_png.headers.get("Content-Type") == "image/png"
            raw = await r_png.read()
            with Image.open(BytesIO(raw)) as im:
                assert im.size == (256, 256)
                assert im.format == "PNG"

            # 3. Invalid tier/slug rejected with 400/404
            assert (await client.get("/api/drop-icon/t9/gloves.png")).status in (400, 404)
            assert (await client.get("/api/drop-icon/t4/..%2Fsecret.png")).status in (400, 404)
            assert (await client.get("/preview/drop/t1/gloves")).status in (400, 404)

            # 4. Protected POST endpoint still requires token
            r_post = await client.post("/api/control", json={"action": "pause"})
            assert r_post.status == 401

    asyncio.run(_run())


def test_resolve_drop_preview_url_and_ha_launcher(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://mace.example.com/")
    assert resolve_drop_preview_url("t4", "gloves4") == "https://mace.example.com/preview/drop/t4/gloves"
    assert resolve_drop_preview_url("t5", "tank") == "https://mace.example.com/preview/drop/t5/tank"
    assert resolve_drop_preview_url("t6", None) == "https://mace.example.com/preview/drop/t6/case"

    monkeypatch.setenv("PUBLIC_BASE_URL", "")
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "")
    assert resolve_drop_preview_url("t4", "gloves4") is None
    assert BattleSniperWorker.build_drop_icon_preview("t4", "gloves4") is None

    # Verify ha_launcher injects PUBLIC_BASE_URL before config reload
    env_backup = os.environ.copy()
    try:
        ha_launcher.apply_configuration({"public_base_url": "https://ha.example.com/"})
        assert os.environ["PUBLIC_BASE_URL"] == "https://ha.example.com/"
        assert config.PUBLIC_BASE_URL == "https://ha.example.com"
    finally:
        os.environ.clear()
        os.environ.update(env_backup)
        importlib.reload(config)
