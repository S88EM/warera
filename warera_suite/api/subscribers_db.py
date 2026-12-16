"""
WarEra Telegram Multi-User Subscribers Database
Manages individual subscriber preferences for push notifications (Market deals and Battle Sniping).
Allows up to hundreds of users to independently receive 1-on-1 private alerts without shared groups.
"""

import json
import logging
import os
from pathlib import Path
from typing import Dict, Any, List, Optional, Set
from datetime import datetime, timezone

import config
from data_manager import get_data_file

logger = logging.getLogger("WarEraSubscribersDB")

class SubscribersDB:
    def __init__(self, storage_path: Optional[str] = None):
        if storage_path:
            self.file_path = Path(storage_path)
        else:
            self.file_path = get_data_file("bot_subscribers.json")

        self._subscribers: Dict[str, Dict[str, Any]] = {}
        self._last_mtime: float = 0.0
        self.contract_config_path = self.file_path.parent / f"{self.file_path.stem}_contract_config.json"
        self.load()

    def _ensure_fresh(self):
        """Checks if bot_subscribers.json was modified on disk by another component/process and reloads it."""
        try:
            if self.file_path.exists():
                mtime = self.file_path.stat().st_mtime
                if mtime > getattr(self, "_last_mtime", 0.0):
                    self.load()
        except Exception as e:
            logger.debug(f"Error checking subscribers file freshness: {e}")

    def load(self):
        """Loads subscribers from persistent JSON storage and seeds initial chat IDs from config."""
        if self.file_path.exists():
            try:
                self._last_mtime = self.file_path.stat().st_mtime
                with open(self.file_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        self._subscribers = data
            except Exception as e:
                logger.warning(f"Error loading subscribers from {self.file_path}: {e}")

        # Seed initial chat IDs from config if any
        seeded = False
        for cid in config.TELEGRAM_CHAT_IDS:
            s_cid = str(cid).strip()
            if s_cid and s_cid not in self._subscribers:
                self._subscribers[s_cid] = {
                    "chat_id": s_cid,
                    "username": "admin",
                    "first_name": "Admin",
                    "sniper_alerts": True,
                    "market_alerts": True,
                    "joined_at": datetime.now(timezone.utc).isoformat()
                }
                seeded = True

        if seeded or not self.file_path.exists():
            self.save()

    def save(self):
        """Persists subscribers dictionary to disk."""
        try:
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.file_path, "w", encoding="utf-8") as f:
                json.dump(self._subscribers, f, indent=2, ensure_ascii=False)
            if self.file_path.exists():
                self._last_mtime = self.file_path.stat().st_mtime
        except Exception as e:
            logger.error(f"Error saving subscribers to {self.file_path}: {e}")

    def is_admin(self, chat_id: str) -> bool:
        """Checks if chat_id belongs to the owner/admin defined in config."""
        cid = str(chat_id).strip()
        admin_cids = {str(c).strip() for c in config.TELEGRAM_CHAT_IDS}
        if not admin_cids:
            return True
        return cid in admin_cids

    def register_user(self, chat_id: str, username: Optional[str] = None, first_name: Optional[str] = None) -> Dict[str, Any]:
        """Registers a user or updates their profile when they send /start."""
        cid = str(chat_id).strip()
        now_str = datetime.now(timezone.utc).isoformat()
        admin = self.is_admin(cid)
        default_th = int(getattr(config, "SNIPER_MAX_DAMAGE", 75000))
        default_mins = int(getattr(config, "SNIPER_WINDOW_MINUTES", 20))

        if cid in self._subscribers:
            user = self._subscribers[cid]
            if username:
                user["username"] = username
            if first_name:
                user["first_name"] = first_name
            if "damage_threshold" not in user:
                user["damage_threshold"] = default_th
            if "sniper_minutes" not in user:
                user["sniper_minutes"] = default_mins
            if "contract_alerts" not in user:
                user["contract_alerts"] = False
            if "min_bounty_rate" not in user:
                user["min_bounty_rate"] = 0.0
            if "auction_alerts" not in user:
                user["auction_alerts"] = False
            if "min_contract_budget" not in user:
                user["min_contract_budget"] = 0.0
            if "focused_battles" not in user:
                fb = []
                if user.get("focused_battle_id"):
                    fb.append({
                        "battle_id": str(user["focused_battle_id"]).strip(),
                        "battle_name": str(user.get("focused_battle_name") or "Битва").strip(),
                        "side": user.get("focused_battle_side") if user.get("focused_battle_side") in ("attacker", "defender") else "all",
                    })
                user["focused_battles"] = fb
            if "contract_focused_battles" not in user:
                user["contract_focused_battles"] = []
            if "group_ping_enabled" not in user:
                user["group_ping_enabled"] = False
            if "group_chat_id" not in user:
                user["group_chat_id"] = None
            if "group_topic_id" not in user:
                user["group_topic_id"] = None
            if "group_ping_format" not in user:
                user["group_ping_format"] = "username"
            if "group_ping_events" not in user:
                user["group_ping_events"] = {"sniper": True, "bounty": True, "auction": True}
            if "pill_regen_alerts" not in user:
                user["pill_regen_alerts"] = False
            if "pill_quiet_mode" not in user:
                user["pill_quiet_mode"] = False
            if "fighter_username" not in user:
                user["fighter_username"] = None
            if "is_contract_officer" not in user:
                user["is_contract_officer"] = False
            user["last_active"] = now_str
            # PRIVACY SHIELD: Non-admins can NEVER have market_alerts = True!
            if not admin:
                user["market_alerts"] = False
        else:
            user = {
                "chat_id": cid,
                "username": username or "Unknown",
                "first_name": first_name or "Fighter",
                "sniper_alerts": True,
                "contract_alerts": False,
                "min_bounty_rate": 0.0,
                "auction_alerts": False,
                "min_contract_budget": 0.0,
                "focused_battle_id": None,
                "focused_battle_name": None,
                "focused_battle_side": "all",
                "focused_battles": [],
                "contract_focused_battles": [],
                "group_ping_enabled": False,
                "group_chat_id": None,
                "group_topic_id": None,
                "group_ping_format": "username",
                "group_ping_events": {"sniper": True, "bounty": True, "auction": True},
                "pill_regen_alerts": False,
                "pill_quiet_mode": False,
                "fighter_username": None,
                "is_contract_officer": False,
                "market_alerts": True if admin else False,
                "damage_threshold": default_th,
                "sniper_minutes": default_mins,
                "joined_at": now_str,
                "last_active": now_str
            }
            self._subscribers[cid] = user

        self.save()
        return user

    def get_user_threshold(self, chat_id: str) -> int:
        """Returns the individual damage cutoff threshold for this user."""
        self._ensure_fresh()
        cid = str(chat_id).strip()
        user = self.get_user_prefs(cid)
        default_th = int(getattr(config, "SNIPER_MAX_DAMAGE", 75000))
        return int(user.get("damage_threshold") or default_th)

    def set_user_threshold(self, chat_id: str, threshold: int) -> int:
        """Sets the individual damage cutoff threshold for this specific user."""
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        th = max(1, int(threshold))
        self._subscribers[cid]["damage_threshold"] = th
        self.save()
        return th

    def get_user_sniper_minutes(self, chat_id: str) -> int:
        """Returns the individual time-to-end threshold (in minutes) for purple drop alerts."""
        self._ensure_fresh()
        cid = str(chat_id).strip()
        user = self.get_user_prefs(cid)
        default_mins = int(getattr(config, "SNIPER_WINDOW_MINUTES", 20))
        try:
            val = int(user.get("sniper_minutes") or default_mins)
            return max(1, val)
        except (ValueError, TypeError):
            return default_mins

    def set_user_sniper_minutes(self, chat_id: str, minutes: int) -> int:
        """Sets the individual time-to-end threshold (in minutes) for purple drop alerts."""
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        mins = max(1, int(minutes))
        self._subscribers[cid]["sniper_minutes"] = mins
        self.save()
        return mins

    def get_user_group_settings(self, chat_id: str) -> Dict[str, Any]:
        """Returns group ping settings for this user."""
        self._ensure_fresh()
        cid = str(chat_id).strip()
        user = self.get_user_prefs(cid)
        events = user.get("group_ping_events")
        if not isinstance(events, dict):
            events = {"sniper": True, "bounty": True, "auction": True}
        return {
            "enabled": bool(user.get("group_ping_enabled", False)),
            "group_chat_id": user.get("group_chat_id"),
            "topic_id": user.get("group_topic_id"),
            "ping_format": user.get("group_ping_format") if user.get("group_ping_format") in ("username", "user_id") else "username",
            "events": {
                "sniper": bool(events.get("sniper", True)),
                "bounty": bool(events.get("bounty", True)),
                "auction": bool(events.get("auction", True)),
            },
        }

    def set_user_group_ping_enabled(self, chat_id: str, enabled: bool) -> bool:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        self._subscribers[cid]["group_ping_enabled"] = bool(enabled)
        self.save()
        return bool(enabled)

    def set_user_group_chat(self, chat_id: str, group_chat_id: Optional[str], topic_id: Optional[int] = None) -> Dict[str, Any]:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        self._subscribers[cid]["group_chat_id"] = str(group_chat_id).strip() if group_chat_id else None
        self._subscribers[cid]["group_topic_id"] = int(topic_id) if topic_id is not None else None
        self.save()
        return self.get_user_group_settings(cid)

    def set_user_group_ping_format(self, chat_id: str, fmt: str) -> str:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        valid_fmt = fmt if fmt in ("username", "user_id") else "username"
        self._subscribers[cid]["group_ping_format"] = valid_fmt
        self.save()
        return valid_fmt

    def toggle_user_group_event(self, chat_id: str, event_type: str) -> bool:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        events = self._subscribers[cid].setdefault("group_ping_events", {"sniper": True, "bounty": True, "auction": True})
        new_val = not bool(events.get(event_type, True))
        events[event_type] = new_val
        self.save()
        return new_val

    def format_user_ping(self, chat_id: str) -> str:
        """Formats a Telegram HTML mention/ping for the user."""
        cid = str(chat_id).strip()
        user = self.get_user_prefs(cid)
        fmt = user.get("group_ping_format", "username")
        uname = user.get("username")
        fname = user.get("first_name") or "Боєць"
        if fmt == "username" and uname and uname != "Unknown":
            return f"@{uname.lstrip('@')}"
        return f'<a href="tg://user?id={cid}">{fname}</a>'

    def get_user_min_bounty_rate(self, chat_id: str) -> float:
        """Returns the individual minimum bounty rate per 1k damage for this user (default 0.0 = all)."""
        self._ensure_fresh()
        cid = str(chat_id).strip()
        user = self.get_user_prefs(cid)
        try:
            return float(user.get("min_bounty_rate", 0.0) or 0.0)
        except (ValueError, TypeError):
            return 0.0

    def set_user_min_bounty_rate(self, chat_id: str, rate: float) -> float:
        """Sets the individual minimum bounty rate per 1k damage for this specific user."""
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        r = round(max(0.0, float(rate)), 4)
        self._subscribers[cid]["min_bounty_rate"] = r
        self.save()
        return r

    def get_user_min_contract_budget(self, chat_id: str) -> float:
        """Returns the minimum contract auction budget threshold for this user (default 0.0 = all)."""
        self._ensure_fresh()
        cid = str(chat_id).strip()
        user = self.get_user_prefs(cid)
        try:
            return float(user.get("min_contract_budget", 0.0) or 0.0)
        except (ValueError, TypeError):
            return 0.0

    def set_user_min_contract_budget(self, chat_id: str, budget: float) -> float:
        """Sets the minimum contract auction budget threshold for this specific user."""
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        b = round(max(0.0, float(budget)), 2)
        self._subscribers[cid]["min_contract_budget"] = b
        self.save()
        return b

    def _get_battle_list(self, chat_id: str, field: str) -> List[Dict[str, str]]:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        user = self.get_user_prefs(cid)
        raw = user.get(field)
        if not isinstance(raw, list):
            raw = []
        res = []
        for item in raw:
            if isinstance(item, dict) and item.get("battle_id"):
                side = item.get("side") or "all"
                res.append({
                    "battle_id": str(item["battle_id"]).strip(),
                    "battle_name": str(item.get("battle_name") or "Битва").strip(),
                    "side": side if side in ("attacker", "defender") else "all",
                })
        return res

    def _add_battle_to_list(self, chat_id: str, field: str, battle_id: str, battle_name: Optional[str] = None, side: str = "all") -> List[Dict[str, str]]:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        bid = str(battle_id).strip()
        bname = str(battle_name).strip() if battle_name else "Битва"
        valid_side = side if side in ("attacker", "defender") else "all"
        items = self._get_battle_list(cid, field)
        updated = False
        for item in items:
            if item["battle_id"] == bid:
                item["battle_name"] = bname
                item["side"] = valid_side
                updated = True
                break
        if not updated:
            items.append({"battle_id": bid, "battle_name": bname, "side": valid_side})
        self._subscribers[cid][field] = items
        self.save()
        return items

    def _remove_battle_from_list(self, chat_id: str, field: str, battle_id: str) -> bool:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            return False
        bid = str(battle_id).strip()
        items = self._get_battle_list(cid, field)
        new_items = [i for i in items if i["battle_id"] != bid]
        if len(new_items) == len(items):
            return False
        self._subscribers[cid][field] = new_items
        self.save()
        return True

    def _clear_battle_list(self, chat_id: str, field: str) -> bool:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid in self._subscribers:
            self._subscribers[cid][field] = []
            self.save()
            return True
        return False

    def get_user_focused_battles(self, chat_id: str) -> List[Dict[str, str]]:
        """Returns list of focused battle dicts [{'battle_id', 'battle_name', 'side'}, ...] for this user."""
        return self._get_battle_list(chat_id, "focused_battles")

    def add_user_focused_battle(self, chat_id: str, battle_id: str, battle_name: Optional[str] = None, side: str = "all") -> List[Dict[str, str]]:
        """Adds or updates a battle in the user's multi-battle bounty focus list."""
        return self._add_battle_to_list(chat_id, "focused_battles", battle_id, battle_name, side)

    def remove_user_focused_battle(self, chat_id: str, battle_id: str) -> bool:
        """Removes a specific battle from the user's bounty focus list."""
        return self._remove_battle_from_list(chat_id, "focused_battles", battle_id)

    def get_user_focused_battle(self, chat_id: str) -> Optional[Dict[str, str]]:
        """Legacy helper: returns the first focused battle dict or None."""
        items = self.get_user_focused_battles(chat_id)
        return items[0] if items else None

    def set_user_focused_battle(self, chat_id: str, battle_id: str, battle_name: Optional[str] = None, side: str = "all") -> Dict[str, str]:
        """Adds/updates a focused battle in the multi-battle list and returns it."""
        items = self.add_user_focused_battle(chat_id, battle_id, battle_name, side)
        bid = str(battle_id).strip()
        for item in items:
            if item["battle_id"] == bid:
                return item
        return items[-1]

    def set_user_focused_side(self, chat_id: str, side: str, battle_id: Optional[str] = None) -> Optional[str]:
        """Updates the focused side for a specific battle (or the first focused battle)."""
        self._ensure_fresh()
        cid = str(chat_id).strip()
        items = self.get_user_focused_battles(cid)
        if not items:
            return None
        valid_side = side if side in ("attacker", "defender") else "all"
        target_bid = str(battle_id).strip() if battle_id else items[0]["battle_id"]
        for item in items:
            if item["battle_id"] == target_bid:
                item["side"] = valid_side
                self._subscribers[cid]["focused_battles"] = items
                self.save()
                return valid_side
        return None

    def clear_user_focused_battle(self, chat_id: str) -> bool:
        """Clears all focused battles for this specific user."""
        cid = str(chat_id).strip()
        if cid in self._subscribers:
            self._subscribers[cid]["focused_battle_id"] = None
            self._subscribers[cid]["focused_battle_name"] = None
            self._subscribers[cid]["focused_battle_side"] = "all"
        return self._clear_battle_list(chat_id, "focused_battles")

    def get_users_with_focused_battles(self) -> Dict[str, List[Dict[str, str]]]:
        """Returns {chat_id: [{'battle_id', 'battle_name', 'side'}, ...]} for all authorized users with focused battles."""
        self._ensure_fresh()
        res: Dict[str, List[Dict[str, str]]] = {}
        for cid in list(self._subscribers.keys()):
            if self.is_authorized(cid):
                items = self.get_user_focused_battles(cid)
                if items:
                    res[cid] = items
        return res

    def get_user_contract_battles(self, chat_id: str) -> List[Dict[str, str]]:
        """Returns list of focused contract battle dicts for this user."""
        return self._get_battle_list(chat_id, "contract_focused_battles")

    def add_user_contract_battle(self, chat_id: str, battle_id: str, battle_name: Optional[str] = None, side: str = "all") -> List[Dict[str, str]]:
        """Adds or updates a battle in the user's contract monitoring list."""
        return self._add_battle_to_list(chat_id, "contract_focused_battles", battle_id, battle_name, side)

    def remove_user_contract_battle(self, chat_id: str, battle_id: str) -> bool:
        """Removes a specific battle from the user's contract monitoring list."""
        return self._remove_battle_from_list(chat_id, "contract_focused_battles", battle_id)

    def clear_user_contract_battles(self, chat_id: str) -> bool:
        """Clears all contract-focused battles for this user."""
        return self._clear_battle_list(chat_id, "contract_focused_battles")

    def get_users_with_contract_battles(self) -> Dict[str, List[Dict[str, str]]]:
        """Returns {chat_id: [{'battle_id', 'battle_name', 'side'}, ...]} for all authorized users with contract battles."""
        self._ensure_fresh()
        res: Dict[str, List[Dict[str, str]]] = {}
        for cid in list(self._subscribers.keys()):
            if self.is_authorized(cid):
                items = self.get_user_contract_battles(cid)
                if items:
                    res[cid] = items
        return res

    def is_authorized(self, chat_id: str) -> bool:
        """Checks if user is authorized. If no password set, all users are authorized."""
        self._ensure_fresh()
        required_pwd = str(getattr(config, "SNIPER_BOT_PASSWORD", "") or "").strip()
        if not required_pwd:
            return True
        cid = str(chat_id).strip()
        if self.is_admin(cid):
            return True
        user = self._subscribers.get(cid, {})
        return bool(user.get("authorized", False))

    def authorize_user(self, chat_id: str, password_attempt: str) -> bool:
        """Verifies password attempt and authorizes user if correct."""
        required_pwd = str(getattr(config, "SNIPER_BOT_PASSWORD", "") or "").strip()
        if not required_pwd:
            return True
        cid = str(chat_id).strip()
        if self.is_admin(cid):
            return True
        if str(password_attempt).strip() == required_pwd:
            if cid not in self._subscribers:
                self.register_user(cid)
            self._subscribers[cid]["authorized"] = True
            self.save()
            return True
        return False

    def revoke_user(self, chat_id: str) -> bool:
        """Revokes authorization for a user."""
        cid = str(chat_id).strip()
        if cid in self._subscribers:
            self._subscribers[cid]["authorized"] = False
            self.save()
            return True
        return False

    def set_sniper_alerts(self, chat_id: str, enabled: bool) -> bool:
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        self._subscribers[cid]["sniper_alerts"] = enabled
        self.save()
        return enabled

    def set_contract_alerts(self, chat_id: str, enabled: bool) -> bool:
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        self._subscribers[cid]["contract_alerts"] = enabled
        self.save()
        return enabled

    set_bounty_alerts = set_contract_alerts

    def set_auction_alerts(self, chat_id: str, enabled: bool) -> bool:
        """Enables or disables mercenary contract auction notifications for this user."""
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        self._subscribers[cid]["auction_alerts"] = enabled
        self.save()
        return enabled

    def set_market_alerts(self, chat_id: str, enabled: bool) -> bool:
        cid = str(chat_id).strip()
        # PRIVACY SHIELD: Non-admins cannot enable market alerts under any circumstances!
        if not self.is_admin(cid):
            logger.warning(f"Unauthorized attempt by non-admin chat_id={cid} to enable market alerts!")
            return False
        if cid not in self._subscribers:
            self.register_user(cid)
        self._subscribers[cid]["market_alerts"] = enabled
        self.save()
        return enabled

    def get_user_prefs(self, chat_id: str) -> Dict[str, Any]:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            return self.register_user(cid)
        return self._subscribers[cid]

    def get_sniper_chat_ids(self) -> List[str]:
        """Returns all chat IDs who have battle sniping alerts enabled AND are authorized."""
        self._ensure_fresh()
        res = []
        for cid, u in self._subscribers.items():
            if u.get("sniper_alerts", True) and self.is_authorized(cid):
                res.append(cid)
        return res

    def get_max_active_sniper_minutes(self) -> int:
        """Returns the maximum sniper_minutes threshold across all active sniper subscribers (0 if none)."""
        cids = self.get_sniper_chat_ids()
        if not cids:
            return 0
        return max(self.get_user_sniper_minutes(cid) for cid in cids)

    def get_contract_chat_ids(self) -> List[str]:
        """Returns all chat IDs who have battle contract alerts enabled OR a focused battle AND are authorized."""
        self._ensure_fresh()
        res = []
        for cid, u in self._subscribers.items():
            if (u.get("contract_alerts", False) or self.get_user_focused_battles(cid)) and self.is_authorized(cid):
                res.append(cid)
        return res

    get_bounty_chat_ids = get_contract_chat_ids

    def is_contract_officer(self, chat_id: str) -> bool:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        return bool(self._subscribers.get(cid, {}).get("is_contract_officer", False))

    def is_quiet_hours_enabled(self, chat_id: str) -> bool:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        return bool(self._subscribers.get(cid, {}).get("quiet_hours", False))

    def toggle_quiet_hours(self, chat_id: str) -> bool:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        new_val = not bool(self._subscribers[cid].get("quiet_hours", False))
        self._subscribers[cid]["quiet_hours"] = new_val
        self.save()
        return new_val

    def is_in_quiet_hours(self, chat_id: str, now_dt: Optional[Any] = None) -> bool:
        """Returns True if quiet hours (22:00-10:00) are enabled for this user and active right now."""
        if not self.is_quiet_hours_enabled(chat_id):
            return False
        from datetime import datetime
        if now_dt is None:
            try:
                from zoneinfo import ZoneInfo
                now_dt = datetime.now(ZoneInfo("Europe/Kyiv"))
            except Exception:
                now_dt = datetime.now()
        hour = int(getattr(now_dt, "hour", 0))
        return hour >= 22 or hour < 10

    def set_contract_officer(self, chat_id: str, enabled: bool) -> bool:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        self._subscribers[cid]["is_contract_officer"] = bool(enabled)
        self.save()
        return bool(enabled)

    def is_officer_alerts_enabled(self, chat_id: str) -> bool:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        return bool(self._subscribers.get(cid, {}).get("officer_alerts_enabled", True))

    def set_officer_alerts_enabled(self, chat_id: str, enabled: bool) -> bool:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        self._subscribers[cid]["officer_alerts_enabled"] = bool(enabled)
        self.save()
        return bool(enabled)

    def get_contract_officer_chat_ids(self, include_paused: bool = False) -> List[str]:
        """Returns authorized chat IDs with is_contract_officer == True (excluding paused unless include_paused=True)."""
        self._ensure_fresh()
        return [
            cid for cid, u in self._subscribers.items()
            if u.get("is_contract_officer", False)
            and self.is_authorized(cid)
            and (include_paused or u.get("officer_alerts_enabled", True))
        ]

    def get_all_authorized_chat_ids(self) -> List[str]:
        """Returns all authorized subscriber chat IDs."""
        self._ensure_fresh()
        return [cid for cid in self._subscribers if self.is_authorized(cid)]

    def get_global_contract_config(self) -> Dict[str, Any]:
        default_cfg = {
            "auto_focus_country_orders": True,
            "manual_override": False,
            "min_budget": 0.0,
            "min_rate_per_1k": 0.0,
            "auction_claims": {},
            "ignored_battles": [],
            "contract_paused": False,
            "paused_battle_id": None,
        }
        try:
            if self.contract_config_path.exists():
                with open(self.contract_config_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    default_cfg.update(loaded)
        except Exception as e:
            logger.error(f"Error loading global contract config: {e}")
        return default_cfg

    def claim_auction_bid(self, auction_id: str, officer_name: str, time_str: str) -> Dict[str, str]:
        cfg = self.get_global_contract_config()
        claims = cfg.get("auction_claims")
        if not isinstance(claims, dict):
            claims = {}
        entry = {"officer": str(officer_name), "time": str(time_str)}
        claims[str(auction_id)] = entry
        # Keep only the latest 50 claims to avoid unbounded file growth
        if len(claims) > 50:
            keys = list(claims.keys())[-50:]
            claims = {k: claims[k] for k in keys}
        cfg["auction_claims"] = claims
        try:
            self.contract_config_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.contract_config_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Error saving auction claim: {e}")
        return entry

    def get_auction_claim(self, auction_id: str) -> Optional[Dict[str, str]]:
        claims = self.get_global_contract_config().get("auction_claims")
        if isinstance(claims, dict):
            return claims.get(str(auction_id))
        return None

    def _save_global_contract_config(self, cfg: Dict[str, Any]) -> None:
        try:
            self.contract_config_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.contract_config_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Error saving global contract config: {e}")

    def ignore_battle(self, battle_id: str) -> List[str]:
        bid = str(battle_id).strip()
        if not bid:
            return []
        cfg = self.get_global_contract_config()
        ignored = cfg.get("ignored_battles")
        if not isinstance(ignored, list):
            ignored = []
        if bid not in ignored:
            ignored.append(bid)
        if len(ignored) > 50:
            ignored = ignored[-50:]
        cfg["ignored_battles"] = ignored
        self._save_global_contract_config(cfg)
        return ignored

    def is_battle_ignored(self, battle_id: str) -> bool:
        bid = str(battle_id).strip()
        if not bid:
            return False
        ignored = self.get_global_contract_config().get("ignored_battles")
        return isinstance(ignored, list) and bid in ignored

    def cleanup_ignored_battles(self, active_battle_ids: set) -> None:
        cfg = self.get_global_contract_config()
        ignored = cfg.get("ignored_battles")
        if not isinstance(ignored, list) or not ignored:
            return
        active_strs = {str(x) for x in active_battle_ids if x}
        cleaned = [b for b in ignored if b in active_strs]
        if len(cleaned) != len(ignored):
            cfg["ignored_battles"] = cleaned
            self._save_global_contract_config(cfg)

    def is_contract_paused(self) -> bool:
        return bool(self.get_global_contract_config().get("contract_paused", False))

    def set_contract_paused(self, paused: bool, battle_id: Optional[str] = None) -> bool:
        if paused:
            self.update_global_contract_config(
                contract_paused=True,
                paused_battle_id=str(battle_id).strip() if battle_id else None,
                manual_override=False,
            )
        else:
            self.update_global_contract_config(
                contract_paused=False,
                paused_battle_id=None,
            )
        return bool(paused)

    def cleanup_contract_pause(self, active_battle_ids: Set[str]) -> bool:
        cfg = self.get_global_contract_config()
        if not cfg.get("contract_paused", False):
            return False
        paused_bid = cfg.get("paused_battle_id")
        if paused_bid and str(paused_bid) not in active_battle_ids:
            self.set_contract_paused(False)
            return True
        return False

    def update_global_contract_config(self, **kwargs) -> Dict[str, Any]:
        cfg = self.get_global_contract_config()
        for k in ("auto_focus_country_orders", "manual_override", "contract_paused"):
            if k in kwargs:
                cfg[k] = bool(kwargs[k])
        if "paused_battle_id" in kwargs:
            val = kwargs["paused_battle_id"]
            cfg["paused_battle_id"] = str(val).strip() if val else None
        for k in ("min_budget", "min_rate_per_1k"):
            if k in kwargs:
                cfg[k] = max(0.0, float(kwargs[k]))
        try:
            self.contract_config_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.contract_config_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Error saving global contract config: {e}")
        return cfg

    def get_auction_chat_ids(self) -> List[str]:
        """Returns ONLY authorized contract officers (is_contract_officer == True)."""
        return self.get_contract_officer_chat_ids()

    def get_market_chat_ids(self) -> List[str]:
        """
        Returns ONLY the admin/owner chat IDs who have market gear alerts enabled.
        PRIVACY SHIELD: Regular users NEVER receive equipment alerts.
        """
        self._ensure_fresh()
        admin_cids = {str(cid).strip() for cid in config.TELEGRAM_CHAT_IDS}
        res = []
        for cid, u in self._subscribers.items():
            if admin_cids and cid not in admin_cids:
                continue
            if u.get("market_alerts", True):
                res.append(cid)

        # Fallback to configured admin chat IDs if none registered yet
        if not res and config.TELEGRAM_CHAT_IDS:
            return [str(cid).strip() for cid in config.TELEGRAM_CHAT_IDS]
        return res

    def set_pill_regen_alerts(self, chat_id: str, enabled: bool) -> bool:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        self._subscribers[cid]["pill_regen_alerts"] = bool(enabled)
        self.save()
        return bool(enabled)

    def set_pill_quiet_mode(self, chat_id: str, quiet: bool) -> bool:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        self._subscribers[cid]["pill_quiet_mode"] = bool(quiet)
        self.save()
        return bool(quiet)

    def set_fighter_username(self, chat_id: str, nickname: Optional[str]) -> Optional[str]:
        self._ensure_fresh()
        cid = str(chat_id).strip()
        if cid not in self._subscribers:
            self.register_user(cid)
        val = str(nickname).strip() if nickname else None
        self._subscribers[cid]["fighter_username"] = val
        self.save()
        return val

    def get_pill_regen_subscribers(self) -> List[Dict[str, Any]]:
        """Returns authorized users who enabled pill regen alerts, are not in quiet mode, and have a bound fighter_username."""
        self._ensure_fresh()
        res = []
        for cid, u in self._subscribers.items():
            if (
                u.get("pill_regen_alerts", False)
                and not u.get("pill_quiet_mode", False)
                and u.get("fighter_username")
                and self.is_authorized(cid)
            ):
                res.append({"chat_id": cid, "fighter_username": u["fighter_username"]})
        return res

    def get_all_subscribers(self) -> Dict[str, Dict[str, Any]]:
        self._ensure_fresh()
        return self._subscribers

    def count(self) -> int:
        self._ensure_fresh()
        return len(self._subscribers)
