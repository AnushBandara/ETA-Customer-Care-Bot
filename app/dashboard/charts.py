"""Small per-day charts drawn on the server as SVG (Overview and Spend). No chart library and
no script: the CSP stays as it is, and the template only places shapes this module sizes.

The SVG uses a 0..100 box stretched to the card (preserveAspectRatio="none"), so every
label lives in HTML next to it and never stretches."""

from datetime import date, timedelta
from math import floor, log10


def nice_max(value: int) -> int:
    """The chart's top: the smallest 1, 2, 4, 6, 8, or 10 times a power of ten at or above
    value, at least 2, so the middle line is a whole number too."""
    if value <= 2:
        return 2
    step = 10 ** floor(log10(value))
    return next(m * step for m in (1, 2, 4, 6, 8, 10) if m * step >= value)


def days_between(first: date, last: date) -> list[date]:
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def _y(value: float, top: float) -> float:
    return round(100 - 100 * value / top, 2)


def per_day(days: list[date], series: list[tuple[str, dict]], bars: bool = False) -> dict:
    """series: (name, {day: value}). Lines, or columns when bars (the first series only).

    Each day gets a hover strip with that day's values, and `rows` is the same data for the
    table view under the chart."""
    values = [[counts.get(d, 0) for d in days] for _, counts in series]
    top = nice_max(max((v for row in values for v in row), default=0))
    slot = 100 / len(days)
    x = [round(slot * (i + 0.5), 2) for i in range(len(days))]
    lines, columns = [], []
    if bars:
        width = round(slot * 0.6, 2)
        columns = [
            {"x": round(x[i] - width / 2, 2), "y": _y(v, top), "w": width,
             "h": round(100 * v / top, 2)}
            for i, v in enumerate(values[0]) if v
        ]  # fmt: skip
    else:
        lines = [" ".join(f"{x[i]},{_y(v, top)}" for i, v in enumerate(row)) for row in values]
    rows = [(d, [row[i] for row in values]) for i, d in enumerate(days)]
    return {
        "top": top,
        "names": [name for name, _ in series],
        "lines": lines,
        "columns": columns,
        "hits": [(round(slot * i, 2), round(slot, 2), row) for i, row in enumerate(rows)],
        "rows": rows,
        "ticks": [days[0], days[len(days) // 2], days[-1]] if len(days) > 2 else days,
    }
