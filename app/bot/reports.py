"""Text of the spending report."""

from datetime import date

from app.bot.formatting import money
from app.services.analytics import Period, Summary

TOP_CATEGORIES = 5
TITLES = {Period.DAY: "Сьогодні", Period.WEEK: "Тиждень", Period.MONTH: "Місяць"}


def _dates(first: date, last: date) -> str:
    if first == last:
        return f"{first:%d.%m}"
    return f"{first:%d.%m} – {last:%d.%m}"


def _change(summary: Summary) -> str:
    previous = _dates(summary.previous_from, summary.previous_to)
    if summary.change_pct is None:
        return f"За {previous} витрат не було"
    arrow = "▲" if summary.change_pct > 0 else "▼" if summary.change_pct < 0 else "="
    percent = f"{abs(summary.change_pct)}".replace(".", ",")
    return (
        f"{arrow} {percent}% проти {previous} ({money(summary.previous_total, summary.currency)})"
    )


def report(period: Period, summary: Summary) -> str:
    lines = [
        f"📊 {TITLES[period]}: {_dates(summary.date_from, summary.date_to)}",
        f"💸 {money(summary.total, summary.currency)}",
        _change(summary),
        f"Витрат: {summary.count} · чеків: {summary.receipts_count}",
    ]
    if summary.categories:
        lines.append("\nТоп категорій:")
        for row in summary.categories[:TOP_CATEGORIES]:
            name = " ".join(filter(None, [row.icon, row.name])) or "Без категорії"
            share = round(row.total / summary.total * 100)
            lines.append(f"{name} — {money(row.total, summary.currency)} ({share}%)")
    if summary.other_currencies:
        others = ", ".join(money(total, code) for code, total in summary.other_currencies.items())
        lines.append(f"\nІнші валюти: {others}")
    return "\n".join(lines)
