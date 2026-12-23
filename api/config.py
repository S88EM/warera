import os
from pathlib import Path
from typing import List, Optional
from dotenv import load_dotenv

from equipment_data import get_items_for_qualities, DEFAULT_ACTIVE_QUALITIES, ALL_QUALITIES

# Load .env if present
load_dotenv()

BASE_DIR = Path(__file__).parent

# Application Versioning
APP_VERSION = "b.0001.178"

# Load API key from API_key.txt if present
def get_api_key() -> str:
    env_key = os.getenv("WARERA_API_KEY")
    if env_key:
        return env_key.strip()
    key_file = BASE_DIR / "API_key.txt"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip()
    return ""

API_KEY: str = get_api_key()
API_BASE_URL: str = os.getenv("WARERA_API_BASE_URL", "https://api2.warera.io/trpc")
SYNC_API_BASE_URL: str = os.getenv("WARERA_SYNC_API_BASE_URL", "https://api2.warera.io/trpc")
WARERA_PROXY: str = os.getenv("WARERA_PROXY", "").strip()
PROXY_MARKET_ONLY: bool = os.getenv("PROXY_MARKET_ONLY", "false").lower() in ("true", "1", "yes")


def get_warera_proxy() -> Optional[str]:
    proxy = os.getenv("WARERA_PROXY", WARERA_PROXY).strip()
    return proxy or None


def is_proxy_market_only() -> bool:
    raw = os.getenv("PROXY_MARKET_ONLY")
    if raw is not None:
        return raw.strip().lower() in ("true", "1", "yes")
    return PROXY_MARKET_ONLY


def get_api_proxy() -> Optional[str]:
    """Proxy for official API (get_client). None when proxy_market_only is enabled."""
    if is_proxy_market_only():
        return None
    return get_warera_proxy()


def get_market_proxy() -> Optional[str]:
    """Proxy for session-based equipment market scanner (get_equip_client / api6)."""
    return get_warera_proxy()

# Session authentication for Equipment & Weapon Market
DEFAULT_COOKIE = ''
WARERA_COOKIE: str = os.getenv("WARERA_COOKIE", DEFAULT_COOKIE)
WARERA_X_VID: str = os.getenv("WARERA_X_VID", "")
WARERA_X_GR: str = os.getenv("WARERA_X_GR", "")
WARERA_EQUIPMENT_API_URL: str = os.getenv("WARERA_EQUIPMENT_API_URL", "https://api6.warera.io/trpc")

# Equipment scanner settings
ENABLE_EQUIPMENT_SCANNER: bool = os.getenv("ENABLE_EQUIPMENT_SCANNER", "true").lower() in ("true", "1", "yes")
EQUIPMENT_SCAN_INTERVAL: int = int(os.getenv("EQUIPMENT_SCAN_INTERVAL", "30"))


def is_equipment_scanner_enabled() -> bool:
    raw = os.getenv("ENABLE_EQUIPMENT_SCANNER")
    if raw is not None:
        return raw.strip().lower() in ("true", "1", "yes")
    return ENABLE_EQUIPMENT_SCANNER
EQUIPMENT_MIN_DISCOUNT: float = float(os.getenv("EQUIPMENT_MIN_DISCOUNT", "5.0"))
EQUIPMENT_GOD_ROLL_THRESHOLD: float = float(os.getenv("EQUIPMENT_GOD_ROLL_THRESHOLD", "80.0"))

# Web Dashboard settings (Ingress / Local UI)
WEB_DASHBOARD_HOST: str = os.getenv("WEB_DASHBOARD_HOST", "0.0.0.0")
WEB_DASHBOARD_PORT: int = int(os.getenv("WEB_DASHBOARD_PORT", "8080"))
ENABLE_WEB_DASHBOARD: bool = os.getenv("ENABLE_WEB_DASHBOARD", "true").lower() in ("true", "1", "yes")

# Active equipment qualities / rarities to monitor
DEFAULT_EQUIPMENT_QUALITIES: List[str] = DEFAULT_ACTIVE_QUALITIES

def get_configured_qualities() -> List[str]:
    raw = os.getenv("EQUIPMENT_QUALITIES", "mythic,legendary,epic,rare")
    res = [q.strip().lower() for q in raw.split(",") if q.strip()]
    return res or DEFAULT_EQUIPMENT_QUALITIES

EQUIPMENT_QUALITIES: List[str] = get_configured_qualities()

def get_configured_equipment() -> List[str]:
    raw = os.getenv("EQUIPMENT_TO_MONITOR", "")
    if raw.strip():
        return [item.strip() for item in raw.split(",") if item.strip()]
    return get_items_for_qualities(EQUIPMENT_QUALITIES)

