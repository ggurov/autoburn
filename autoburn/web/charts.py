"""Server-rendered SVG charts. No JavaScript, no external assets."""

from __future__ import annotations

from markupsafe import Markup


def _fmt(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:.2f}".rstrip("0").rstrip(".")


def sparkline(values: list[float], *, width: int = 180, height: int = 36) -> Markup:
    clean = [float(v) for v in values if v is not None]
    if len(clean) < 2:
        return Markup(
            f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
            f'role="img" aria-label="not enough readings"><text x="4" y="{height // 2 + 4}" '
            f'font-size="10" fill="currentColor" opacity="0.6">not enough readings</text></svg>'
        )
    low, high = min(clean), max(clean)
    span = high - low or 1.0
    step = (width - 8) / (len(clean) - 1)
    points = []
    for index, value in enumerate(clean):
        x = 4 + index * step
        y = 4 + (height - 8) * (1.0 - (value - low) / span)
        points.append(f"{x:.1f},{y:.1f}")
    return Markup(
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" '
        f'aria-label="usage history">'
        f'<polyline fill="none" stroke="currentColor" stroke-width="1.6" '
        f'points="{" ".join(points)}"/></svg>'
    )


def meter(remaining: float | None, limit: float | None, unit: str) -> Markup:
    if remaining is None or not limit:
        return Markup('<span class="muted">unknown</span>')
    ratio = max(0.0, min(1.0, remaining / limit))
    percent = round(ratio * 100.0, 1)
    return Markup(
        f'<span class="meter" title="{_fmt(remaining)} of {_fmt(limit)} {unit} remaining">'
        f'<svg viewBox="0 0 120 10" width="120" height="10" role="img" '
        f'aria-label="{percent}% remaining">'
        f'<rect x="0" y="2" width="120" height="6" rx="3" fill="currentColor" opacity="0.15"/>'
        f'<rect x="0" y="2" width="{max(1.0, ratio * 120):.1f}" height="6" rx="3" fill="currentColor"/>'
        f"</svg> {_fmt(remaining)} / {_fmt(limit)} {unit} · {percent}%</span>"
    )
