"""Charts as inline SVG strings. Standard library only; colours come from CSS classes (``dashboard/ui.py`` CSS), never from here.

Neutral series are dashed or thin, the one highlighted series is thick and solid, so states stay distinct without colour.
Every chart carries its evidence label ([SIM] or [LAB]) as text inside the drawing.
"""
from __future__ import annotations

from html import escape

W, H, PAD_L, PAD_R, PAD_T, PAD_B = 700, 240, 44, 150, 30, 28


def line_chart(series: list, evidence: str, title: str) -> str:
    """``series``: ``[{"name", "values", "key"}]``; the first ``key`` series is the highlight. x is the 1-based index."""
    values = [v for s in series for v in s["values"]]
    if not values:
        return ""
    lo, hi = min(0, min(values)), max(0, max(values))
    hi = hi if hi > lo else lo + 1
    n = max(len(s["values"]) for s in series)
    x = lambda i: PAD_L + (W - PAD_L - PAD_R) * (0 if n == 1 else i / (n - 1))          # noqa: E731
    y = lambda v: PAD_T + (H - PAD_T - PAD_B) * (1 - (v - lo) / (hi - lo))              # noqa: E731
    out = [f'<svg class="cdp-chart" viewBox="0 0 {W} {H}" role="img" aria-label="{escape(title)} [{evidence}]">',
           f'<text class="tag" x="{PAD_L}" y="16">{escape(title)} [{evidence}]</text>',
           f'<line class="axis" x1="{PAD_L}" y1="{y(0):.1f}" x2="{W - PAD_R}" y2="{y(0):.1f}"/>']
    for v in sorted({round(lo, 1), 0.0, round(hi, 1)}):
        out.append(f'<text class="tick" x="{PAD_L - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{v:g}</text>')
    out.append(f'<text class="tick" x="{PAD_L}" y="{H - 8}">episode 1</text>'
               f'<text class="tick" x="{W - PAD_R}" y="{H - 8}" text-anchor="end">episode {n}</text>')
    for s in series:
        pts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(s["values"]))
        last = s["values"][-1]
        out.append(f'<polyline class="{"s-key" if s.get("key") else "s-neutral"}" points="{pts}"/>')
        out.append(f'<text class="direct{" key" if s.get("key") else ""}" x="{W - PAD_R + 8}" y="{y(last) + 4:.1f}">{escape(s["name"])}</text>')
    return "".join(out) + "</svg>"


def bars(rows: list, label: str, value: str) -> str:
    """Horizontal neutral bars with the number written out; ``rows`` is a list of dicts. Drawn as SVG so the page needs no
    inline style (Content-Security-Policy)."""
    top = max((r[value] for r in rows), default=0) or 1
    return "".join(f'<div class="bar-row"><span class="bar-label">{escape(str(r[label]))}</span>'
                   f'<svg class="bar" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">'
                   f'<rect class="bar-track" width="100" height="8"/><rect class="bar-fill" width="{100 * r[value] / top:.1f}" height="8"/></svg>'
                   f'<span class="bar-n">{r[value]}</span></div>' for r in rows)
