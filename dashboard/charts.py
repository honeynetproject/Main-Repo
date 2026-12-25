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
    out = [f'<svg class="cdp-chart line" viewBox="0 0 {W} {H}" role="img" aria-label="{escape(title)} [{evidence}]">',
           f'<text class="tag" x="0" y="16">{escape(title)} [{evidence}]</text>',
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


def bars(rows: list, label: str, value: str, top=None) -> str:
    """Horizontal neutral bars with the number written out; ``rows`` is a list of dicts. Drawn as SVG so the page needs no
    inline style (Content-Security-Policy). ``top`` scales rows drawn one at a time against a shared maximum."""
    top = top or max((r[value] for r in rows), default=0) or 1
    return "".join(f'<div class="bar-row"><span class="bar-label">{escape(str(r[label]))}</span>'
                   f'<svg class="bar" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">'
                   f'<rect class="bar-track" width="100" height="8"/><rect class="bar-fill" width="{100 * r[value] / top:.1f}" height="8"/></svg>'
                   f'<span class="bar-n">{r[value]}</span></div>' for r in rows)


def columns(rows: list, evidence: str, title: str, every: int = 6, width: int = 330, from_end: bool = False) -> str:
    """Vertical neutral bars, one per (label, count); every ``every``-th label is written (counted from the last one
    when ``from_end``, else from the first, plus the last), the largest count is marked. The default drawing is sized
    for the 4-column side card (D-407), so its 11px labels stay near 11px on screen; a wider card passes ``width``."""
    if not rows:
        return ""
    w, h, pl, pb, pt = width, 200, 26, 24, 30
    top = max(c for _, c in rows) or 1
    slot = (w - pl - 8) / len(rows)
    out = [f'<svg class="cdp-chart columns" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title)} [{evidence}]">',
           f'<text class="tag" x="0" y="16">{escape(title)} [{evidence}]</text>',
           f'<line class="axis" x1="{pl}" y1="{h - pb}" x2="{w - 8}" y2="{h - pb}"/>',
           f'<text class="tick" x="{pl - 6}" y="{pt + 4}" text-anchor="end">{top}</text>',
           f'<text class="tick" x="{pl - 6}" y="{h - pb + 4}" text-anchor="end">0</text>']
    for i, (label, c) in enumerate(rows):
        bh = (h - pb - pt) * c / top
        x = pl + i * slot + slot * 0.15
        if c:
            out.append(f'<rect class="col" x="{x:.1f}" y="{h - pb - bh:.1f}" width="{slot * 0.7:.1f}" height="{bh:.1f}">'
                       f'<title>{escape(str(label))}: {c}</title></rect>')
        if ((len(rows) - 1 - i) % every == 0) if from_end else (i % every == 0 or (every > 1 and i == len(rows) - 1)):
            out.append(f'<text class="tick" x="{x + slot * 0.35:.1f}" y="{h - 8}" text-anchor="middle">{escape(str(label))}</text>')
    return "".join(out) + "</svg>"



def heatmap(heat: dict, evidence: str, title: str) -> str:
    """Counts on a grid (``heat``: ``rows``, ``cols``, ``values``, ``max``), one cell per row and column; the count
    sets the cell's opacity of the accent (one hue, light to dark), an empty cell is a faint track. Every cell has a
    tooltip; the flat view of the 3D activity chart (D-432) and its fallback without WebGL."""
    rows, cols, values = heat.get("rows") or [], heat.get("cols") or [], heat.get("values") or []
    if not rows or not cols:
        return ""
    top = heat.get("max") or 0
    lab, cw, ch, gap, pt = 58, 26, 22, 2, 30
    w, h = lab + len(cols) * cw + 8, pt + len(rows) * ch + 28
    out = [f'<svg class="cdp-chart heat" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title)} [{evidence}]">',
           f'<text class="tag" x="0" y="16">{escape(title)} [{evidence}]</text>']
    for r, name in enumerate(rows):
        y = pt + r * ch
        out.append(f'<text class="tick" x="{lab - 8}" y="{y + ch / 2 + 4:.1f}" text-anchor="end">{escape(str(name))}</text>')
        for c, col in enumerate(cols):
            n = values[r][c] if r < len(values) and c < len(values[r]) else 0
            x = lab + c * cw
            level = 0.18 + 0.82 * n / top if n and top else 0
            cls = "heat-cell" if n else "heat-empty"
            out.append(f'<rect class="{cls}" x="{x + gap / 2:.1f}" y="{y + gap / 2:.1f}" width="{cw - gap}" height="{ch - gap}" rx="3"'
                       + (f' fill-opacity="{level:.2f}"' if n else "")
                       + f'><title>{escape(str(name))}, {escape(str(col))}:00 UTC: {n} session{"" if n == 1 else "s"}</title></rect>')
    for c, col in enumerate(cols):
        if c % 3 == 0:
            out.append(f'<text class="tick" x="{lab + c * cw + cw / 2:.1f}" y="{h - 8}" text-anchor="middle">{escape(str(col))}:00</text>')
    return "".join(out) + "</svg>"

TICK_STEPS = (5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400)


def elapsed_text(s: float) -> str:
    """An axis label: whole units only, never more than two digits per unit (``0``, ``30 s``, ``4 min``, ``1 h 30 min``)."""
    s = int(round(s))
    if s == 0:
        return "0"
    if s >= 86400 and s % 86400 == 0:
        return f"{s // 86400} d"
    if s >= 3600:
        return f"{s // 3600} h" + (f" {s % 3600 // 60} min" if s % 3600 else "")
    if s >= 60:
        return f"{s // 60} min" + (f" {s % 60} s" if s % 60 else "")
    return f"{s} s"


def time_ticks(span: float, most: int = 6) -> list:
    """Round elapsed times for the axis: the smallest step from ``TICK_STEPS`` that gives at most ``most`` intervals."""
    step = next((t for t in TICK_STEPS if span / t <= most), TICK_STEPS[-1])
    return [i * step for i in range(int(span // step) + 1)]


def _runs(decisions: list) -> list:
    """Consecutive decisions with the same mark and the same choice, as (first index, count)."""
    runs: list = []
    for i, d in enumerate(decisions):
        if runs and (decisions[runs[-1][0]]["kind"], decisions[runs[-1][0]]["label"]) == (d["kind"], d["label"]):
            runs[-1][1] += 1
        else:
            runs.append([i, 1])
    return runs


def session_timeline(span, commands: list, decisions: list, profiles: list, contained_at, evidence: str,
                     start_clock: str = "", observing: bool = False) -> str:
    """One session as three lanes on one time axis (seconds since the start):

    * Honeypot: the profile in force, by name; a deception profile is drawn in the accent, the default in a neutral tone.
      ``profiles`` is [(seconds, name, is_deception)]; empty means no profile change was recorded.
    * Attacker commands: one tick per command; ``commands`` is [(seconds, command text)], the text only in the tooltip.
    * Agent decisions: ``decisions`` is [{"t", "kind", "label", "tip"}] with kind ``on`` (changed the honeypot, filled),
      ``off`` (a change chosen but not applied, hollow) or ``noop`` (no change, a small neutral dot). Runs of the same
      mark and choice get one label: above the marks, else below them when that row is taken, flipped to the left of
      the mark at the right edge, and left out (the tooltip still has it) only when both rows are taken.
    * ``observing``: every decision was made in shadow mode, so the hollow mark means "not sent".

    A legend is drawn under the axis, and every mark has a tooltip (an SVG title: no script, so the page keeps its CSP)."""
    if not span or span <= 0:
        return ""
    w, lab_w, pr = 920, 132, 14          # sized for the full-width panel (D-406): text stays near body size
    pl, plot = lab_w, w - lab_w - pr
    x = lambda s: pl + plot * max(0.0, min(1.0, s / span))          # noqa: E731
    y_hp, y_cmd, y_dec, y_axis = 34, 82, 124, 158
    out = [f'<svg class="cdp-chart timeline" viewBox="0 0 {w} 222" role="img" '
           f'aria-label="Session timeline [{evidence}]: honeypot profile, attacker commands and agent decisions over time">',
           f'<text class="tag" x="10" y="18">Session timeline [{evidence}]</text>']
    # lane 1: the honeypot's profile
    out.append(f'<text class="lane" x="10" y="{y_hp + 15}">Honeypot</text>')
    if not profiles:
        out.append(f'<rect class="band" x="{pl}" y="{y_hp}" width="{plot}" height="22" rx="4"/>'
                   f'<text class="band-text" x="{pl + plot / 2:.1f}" y="{y_hp + 15}" text-anchor="middle">'
                   f'Default Cowrie the whole time (no profile change recorded)</text>')
    for i, (s0, name, deception) in enumerate(profiles):
        x0 = x(s0)
        x1 = x(profiles[i + 1][0]) if i + 1 < len(profiles) else x(span)
        width = max(x1 - x0 - (2 if i + 1 < len(profiles) else 0), 1)          # a 2px gap between segments
        cls = "band deception" if deception else "band"
        out.append(f'<g><title>{escape(name or "profile not recorded")}</title>'
                   f'<rect class="{cls}" x="{x0:.1f}" y="{y_hp}" width="{width:.1f}" height="22" rx="4"/>')
        if name and width > len(name) * 6.5 + 10:
            out.append(f'<text class="band-text{" on" if deception else ""}" x="{x0 + 6:.1f}" y="{y_hp + 15}">{escape(name)}</text>')
        out.append("</g>")
    # lane 2: attacker commands
    out.append(f'<text class="lane" x="10" y="{y_cmd + 4}">Attacker commands</text>'
               f'<text class="lane-sub" x="10" y="{y_cmd + 18}">{len(commands)} typed</text>')
    for s, text in commands:
        cx = x(s)
        out.append(f'<g><title>{escape(elapsed_text(s))}: {escape(text or "")}</title>'
                   f'<rect class="hit" x="{cx - 4:.1f}" y="{y_cmd - 12}" width="8" height="24"/>'
                   f'<line class="cmd" x1="{cx:.1f}" y1="{y_cmd - 8}" x2="{cx:.1f}" y2="{y_cmd + 8}"/></g>')
    # lane 3: agent decisions, labels first so the marks sit on top
    out.append(f'<text class="lane" x="10" y="{y_dec + 4}">Agent decisions</text>'
               f'<text class="lane-sub" x="10" y="{y_dec + 18}">{len(decisions)} made</text>')
    rows = {y_dec - 12: -1.0, y_dec + 19: -1.0}          # label row (baseline y) -> right end of its last label
    for first, n in _runs(decisions):
        d = decisions[first]
        if d["kind"] == "noop":
            continue
        text = d["label"] + (f" ×{n}" if n > 1 else "")
        tw, cx = len(text) * 7.4, x(d["t"])
        flip = cx - 4 + tw >= w - 4                                    # right edge: end the label at the mark
        lx = cx + 4 - tw if flip else cx - 4                           # estimated left end, for collisions only
        row = next((ry for ry, end in rows.items() if lx > end + 8), None)
        if row is not None:
            anchor = f'x="{cx + 4:.1f}" text-anchor="end"' if flip else f'x="{lx:.1f}"'
            out.append(f'<text class="dec-label" {anchor} y="{row}">{escape(text)}</text>')
            rows[row] = cx + 4 if flip else lx + tw
    for d in decisions:
        cx = x(d["t"])
        mark = (f'<circle class="dec-noop" cx="{cx:.1f}" cy="{y_dec}" r="2.5"/>' if d["kind"] == "noop" else
                f'<circle class="{"dec-on" if d["kind"] == "on" else "dec-off"}" cx="{cx:.1f}" cy="{y_dec}" r="5.5"/>')
        out.append(f'<g><title>{escape(d["tip"])}</title>'
                   f'<rect class="hit" x="{cx - 7:.1f}" y="{y_dec - 9}" width="14" height="18"/>{mark}</g>')
    if contained_at is not None:
        cx = x(contained_at)
        out.append(f'<line class="contain" x1="{cx:.1f}" y1="{y_hp - 4}" x2="{cx:.1f}" y2="{y_axis}"/>'
                   f'<text class="key" x="{cx + 4:.1f}" y="{y_hp - 6}">contained</text>')
    # the time axis
    out.append(f'<line class="axis" x1="{pl}" y1="{y_axis}" x2="{w - pr}" y2="{y_axis}"/>')
    ticks = time_ticks(span)
    for t in ticks:
        tx = x(t)
        anchor = "start" if t == 0 else "middle"
        out.append(f'<line class="axis" x1="{tx:.1f}" y1="{y_axis}" x2="{tx:.1f}" y2="{y_axis + 4}"/>'
                   f'<text class="tick" x="{tx:.1f}" y="{y_axis + 16}" text-anchor="{anchor}">{elapsed_text(t)}</text>')
    out.append(f'<text class="lane-sub" x="10" y="{y_axis + 16}">Time since start</text>')
    if start_clock:
        out.append(f'<text class="lane-sub" x="10" y="{y_axis + 30}">(started {escape(start_clock)})</text>')
    # legend
    ly, lx = 210, 10.0
    items = [("on", "Changed the honeypot"),
             ("off", "Chose a change, not sent (observing only)" if observing else "Chose a change that was not applied"),
             ("noop", "Chose no change"), ("cmd", "Command")]
    for kind, text in items:
        if kind == "cmd":
            out.append(f'<line class="cmd" x1="{lx + 4:.1f}" y1="{ly - 9}" x2="{lx + 4:.1f}" y2="{ly + 3}"/>')
        elif kind == "noop":
            out.append(f'<circle class="dec-noop" cx="{lx + 4:.1f}" cy="{ly - 3}" r="2.5"/>')
        else:
            out.append(f'<circle class="dec-{kind}" cx="{lx + 4:.1f}" cy="{ly - 3}" r="5"/>')
        out.append(f'<text class="legend" x="{lx + 14:.1f}" y="{ly + 1}">{text}</text>')
        lx += 14 + len(text) * 7.1 + 22
    return "".join(out) + "</svg>"