EQUIPMENT_TO_MONITOR: List[str] = get_configured_equipment()

# Notifications
def get_telegram_chat_ids() -> List[str]:
    raw = os.getenv("TELEGRAM_CHAT_ID", "")
    parts = raw.split(",")
    seen = set()
    result = []
    for p in parts:
        clean = p.strip()
        if clean and clean not in seen:
            seen.add(clean)
            result.append(clean)
    return result

ENABLE_TELEGRAM_ALERTS: bool = os.getenv("ENABLE_TELEGRAM_ALERTS", "true").lower() in ("true", "1", "yes")
TELEGRAM_BOT_TOKEN: Optional[str] = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_SNIPER_BOT_TOKEN: Optional[str] = os.getenv("TELEGRAM_SNIPER_BOT_TOKEN", os.getenv("SNIPER_BOT_TOKEN"))
TELEGRAM_CHAT_ID: Optional[str] = os.getenv("TELEGRAM_CHAT_ID")
TELEGRAM_CHAT_IDS: List[str] = get_telegram_chat_ids()

# Battle Purple / Legendary / Mythic Sniper thresholds
SNIPER_MAX_DAMAGE: int = int(os.getenv("SNIPER_MAX_DAMAGE", "75000"))
SNIPER_WINDOW_MINUTES: int = int(os.getenv("SNIPER_WINDOW_MINUTES", "20"))
DROP_ICON_BASE_URL: str = os.getenv("DROP_ICON_BASE_URL", "").strip()


def get_public_base_url() -> str:
    raw = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    return raw if raw.startswith("https://") else ""


PUBLIC_BASE_URL: str = get_public_base_url()

SNIPER_BOT_PASSWORD: str = os.getenv("SNIPER_BOT_PASSWORD", "")

# Clan & Country defaults (SSOT)
DEFAULT_CLAN_OWNER: str = os.getenv("DEFAULT_CLAN_OWNER", "Luc1fer")
DEFAULT_MU_ID: str = os.getenv("DEFAULT_MU_ID", "69af3162a583a3b5f9941e71")
WARERA_MU_ID: str = os.getenv("WARERA_MU_ID", DEFAULT_MU_ID).strip()
MY_CLAN_ID: str = os.getenv("MY_CLAN_ID", WARERA_MU_ID).strip()
MY_COUNTRY_ID: str = os.getenv("MY_COUNTRY_ID", "").strip()

# Persistent data & shared watcher files
WARERA_DATA_DIR: str = os.getenv("WARERA_DATA_DIR", "").strip()
WARERA_ACTIVE_CONTRACT_FILE: str = os.getenv("WARERA_ACTIVE_CONTRACT_FILE", "/share/warera_active_contract.json").strip()
WARERA_COUNTRY_DONATIONS_FILE: str = os.getenv("WARERA_COUNTRY_DONATIONS_FILE", "/share/warera_country_donations.json").strip()

# Optional Web Dashboard API token & trusted HA Ingress peer IPs
DASHBOARD_API_TOKEN: str = os.getenv("DASHBOARD_API_TOKEN", "").strip()
TRUSTED_INGRESS_IPS = tuple(
    ip.strip() for ip in os.getenv("TRUSTED_INGRESS_IPS", "").split(",") if ip.strip()
)

# Clan Country Donation Monitor & Scheduled Reports
DONATION_MONITOR_ENABLED: bool = os.getenv("DONATION_MONITOR_ENABLED", "false").lower() in ("true", "1", "yes")
DONATION_COUNTRY_ID: str = os.getenv("DONATION_COUNTRY_ID", "").strip()
DONATION_MU_ID: str = os.getenv("DONATION_MU_ID", DEFAULT_MU_ID).strip()
DONATION_REPORT_CHAT_ID: str = os.getenv("DONATION_REPORT_CHAT_ID", "").strip()
DONATION_REPORT_THREAD_ID: str = os.getenv("DONATION_REPORT_THREAD_ID", "").strip()
DONATION_POLL_INTERVAL_MINUTES: int = int(os.getenv("DONATION_POLL_INTERVAL_MINUTES", "15") or "15")
DONATION_REPORT_TIMEZONE: str = os.getenv("DONATION_REPORT_TIMEZONE", "Europe/Kyiv").strip() or "Europe/Kyiv"
DONATION_API_BASE_URL: str = os.getenv("DONATION_API_BASE_URL", "").strip()
DONATION_MAX_PAGES_PER_CYCLE: int = int(os.getenv("DONATION_MAX_PAGES_PER_CYCLE", "10") or "10")
