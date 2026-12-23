"""
Persistent SQLite storage for clan member donations to the target country treasury.
Stores raw normalized donations idempotently by `transaction_id`, sync watermarks,
and sent report keys (`daily:YYYY-MM-DD`, `weekly:YYYY-Www`).
"""

from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import logging
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional

from data_manager import get_data_file
from donation_adapter import DonationRecord

logger = logging.getLogger("WarEraDonationDB")


def get_donations_db_path() -> Path:
    """Return persistent SQLite path in Home Assistant (/data) or local directory (data/)."""
    return get_data_file("donations.db")


class DonationDB:
    """SQLite repository for country donations and sync/report state."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path is not None else get_donations_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._get_conn()) as conn, conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS country_donations (
                    transaction_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    username_snapshot TEXT,
                    mu_id TEXT NOT NULL,
                    country_id TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'gold',
                    tx_type TEXT NOT NULL,
                    donated_at_utc TEXT NOT NULL,
                    raw_json TEXT
                );
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_donations_country_time
                ON country_donations (country_id, donated_at_utc);
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_donations_user_time
                ON country_donations (user_id, donated_at_utc);
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS donation_sync_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS donation_baselines (
                    country_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    last_total_amount TEXT NOT NULL,
                    last_updated_at TEXT NOT NULL,
                    PRIMARY KEY (country_id, user_id)
                );
            """)

    @staticmethod
    def _to_utc_iso(dt: datetime) -> str:
        utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")

    def insert_donations(self, records: List[DonationRecord]) -> int:
        """Inserts donation records idempotently; returns number of newly inserted rows."""
        if not records:
            return 0
        inserted = 0
        with closing(self._get_conn()) as conn, conn:
            for rec in records:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO country_donations (
                        transaction_id, user_id, username_snapshot, mu_id,
                        country_id, amount, currency, tx_type, donated_at_utc, raw_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rec.transaction_id,
                        rec.user_id,
                        rec.username_snapshot,
                        rec.mu_id,
                        rec.country_id,
                        str(rec.amount),
                        rec.currency,
                        rec.tx_type,
                        self._to_utc_iso(rec.donated_at_utc),
                        rec.raw_json,
                    ),
                )
                inserted += cur.rowcount
        return inserted

    def has_transaction(self, transaction_id: str) -> bool:
        with closing(self._get_conn()) as conn:
            row = conn.execute(
                "SELECT 1 FROM country_donations WHERE transaction_id = ? LIMIT 1",
                (str(transaction_id),),
            ).fetchone()
            return row is not None

    def has_synthetic_delta_for_user_after(self, user_id: str, after_utc: datetime) -> bool:
        """True if a synthetic `don_*` delta row was already recorded for `user_id` at/after `after_utc`."""
        after_iso = self._to_utc_iso(after_utc)
        with closing(self._get_conn()) as conn:
            row = conn.execute(
                """
                SELECT 1 FROM country_donations
                WHERE user_id = ? AND transaction_id LIKE 'don\\_%' ESCAPE '\\' AND donated_at_utc >= ?
                LIMIT 1
                """,
                (str(user_id), after_iso),
            ).fetchone()
            return row is not None

    def has_matching_synthetic_delta(
        self,
        user_id: str,
        amount: Decimal,
        around_utc: datetime,
        tolerance_minutes: int = 30,
    ) -> bool:
        """True iff a synthetic `don_*` row for `user_id` matches `amount` within ±`tolerance_minutes` of `around_utc`."""
        from datetime import timedelta

        ref_utc = around_utc.astimezone(timezone.utc) if around_utc.tzinfo else around_utc.replace(tzinfo=timezone.utc)
        low_iso = self._to_utc_iso(ref_utc - timedelta(minutes=tolerance_minutes))
        high_iso = self._to_utc_iso(ref_utc + timedelta(minutes=tolerance_minutes))
        target_amt = Decimal(str(amount))
        with closing(self._get_conn()) as conn:
            rows = conn.execute(
                """
                SELECT amount FROM country_donations
                WHERE user_id = ?
                  AND transaction_id LIKE 'don\\_%' ESCAPE '\\'
                  AND donated_at_utc >= ?
                  AND donated_at_utc <= ?
                """,
                (str(user_id), low_iso, high_iso),
            ).fetchall()
        for row in rows:
            try:
                if Decimal(str(row["amount"])) == target_amt:
                    return True
            except Exception:
                continue
        return False

    def update_username_snapshots(self, user_map: Dict[str, str]) -> None:
        """Updates stored `username_snapshot` for existing records when the MU roster refreshes."""
        if not user_map:
            return
        with closing(self._get_conn()) as conn, conn:
            for uid, uname in user_map.items():
                if uid and uname:
                    conn.execute(
                        """
                        UPDATE country_donations
                        SET username_snapshot = ?
                        WHERE user_id = ? AND (username_snapshot IS NULL OR username_snapshot != ?)
                        """,
                        (uname, uid, uname),
                    )

    def get_state(self, key: str) -> Optional[str]:
        with closing(self._get_conn()) as conn:
            row = conn.execute(
                "SELECT value FROM donation_sync_state WHERE key = ?",
                (key,),
            ).fetchone()
            return row["value"] if row else None

    def set_state(self, key: str, value: str) -> None:
        now_iso = self._to_utc_iso(datetime.now(timezone.utc))
        with closing(self._get_conn()) as conn, conn:
            conn.execute(
                """
                INSERT INTO donation_sync_state (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, value, now_iso),
            )

    def get_watermark(self) -> Optional[datetime]:
        raw = self.get_state("watermark_utc")
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    def set_watermark(self, dt: datetime) -> None:
        self.set_state("watermark_utc", self._to_utc_iso(dt))

    def is_report_sent(self, report_key: str) -> bool:
        return self.get_state(f"report_sent:{report_key}") is not None

    def mark_report_sent(self, report_key: str) -> None:
        self.set_state(
            f"report_sent:{report_key}",
            self._to_utc_iso(datetime.now(timezone.utc)),
        )

    def has_any_baseline(self, country_id: str) -> bool:
        with closing(self._get_conn()) as conn:
            row = conn.execute(
                "SELECT 1 FROM donation_baselines WHERE country_id = ? LIMIT 1",
                (str(country_id),),
            ).fetchone()
            return row is not None

    def get_baseline(self, country_id: str, user_id: str) -> Optional[Decimal]:
        with closing(self._get_conn()) as conn:
            row = conn.execute(
                "SELECT last_total_amount FROM donation_baselines WHERE country_id = ? AND user_id = ?",
                (str(country_id), str(user_id)),
            ).fetchone()
            return Decimal(row["last_total_amount"]) if row else None

    def set_baseline(self, country_id: str, user_id: str, total_amount: Decimal, updated_at: datetime) -> None:
        with closing(self._get_conn()) as conn, conn:
            conn.execute(
                """
                INSERT INTO donation_baselines (country_id, user_id, last_total_amount, last_updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(country_id, user_id) DO UPDATE SET
                    last_total_amount = excluded.last_total_amount,
                    last_updated_at = excluded.last_updated_at
                """,
                (str(country_id), str(user_id), str(total_amount), self._to_utc_iso(updated_at)),
            )

    def aggregate_donations(
        self,
        country_id: str,
        start_utc: datetime,
        end_utc: datetime,
        mu_id: Optional[str] = None,
        roster: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Aggregates exact Decimal donation totals per `user_id` within `[start_utc, end_utc]`.
        If `roster` is provided, includes non-donating MU members with `total = Decimal("0")`.
        Sorted descending by total amount, tie-broken ascending by username (case-insensitive).
        """
        start_iso = self._to_utc_iso(start_utc)
        end_iso = self._to_utc_iso(end_utc)

        query = """
            SELECT user_id, username_snapshot, amount, donated_at_utc
            FROM country_donations
            WHERE country_id = ?
              AND donated_at_utc >= ?
              AND donated_at_utc <= ?
        """
        params: List[Any] = [str(country_id), start_iso, end_iso]
        if mu_id:
            query += " AND mu_id = ?"
            params.append(str(mu_id))
        query += " ORDER BY donated_at_utc ASC"

        with closing(self._get_conn()) as conn:
            rows = conn.execute(query, params).fetchall()

        totals: Dict[str, Decimal] = {}
        names: Dict[str, str] = {}
        for row in rows:
            uid = row["user_id"]
            totals[uid] = totals.get(uid, Decimal("0")) + Decimal(row["amount"])
            if row["username_snapshot"]:
                names[uid] = row["username_snapshot"]
            elif uid not in names:
                names[uid] = uid

        if roster:
            for uid, uname in roster.items():
                if uid not in totals:
                    totals[uid] = Decimal("0")
                if uname:
                    names[uid] = uname
                elif uid not in names:
                    names[uid] = uid

        has_any_positive = any(t > 0 for t in totals.values())
        if not has_any_positive and not roster:
            return []

        aggregated = [
            {
                "user_id": uid,
                "username": names.get(uid, uid),
                "total": total,
            }
            for uid, total in totals.items()
            if total > 0 or (roster is not None and uid in roster)
        ]
        aggregated.sort(key=lambda item: (-item["total"], item["username"].lower()))
        return aggregated

    def aggregate_donations_by_users(
        self,
        country_id: str,
        user_ids: List[str],
        start_utc: Optional[datetime] = None,
        end_utc: Optional[datetime] = None,
        roster: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Aggregates exact Decimal country donation totals filtered by a list of `user_id`s.
        - Does NOT filter by `mu_id`, enabling lookup for any clan's current roster.
        - Preserves all stored records including synthetic `don_*` delta rows (no valid donations dropped).
        - If `start_utc`/`end_utc` are omitted, aggregates all-time records.
        - If `roster` is provided, includes non-donating clan members with `total = Decimal("0")`.
        """
        unique_ids = list({str(uid).strip() for uid in user_ids if str(uid).strip()})
        totals: Dict[str, Decimal] = {}
        names: Dict[str, str] = {}
        matched_tx_rows = 0

        if unique_ids:
            # Chunk IN-clause parameters to stay well below SQLite's bind variable limit (999)
            chunk_size = 500
            with closing(self._get_conn()) as conn:
                for i in range(0, len(unique_ids), chunk_size):
                    chunk = unique_ids[i : i + chunk_size]
                    placeholders = ",".join("?" for _ in chunk)
                    query = f"""
                        SELECT user_id, username_snapshot, amount, donated_at_utc
                        FROM country_donations
                        WHERE country_id = ?
                          AND user_id IN ({placeholders})
                    """
                    params: List[Any] = [str(country_id), *chunk]
                    if start_utc is not None:
                        query += " AND donated_at_utc >= ?"
                        params.append(self._to_utc_iso(start_utc))
                    if end_utc is not None:
                        query += " AND donated_at_utc <= ?"
                        params.append(self._to_utc_iso(end_utc))
                    query += " ORDER BY donated_at_utc ASC"

                    for row in conn.execute(query, params).fetchall():
                        matched_tx_rows += 1
                        uid = row["user_id"]
                        totals[uid] = totals.get(uid, Decimal("0")) + Decimal(row["amount"])
                        if row["username_snapshot"]:
                            names[uid] = row["username_snapshot"]
                        elif uid not in names:
                            names[uid] = uid

        logger.info(
            "Clan donation query: country=%s roster_size=%d matched_tx_rows=%d matched_users=%d",
            country_id,
            len(unique_ids),
            matched_tx_rows,
            len(totals),
        )

        if roster:
            for uid, uname in roster.items():
                if uid not in totals:
                    totals[uid] = Decimal("0")
                if uname:
                    names[uid] = uname
                elif uid not in names:
                    names[uid] = uid

        has_any_positive = any(t > 0 for t in totals.values())
        if not has_any_positive and not roster:
            return []

        aggregated = [
            {
                "user_id": uid,
                "username": names.get(uid, uid),
                "total": total,
            }
            for uid, total in totals.items()
            if total > 0 or (roster is not None and uid in roster)
        ]
        aggregated.sort(key=lambda item: (-item["total"], item["username"].lower()))
        return aggregated
