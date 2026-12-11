"""Charts as inline SVG strings. Standard library only; colours come from CSS classes (``dashboard/ui.py`` CSS), never from here.

Neutral series are dashed or thin, the one highlighted series is thick and solid, so states stay distinct without colour.
Every chart carries its evidence label ([SIM] or [LAB]) as text inside the drawing.
"""
from __future__ import annotations

from html import escape

W, H, PAD_L, PAD_R, PAD_T, PAD_B = 560, 250, 40, 128, 30, 28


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


def columns(rows: list, evidence: str, title: str) -> str:
    """Vertical neutral bars, one per (label, count); every sixth label is written, the largest count is marked."""
    if not rows:
        return ""
    w, h, pl, pb, pt = 520, 220, 30, 26, 30
    top = max(c for _, c in rows) or 1
    slot = (w - pl - 8) / len(rows)
    out = [f'<svg class="cdp-chart" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title)} [{evidence}]">',
           f'<text class="tag" x="{pl}" y="16">{escape(title)} [{evidence}]</text>',
           f'<line class="axis" x1="{pl}" y1="{h - pb}" x2="{w - 8}" y2="{h - pb}"/>',
           f'<text class="tick" x="{pl - 6}" y="{pt + 4}" text-anchor="end">{top}</text>',
           f'<text class="tick" x="{pl - 6}" y="{h - pb + 4}" text-anchor="end">0</text>']
    for i, (label, c) in enumerate(rows):
        bh = (h - pb - pt) * c / top
        x = pl + i * slot + slot * 0.15
        if c:
            out.append(f'<rect class="col" x="{x:.1f}" y="{h - pb - bh:.1f}" width="{slot * 0.7:.1f}" height="{bh:.1f}">'
                       f'<title>{escape(str(label))}: {c}</title></rect>')
        if i % 6 == 0 or i == len(rows) - 1:
            out.append(f'<text class="tick" x="{x + slot * 0.35:.1f}" y="{h - 8}" text-anchor="middle">{escape(str(label))}</text>')
    return "".join(out) + "</svg>"


def session_timeline(start, end, commands: list, decisions: list, profiles: list, contained_at, evidence: str) -> str:
    """One session on a time axis: deception profile bands, command ticks, decision dots (filled = applied, hollow = not)
    and a containment line. Times are seconds from the start; ``profiles`` is [(seconds, name)]."""
    span = (end - start) if end and start is not None and end > start else None
    if span is None:
        return ""
    w, h, pl, pr = 700, 150, 8, 8
    x = lambda s: pl + (w - pl - pr) * max(0.0, min(1.0, s / span))          # noqa: E731
    out = [f'<svg class="cdp-chart" viewBox="0 0 {w} {h}" role="img" aria-label="Session timeline [{evidence}]">',
           f'<text class="tag" x="{pl}" y="14">Session timeline [{evidence}]</text>',
           f'<text class="tick" x="{pl}" y="34">Deception</text>']
    bands = profiles or [(0.0, None)]
    for i, (s0, name) in enumerate(bands):
        x0, x1 = x(s0), x(bands[i + 1][0]) if i + 1 < len(bands) else x(span)
        out.append(f'<rect class="band{" alt" if i % 2 else ""}" x="{x0:.1f}" y="40" width="{max(x1 - x0, 1):.1f}" height="20"/>')
        if name and x1 - x0 > 70:
            out.append(f'<text class="tick" x="{x0 + 5:.1f}" y="54">{escape(name)}</text>')
    if not profiles:
        out.append(f'<text class="tick" x="{w / 2:.1f}" y="54" text-anchor="middle">unchanged</text>')
    out.append(f'<text class="tick" x="{pl}" y="80">Commands</text>')
    for s in commands:
        out.append(f'<line class="cmd" x1="{x(s):.1f}" y1="86" x2="{x(s):.1f}" y2="98"/>')
    out.append(f'<text class="tick" x="{pl}" y="116">Agent</text>')
    for s, applied in decisions:
        out.append(f'<circle class="{"dec-on" if applied else "dec-off"}" cx="{x(s):.1f}" cy="124" r="4"/>')
    if contained_at is not None:
        cx = x(contained_at)
        out.append(f'<line class="contain" x1="{cx:.1f}" y1="36" x2="{cx:.1f}" y2="132"/>'
                   f'<text class="tick key" x="{cx + 4:.1f}" y="144">contained</text>')
    out.append(f'<line class="axis" x1="{pl}" y1="134" x2="{w - pr}" y2="134"/>')
    return "".join(out) + "</svg>"
