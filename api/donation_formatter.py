"""
Pure formatting functions for daily and weekly country donation Telegram reports.
"""

from datetime import date
from decimal import Decimal
from typing import Any, Dict, List


def format_gold_amount(amount: Decimal) -> str:
    """Formats a Decimal gold amount without trailing `.0` (e.g., `50g`, `12.5g`)."""
    dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    normalized = dec.normalize()
    s = format(normalized, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return f"{s}g"


def format_daily_report(report_date: date, rows: List[Dict[str, Any]]) -> str:
    """Formats the daily country donation report (`DD.MM.YY`)."""
    header = report_date.strftime("%d.%m.%y")
    if not rows:
        return f"{header}\nДонатів у країну за день не зафіксовано."

    sorted_rows = sorted(
        rows,
        key=lambda r: (-Decimal(str(r["total"])), str(r.get("username") or r.get("user_id") or "").lower()),
    )
    lines = [header]
    for r in sorted_rows:
        uname = r.get("username") or r.get("user_id") or "Unknown"
        lines.append(f"{uname} - {format_gold_amount(Decimal(str(r['total'])))}")
    return "\n".join(lines)


def format_weekly_report(
    week_start: date,
    week_end: date,
    rows: List[Dict[str, Any]],
) -> str:
    """Formats the weekly country donation summary (`Тижневий звіт (DD.MM.YY - DD.MM.YY)`)."""
    header = f"Тижневий звіт ({week_start.strftime('%d.%m.%y')} - {week_end.strftime('%d.%m.%y')})"
    if not rows:
        return f"{header}\nДонатів у країну за тиждень не зафіксовано."

    sorted_rows = sorted(
        rows,
        key=lambda r: (-Decimal(str(r["total"])), str(r.get("username") or r.get("user_id") or "").lower()),
    )
    lines = [header]
    grand_total = Decimal("0")
    for r in sorted_rows:
        amt = Decimal(str(r["total"]))
        grand_total += amt
        uname = r.get("username") or r.get("user_id") or "Unknown"
        lines.append(f"{uname} - {format_gold_amount(amt)}")

    lines.append("")
    lines.append(f"Всього: {format_gold_amount(grand_total)}")
    return "\n".join(lines)


def split_telegram_message(text: str, max_len: int = 4096) -> List[str]:
    """Splits a message cleanly on newline boundaries so each chunk is <= `max_len`."""
    if len(text) <= max_len:
        return [text]

    chunks: List[str] = []
    current_lines: List[str] = []
    current_len = 0

    for line in text.split("\n"):
        if len(line) > max_len:
            if current_lines:
                chunks.append("\n".join(current_lines))
                current_lines = []
                current_len = 0
            for i in range(0, len(line), max_len):
                chunks.append(line[i : i + max_len])
            continue

        added_len = len(line) + (1 if current_lines else 0)
        if current_len + added_len > max_len:
            chunks.append("\n".join(current_lines))
            current_lines = [line]
            current_len = len(line)
        else:
            current_lines.append(line)
            current_len += added_len

    if current_lines:
        chunks.append("\n".join(current_lines))

    return chunks
