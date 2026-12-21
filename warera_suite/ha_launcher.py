"""
Home Assistant Add-on Supervisor & Master Launcher for WarEra Suite.
Reads /data/options.json from Home Assistant OS, exports configuration,
and orchestrates background scanners and the Ingress web dashboard.
"""

import asyncio
import json
import os
import shutil
import signal
import sys
import time
from pathlib import Path
from threading import Thread
from dotenv import load_dotenv

# Ensure UTF-8 output
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Add app paths to sys.path
BASE_DIR = Path(__file__).parent.resolve()
APP_DIR = BASE_DIR.parent.resolve()

# Add app paths to sys.path (prioritize root api for single source of truth in local dev)
search_paths = [str(APP_DIR / "api"), str(BASE_DIR / "api"), str(APP_DIR), str(BASE_DIR)]
for p in search_paths:
    if os.path.exists(p) and p not in sys.path:
        sys.path.insert(0, p)

# Pre-load local .env files if present (fallbacks)
for env_file in [BASE_DIR / ".env", BASE_DIR / "api" / ".env", Path("/data/.env")]:
    if env_file.exists():
        load_dotenv(env_file, override=False)


def load_ha_options() -> dict:
    """
    Reads Home Assistant configuration from /data/options.json with multi-layer persistence:
    1. /data/options.json (HA Supervisor native storage)
    2. /data/saved_config.json (launcher persistent backup in /data)
    3. Environment / .env fallbacks
    """
    opts = {}
    options_file = Path("/data/options.json")
    backup_file = Path("/data/saved_config.json")

    # 1. Load backup first if present
    if backup_file.exists():
        try:
            with open(backup_file, "r", encoding="utf-8") as f:
                saved = json.load(f)
                if isinstance(saved, dict):
                    opts.update(saved)
                    print(f"[HA Launcher] 💾 Завантажено збережені налаштування з {backup_file}")
        except Exception:
            pass

    # 2. Merge with HA options.json
    if options_file.exists():
        try:
            with open(options_file, "r", encoding="utf-8") as f:
                ha_opts = json.load(f)
                if isinstance(ha_opts, dict):
                    for k, v in ha_opts.items():
                        if v not in (None, ""):
                            opts[k] = v
                        elif k not in opts:
                            opts[k] = v
                    print(f"[HA Launcher] Зчитано конфігурацію з /data/options.json ({len(ha_opts)} параметрів)")
        except Exception as e:
            print(f"[HA Launcher] Помилка зчитування /data/options.json: {e}")

    # 3. Fallback to default credentials from environment if fields are empty
    fallbacks = {
        "telegram_bot_token": os.getenv("TELEGRAM_BOT_TOKEN", ""),
        "telegram_sniper_bot_token": os.getenv("TELEGRAM_SNIPER_BOT_TOKEN", ""),
        "sniper_bot_password": os.getenv("SNIPER_BOT_PASSWORD", ""),
        "telegram_chat_id": os.getenv("TELEGRAM_CHAT_ID", ""),
        "warera_api_key": os.getenv("WARERA_API_KEY", ""),
        "warera_cookie": os.getenv("WARERA_COOKIE", ""),
        "warera_x_vid": os.getenv("WARERA_X_VID", ""),
        "warera_x_gr": os.getenv("WARERA_X_GR", ""),
        "warera_proxy": os.getenv("WARERA_PROXY", ""),
    }

    for k, v in fallbacks.items():
        if v and not opts.get(k):
            opts[k] = v

    # 4. Save to persistent backup file in /data
    if Path("/data").exists():
        try:
            with open(backup_file, "w", encoding="utf-8") as f:
                json.dump(opts, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    return opts


def apply_configuration(opts: dict):
    """Maps Home Assistant options into environment variables."""
    mapping = {
        "warera_api_key": "WARERA_API_KEY",
        "warera_cookie": "WARERA_COOKIE",
        "warera_x_vid": "WARERA_X_VID",
        "warera_x_gr": "WARERA_X_GR",
        "warera_proxy": "WARERA_PROXY",
        "telegram_bot_token": "TELEGRAM_BOT_TOKEN",
        "telegram_sniper_bot_token": "TELEGRAM_SNIPER_BOT_TOKEN",
        "sniper_bot_password": "SNIPER_BOT_PASSWORD",
        "telegram_chat_id": "TELEGRAM_CHAT_ID",
        "equipment_scan_interval": "EQUIPMENT_SCAN_INTERVAL",
        "pricing_mode": "PRICING_MODE",
        "min_discount_pct": "EQUIPMENT_MIN_DISCOUNT",
        "god_roll_threshold": "EQUIPMENT_GOD_ROLL_THRESHOLD",
        "sniper_max_damage": "SNIPER_MAX_DAMAGE",
        "donation_country_id": "DONATION_COUNTRY_ID",
        "donation_mu_id": "DONATION_MU_ID",
        "donation_report_chat_id": "DONATION_REPORT_CHAT_ID",
        "donation_report_thread_id": "DONATION_REPORT_THREAD_ID",
        "donation_poll_interval_minutes": "DONATION_POLL_INTERVAL_MINUTES",
        "donation_report_timezone": "DONATION_REPORT_TIMEZONE",
    }

    for opt_key, env_key in mapping.items():
        if opt_key in opts and opts[opt_key] not in (None, ""):
            val = str(opts[opt_key]).strip()
            if val:
                os.environ[env_key] = val

    # Telegram alerts toggle
    enable_tg = opts.get("enable_telegram_alerts", True)
    os.environ["ENABLE_TELEGRAM_ALERTS"] = "true" if enable_tg else "false"

    # Equipment scanner toggle
    enable_equip = bool(opts.get("enable_equipment_scanner", True))
    os.environ["ENABLE_EQUIPMENT_SCANNER"] = "true" if enable_equip else "false"

    # Proxy scope toggle
    proxy_market_only = bool(opts.get("proxy_market_only", False))
    os.environ["PROXY_MARKET_ONLY"] = "true" if proxy_market_only else "false"

    # Donation monitor toggle
    donation_enabled = bool(opts.get("donation_monitor_enabled", False))
    os.environ["DONATION_MONITOR_ENABLED"] = "true" if donation_enabled else "false"

    # Equipment qualities toggles
    qualities = []
    if opts.get("monitor_mythic", True):
        qualities.append("mythic")
    if opts.get("monitor_legendary", True):
        qualities.append("legendary")
    if opts.get("monitor_epic", True):
        qualities.append("epic")
    if opts.get("monitor_rare", True):
        qualities.append("rare")
    if opts.get("monitor_uncommon", False):
        qualities.append("uncommon")
    if opts.get("monitor_common", False):
        qualities.append("common")
    if not qualities:
        qualities = ["mythic", "legendary", "epic", "rare"]

    os.environ["EQUIPMENT_QUALITIES"] = ",".join(qualities)
    try:
        from equipment_data import get_items_for_qualities
        items = get_items_for_qualities(qualities)
        os.environ["EQUIPMENT_TO_MONITOR"] = ",".join(items)
    except Exception:
        pass

    # Persistent database handling in /data
    try:
        from data_manager import get_data_file
        target_db = get_data_file("market_history.db")
        if target_db.exists():
            os.environ["MARKET_DB_PATH"] = str(target_db)
            print(f"[HA Launcher] 💾 Базу даних market_history.db успішно ініціалізовано: {target_db}")
    except Exception as e:
        print(f"[HA Launcher] ⚠️ Не вдалося ініціалізувати базу даних через data_manager: {e}")

    os.environ["WEB_DASHBOARD_HOST"] = "0.0.0.0"
    os.environ["WEB_DASHBOARD_PORT"] = "8080"


async def main():
    print("=" * 65)
    print("🚀 Запуск Home Assistant Add-on: WarEra Suite v1.7.6")
    print("=" * 65)

    opts = load_ha_options()
    apply_configuration(opts)

    enable_web = opts.get("enable_web_dashboard", True)
    enable_equip = opts.get("enable_equipment_scanner", True)
    enable_sniper = opts.get("enable_battle_sniper", True)
    enable_tg = opts.get("enable_telegram_alerts", True)
    pricing_mode = os.environ.get("PRICING_MODE", "live")
    equip_interval = os.environ.get("EQUIPMENT_SCAN_INTERVAL", "1")
    qualities_str = os.environ.get("EQUIPMENT_QUALITIES", "mythic,legendary,epic,rare")

    print(f"[HA Launcher] 🌐 Web Dashboard (Ingress): {'Увімкнено' if enable_web else 'Вимкнено'}")
    print(f"[HA Launcher] ⚔️ Сканер спорядження (Equipment Scanner): {'Увімкнено' if enable_equip else 'Вимкнено'} (режим {pricing_mode}, інтервал {equip_interval}с)")
    print(f"[HA Launcher] 💎 Активні якості: {qualities_str}")
    sniper_token = os.environ.get("TELEGRAM_SNIPER_BOT_TOKEN", "")
    max_dmg = os.environ.get("SNIPER_MAX_DAMAGE", "75000")
    print(f"[HA Launcher] 📱 Telegram сповіщення ринку: {'Увімкнено' if enable_tg else 'Вимкнено'}")
    print(f"[HA Launcher] 🎯 Sniper Telegram Bot (для клану): {'Увімкнено' if sniper_token else 'Очікує на токен'}")
    print(f"[HA Launcher] 🎯 Поріг снайпінгу фіолу: ≤ {max_dmg} dmg (відсіювання вище)")
    bot_pwd = os.environ.get("SNIPER_BOT_PASSWORD", "")
    print(f"[HA Launcher] 🔒 Захист снайпер-бота паролем: {'Увімкнено (пароль встановлено)' if bot_pwd else 'Вимкнено (вільний доступ)'}")
    warera_proxy = os.environ.get("WARERA_PROXY", "").strip()
    require_proxy = bool(opts.get("require_proxy", False))
    proxy_market_only = bool(opts.get("proxy_market_only", False))
    if warera_proxy:
        masked_proxy = warera_proxy.split("@")[-1] if "@" in warera_proxy else warera_proxy
        scope_label = "ТІЛЬКИ сканер маркета (api6 + Cookies); офіційне API напряму" if proxy_market_only else "УСІ запити до WarEra API"
        print(f"[HA Launcher] 🛡️ WarEra API проксі: Увімкнено ({masked_proxy}) | Режим: {scope_label}")
        import httpx

        direct_ip = None
        if proxy_market_only:
            try:
                async with httpx.AsyncClient(proxy=None, trust_env=False, timeout=10.0) as d_client:
                    d_resp = await d_client.get("https://api.ipify.org?format=json")
                    d_resp.raise_for_status()
                    direct_ip = d_resp.json().get("ip", "unknown")
                print(f"[HA Launcher] 🏠 Офіційне API (API Key, напряму): {direct_ip}")
            except Exception as e:
                print(f"[HA Launcher] ⚠️ Не вдалося визначити прямий IP: {e}")

        try:
            async with httpx.AsyncClient(proxy=warera_proxy, trust_env=False, timeout=10.0) as p_client:
                resp = await p_client.get("https://api.ipify.org?format=json")
                resp.raise_for_status()
                outbound_ip = resp.json().get("ip", "unknown")
            if proxy_market_only:
                print(f"[HA Launcher] 🛡️ Маркет (Cookies, через проксі): {outbound_ip}")
            else:
                print(f"[HA Launcher] 🌍 Перевірений вихідний IP через проксі: {outbound_ip}")
            if require_proxy and direct_ip and outbound_ip == direct_ip:
                print("[HA Launcher] ❌ [Kill Switch] IP проксі збігається з прямим IP! Запуск скасовано.")
                sys.exit(1)
        except Exception as e:
            print(f"[HA Launcher] ⚠️ Не вдалося перевірити проксі: {e}")
            if require_proxy:
                print("[HA Launcher] ❌ [Kill Switch] Проксі не відповідає! Запуск скасовано, щоб не світити реальний IP.")
                sys.exit(1)
    else:
        print("[HA Launcher] 🌐 WarEra API проксі: Вимкнено (пряме підключення)")
        if require_proxy:
            print("[HA Launcher] ❌ [Kill Switch] Проксі не налаштовано, а require_proxy=true! Запуск скасовано.")
            sys.exit(1)
    print("-" * 65)

    from orchestrator import TaskOrchestrator

    orchestrator = TaskOrchestrator(
        enable_market=enable_equip,
        enable_sniper=enable_sniper,
        enable_clan_tracker=True,
        enable_market_bot=enable_tg,
        enable_sniper_bot=bool(sniper_token),
        enable_web=enable_web,
        web_host="0.0.0.0",
        web_port=8080,
    )

    try:
        await orchestrator.run()
    except asyncio.CancelledError:
        print("[HA Launcher] Отримано сигнал зупинки.")


if __name__ == "__main__":
    asyncio.run(main())
