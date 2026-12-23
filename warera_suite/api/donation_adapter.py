"""
WarEra Country Donation API Adapter.
Isolates tRPC payload parsing for `transaction.getPaginatedTransactions` and `mu.getById`
into typed domain records with structured warnings on unexpected schemas.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import logging
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("WarEraDonationAdapter")

COUNTRY_DONATION_TYPES = frozenset({
    "donation",
    "countryDonation",
    "country_donation",
    "donateToCountry",
    "treasuryDonation",
    "countryTreasuryDonation",
})

# Explicit exclusions so MU donations, P2P transfers, market trades, and contracts are never counted.
EXCLUDED_TX_TYPES = frozenset({
    "muDonation",
    "mu_donation",
    "clanDonation",
    "transfer",
    "playerTransfer",
    "market",
    "trade",
    "trading",
    "contract",
    "mercenaryContract",
    "bounty",
    "salary",
    "tax",
})


@dataclass(frozen=True)
class DonationRecord:
    """Normalized country treasury donation record."""

    transaction_id: str
    user_id: str
    username_snapshot: Optional[str]
    mu_id: str
    country_id: str
    amount: Decimal
    currency: str
    tx_type: str
    donated_at_utc: datetime
    raw_json: str


def _extract_id(val: Any) -> Optional[str]:
    if isinstance(val, str):
        clean = val.strip()
        return clean or None
    if isinstance(val, dict):
        nested = val.get("_id") or val.get("id")
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
    return None


def _parse_utc_timestamp(raw_ts: Any) -> Optional[datetime]:
    if raw_ts is None:
        return None
    if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool):
        # Support epoch seconds or milliseconds
        sec = float(raw_ts) / 1000.0 if float(raw_ts) > 1e12 else float(raw_ts)
        return datetime.fromtimestamp(sec, tz=timezone.utc)
    if isinstance(raw_ts, str):
        s = raw_ts.strip()
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            return None
    return None


def _parse_decimal_amount(raw_tx: Dict[str, Any]) -> Optional[Decimal]:
    # TODO: Verify exact amount field name (`amount` vs `money` vs `gold`) on live payload.
    for key in ("amount", "gold", "money", "value", "quantity"):
        val = raw_tx.get(key)
        if val is None or isinstance(val, bool):
            continue
        try:
            dec = Decimal(str(val))
            if dec > 0:
                return dec
            return None
        except (InvalidOperation, ValueError):
            continue
    return None


def extract_transactions_page(raw_data: Any) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """
    Extracts `(items, next_cursor)` from `transaction.getPaginatedTransactions` response.
    Logs a warning if the outer structure is unexpected.
    """
    if raw_data is None:
        return [], None

    data = raw_data
    if isinstance(data, dict) and "result" in data:
        data = (data.get("result") or {}).get("data")
    if isinstance(data, dict) and "json" in data:
        data = data.get("json")

    if isinstance(data, list):
        items = [x for x in data if isinstance(x, dict)]
        return items, None

    if not isinstance(data, dict):
        logger.warning("Unexpected getPaginatedTransactions payload type: %s", type(data).__name__)
        return [], None

    # TODO: Verify exact list & cursor key names (`items` / `nextCursor` vs `transactions` / `cursor`).
    raw_items = data.get("items")
    if raw_items is None:
        raw_items = data.get("transactions")
    if raw_items is None:
        raw_items = data.get("data")

    if not isinstance(raw_items, list):
        logger.warning("Unexpected getPaginatedTransactions keys (no list): %s", sorted(data.keys()))
        return [], None

    items = [x for x in raw_items if isinstance(x, dict)]
    next_cursor = data.get("nextCursor") or data.get("cursor")
    return items, str(next_cursor) if next_cursor else None


def parse_country_donation(
    raw_tx: Dict[str, Any],
    target_country_id: str,
    mu_member_ids: Optional[Set[str]] = None,
    mu_id: str = "",
) -> Optional[DonationRecord]:
    """
    Converts a raw transaction dict into a `DonationRecord` iff it is a valid
    country treasury donation to `target_country_id`.
    If `mu_member_ids` is provided, also restricts to members of `mu_member_ids`.
    When `mu_member_ids` is None, accepts donations from any clan in the country
    so cross-clan lookups have complete data.
    """
    if not isinstance(raw_tx, dict):
        return None

    # TODO: Verify exact transaction ID field (`_id` vs `id` vs `transactionId`).
    tx_id = _extract_id(raw_tx.get("_id") or raw_tx.get("transactionId") or raw_tx.get("id"))
    if not tx_id:
        logger.warning("Skipping transaction without id; keys=%s", sorted(raw_tx.keys()))
        return None

    # TODO: Verify exact transaction type discriminator (`type` vs `transactionType`).
    tx_type = str(raw_tx.get("type") or raw_tx.get("transactionType") or "").strip()
    if not tx_type:
        logger.warning("Transaction %s missing type field; keys=%s", tx_id, sorted(raw_tx.keys()))
        return None

    if tx_type in EXCLUDED_TX_TYPES or tx_type not in COUNTRY_DONATION_TYPES:
        return None

    country_id = _extract_id(
        raw_tx.get("sellerCountryId")
        or raw_tx.get("country")
        or raw_tx.get("countryId")
        or raw_tx.get("toCountry")
        or raw_tx.get("targetCountry")
        or raw_tx.get("recipientCountryId")
        or raw_tx.get("receiverId")
        or raw_tx.get("receiver")
        or raw_tx.get("to")
        or raw_tx.get("toId")
        or raw_tx.get("sellerId")
        or raw_tx.get("seller")
    )
    if not country_id and str(raw_tx.get("recipientType") or "").lower() == "country":
        country_id = _extract_id(raw_tx.get("recipient") or raw_tx.get("recipientId"))

    if not country_id or country_id != str(target_country_id):
        return None

    # TODO: Verify exact sender user field (`user`, `userId`, `sender`, `fromUser`).
    raw_user = (
        raw_tx.get("user")
        or raw_tx.get("userId")
        or raw_tx.get("sender")
        or raw_tx.get("senderId")
        or raw_tx.get("fromUser")
        or raw_tx.get("fromUserId")
        or raw_tx.get("donorId")
        or raw_tx.get("buyerId")
        or raw_tx.get("buyer")
        or raw_tx.get("from")
        or raw_tx.get("fromId")
    )
    user_id = _extract_id(raw_user)
    if not user_id:
        return None
    if mu_member_ids is not None and user_id not in mu_member_ids:
        return None

    username_snapshot: Optional[str] = None
    if isinstance(raw_user, dict):
        uname = raw_user.get("username") or raw_user.get("name")
        if isinstance(uname, str) and uname.strip():
            username_snapshot = uname.strip()
    if not username_snapshot:
        uname = raw_tx.get("username") or raw_tx.get("senderUsername")
        if isinstance(uname, str) and uname.strip():
            username_snapshot = uname.strip()

    # Ensure non-gold item donations are excluded
    item_code = raw_tx.get("itemCode")
    if isinstance(item_code, str) and item_code.strip() and item_code.strip().lower() not in ("gold", "money", "g"):
        return None
    currency = str(raw_tx.get("currency") or raw_tx.get("unit") or "gold").strip().lower()
    if currency not in ("gold", "g", "money"):
        return None

    amount = _parse_decimal_amount(raw_tx)
    if amount is None:
        logger.warning("Donation tx %s has invalid/non-positive amount; keys=%s", tx_id, sorted(raw_tx.keys()))
        return None

    # TODO: Verify exact timestamp field (`createdAt` vs `donatedAt` vs `timestamp`).
    donated_at_utc = _parse_utc_timestamp(
        raw_tx.get("createdAt") or raw_tx.get("donatedAt") or raw_tx.get("timestamp") or raw_tx.get("date")
    )
    if donated_at_utc is None:
        logger.warning("Donation tx %s has unparseable timestamp; keys=%s", tx_id, sorted(raw_tx.keys()))
        return None

    tx_mu_id = _extract_id(raw_tx.get("muId") or raw_tx.get("mu") or raw_tx.get("militaryUnitId")) or str(mu_id or "")

    return DonationRecord(
        transaction_id=tx_id,
        user_id=user_id,
        username_snapshot=username_snapshot,
        mu_id=tx_mu_id,
        country_id=country_id,
        amount=amount,
        currency="gold",
        tx_type=tx_type,
        donated_at_utc=donated_at_utc,
        raw_json=json.dumps(raw_tx, ensure_ascii=False, separators=(",", ":")),
    )


def parse_cumulative_country_donation(
    raw_doc: Dict[str, Any],
    target_country_id: str,
    mu_member_ids: Optional[Set[str]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Parses a cumulative record from `donation.getManyPaginated`:
    `{_id, userId, countryId, muId, partyId, amount, createdAt, updatedAt}`.
    Excludes MU/party donations (`muId != null` or `partyId != null`).
    If `mu_member_ids` is provided, also restricts to those members; when None,
    accepts cumulative country donations from any user in the target country.
    """
    if not isinstance(raw_doc, dict):
        return None

    doc_id = _extract_id(raw_doc.get("_id") or raw_doc.get("id"))
    country_id = _extract_id(raw_doc.get("countryId"))
    user_id = _extract_id(raw_doc.get("userId"))
    if not doc_id or not country_id or not user_id:
        return None

    if raw_doc.get("muId") is not None or raw_doc.get("partyId") is not None:
        return None
    if country_id != str(target_country_id):
        return None
    if mu_member_ids is not None and user_id not in mu_member_ids:
        return None

    amount = _parse_decimal_amount(raw_doc)
    if amount is None:
        return None

    updated_at_utc = _parse_utc_timestamp(raw_doc.get("updatedAt") or raw_doc.get("createdAt"))
    created_at_utc = _parse_utc_timestamp(raw_doc.get("createdAt") or raw_doc.get("updatedAt"))
    if updated_at_utc is None:
        return None

    return {
        "doc_id": doc_id,
        "user_id": user_id,
        "country_id": country_id,
        "total_amount": amount,
        "created_at_utc": created_at_utc or updated_at_utc,
        "updated_at_utc": updated_at_utc,
        "raw_json": json.dumps(raw_doc, ensure_ascii=False, separators=(",", ":")),
    }
