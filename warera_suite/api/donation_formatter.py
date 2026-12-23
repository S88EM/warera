"""
Pure formatting functions for daily and weekly country donation Telegram reports.
Tactical Minimalism HTML: <blockquote> (<blockquote expandable> when >10 members),
<code> amounts, strict HTML escaping.
"""

from datetime import date
from decimal import Decimal
from typing import Any, Dict, List

from telegram_base import escape_html, split_telegram_message as _html_split_telegram_message


def format_gold_amount(amount: Decimal) -> str:
    """Formats a Decimal gold amount without trailing `.0` (e.g., `50g`, `12.5g`)."""
    dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    normalized = dec.normalize()
    s = format(normalized, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return f"{s}g"


def _build_rows_block(rows: List[Dict[str, Any]]) -> tuple[str, Decimal]:
    sorted_rows = sorted(
        rows,
        key=lambda r: (-Decimal(str(r["total"])), str(r.get("username") or r.get("user_id") or "").lower()),
    )
    grand_total = Decimal("0")
    item_lines: List[str] = []
    for idx, r in enumerate(sorted_rows, 1):
        amt = Decimal(str(r["total"]))
        grand_total += amt
        uname = escape_html(r.get("username") or r.get("user_id") or "Unknown")
        item_lines.append(f"{idx}. {uname} — <code>{format_gold_amount(amt)}</code>")

    tag_open = "<blockquote expandable>" if len(sorted_rows) > 10 else "<blockquote>"
    block = f"{tag_open}" + "\n".join(item_lines) + "</blockquote>"
    return block, grand_total


def format_daily_report(report_date: date, rows: List[Dict[str, Any]]) -> str:
    """Formats the daily country donation report (`ДОНАТИ В КРАЇНУ • DD.MM.YY`)."""
    header = f"🏛 <b>ДОНАТИ В КРАЇНУ • {report_date.strftime('%d.%m.%y')}</b>"
    if not rows:
        return f"{header}\n<blockquote>⚪️ Донатів у країну за день не зафіксовано.</blockquote>"

    block, grand_total = _build_rows_block(rows)
    return f"{header}\n{block}\nВсього: <code>{format_gold_amount(grand_total)}</code>"


def format_weekly_report(
    week_start: date,
    week_end: date,
    rows: List[Dict[str, Any]],
) -> str:
    """Formats the weekly country donation summary (`ТИЖНЕВИЙ ЗВІТ • DD.MM.YY – DD.MM.YY`)."""
    header = f"🏛 <b>ТИЖНЕВИЙ ЗВІТ • {week_start.strftime('%d.%m.%y')} – {week_end.strftime('%d.%m.%y')}</b>"
    if not rows:
        return f"{header}\n<blockquote>⚪️ Донатів у країну за тиждень не зафіксовано.</blockquote>"

    block, grand_total = _build_rows_block(rows)
    return f"{header}\n{block}\nВсього: <code>{format_gold_amount(grand_total)}</code>"


def format_clan_report(
    clan_name: str,
    clan_tag: str,
    period: str,
    rows: List[Dict[str, Any]],
    report_date: date | None = None,
    week_start: date | None = None,
    week_end: date | None = None,
) -> str:
    """Formats a clan-filtered country donation report (today / week / all-time)."""
    safe_name = escape_html(clan_name or "Клан")
    safe_tag = escape_html(clan_tag.strip()) if clan_tag and clan_tag.strip() else ""
    title_label = f"[{safe_tag}] {safe_name}" if safe_tag else safe_name

    if period == "today" and report_date is not None:
        header = f"🔍 <b>ДОНАТИ КЛАНУ • {title_label} • {report_date.strftime('%d.%m.%y')}</b>"
        empty_msg = "⚪️ Донатів у країну за день не зафіксовано."
    elif period == "week" and week_start is not None and week_end is not None:
        header = (
            f"🔍 <b>ДОНАТИ КЛАНУ • {title_label} • "
            f"{week_start.strftime('%d.%m.%y')} – {week_end.strftime('%d.%m.%y')}</b>"
        )
        empty_msg = "⚪️ Донатів у країну за тиждень не зафіксовано."
    else:
        header = f"🔍 <b>ДОНАТИ КЛАНУ • {title_label} • УВЕСЬ ЧАС</b>"
        empty_msg = "⚪️ Донатів у країну не зафіксовано."

    if not rows:
        return f"{header}\n<blockquote>{empty_msg}</blockquote>"

    block, grand_total = _build_rows_block(rows)
    return f"{header}\n{block}\nВсього: <code>{format_gold_amount(grand_total)}</code>"


def split_telegram_message(text: str, max_len: int = 4096) -> List[str]:
    """Splits an HTML Telegram message cleanly on newline boundaries under `max_len`."""
    return _html_split_telegram_message(text, max_len=max_len, parse_mode="HTML")
