"""Regression tests for Home Assistant launcher config loading order."""

import importlib
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
API_DIR = ROOT_DIR / "api"
SUITE_DIR = ROOT_DIR / "warera_suite"
for p in (str(API_DIR), str(SUITE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import config
import ha_launcher
from sniper_bot import SniperBotController


def test_ha_launcher_reloads_config_after_applying_options(monkeypatch, tmp_path):
    """Even if config was imported earlier with empty env defaults, apply_configuration must refresh it."""
    monkeypatch.setenv("TELEGRAM_SNIPER_BOT_TOKEN", "")
    monkeypatch.setenv("SNIPER_BOT_TOKEN", "")
    monkeypatch.setenv("SNIPER_BOT_PASSWORD", "")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "")
    monkeypatch.setenv("DONATION_MONITOR_ENABLED", "false")
    monkeypatch.setenv("WARERA_DATA_DIR", str(tmp_path))

    # Simulate early import with empty environment
    reloaded = importlib.reload(config)
    assert not reloaded.TELEGRAM_SNIPER_BOT_TOKEN
    assert not reloaded.SNIPER_BOT_PASSWORD
    assert reloaded.TELEGRAM_CHAT_IDS == []
    assert reloaded.DONATION_MONITOR_ENABLED is False

    opts = {
        "telegram_sniper_bot_token": "123456:FAKE_TOKEN_FOR_TEST",
        "sniper_bot_password": "secret-test-password",
        "telegram_chat_id": "111, 222",
        "donation_monitor_enabled": True,
    }
    env_backup = os.environ.copy()
    try:
        ha_launcher.apply_configuration(opts)

        assert config.TELEGRAM_SNIPER_BOT_TOKEN == "123456:FAKE_TOKEN_FOR_TEST"
        assert config.SNIPER_BOT_PASSWORD == "secret-test-password"
        assert config.TELEGRAM_CHAT_IDS == ["111", "222"]
        assert config.DONATION_MONITOR_ENABLED is True

        with patch("sniper_bot.get_shared_subscribers_db"):
            bot = SniperBotController()
        assert bot.token == "123456:FAKE_TOKEN_FOR_TEST"
        assert bot.password == "secret-test-password"
    finally:
        # Restore exact environment and config module state after test
        os.environ.clear()
        os.environ.update(env_backup)
        importlib.reload(config)


def test_ha_launcher_main_loads_options_before_importing_config():
    """Guard source ordering in ha_launcher.main() so config is not imported before env population."""
    source = (SUITE_DIR / "ha_launcher.py").read_text(encoding="utf-8")
    main_body = source.split("async def main():", 1)[1]
    pos_load = main_body.index("load_ha_options()")
    pos_apply = main_body.index("apply_configuration(opts)")
    pos_import = main_body.index("import config")
    assert pos_load < pos_apply < pos_import
