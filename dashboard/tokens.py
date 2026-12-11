"""Design tokens (D-355): the only file that writes a colour. Standard library only.

Everything else reads these sets through CSS custom properties: ``css()`` builds the theme stylesheet that
``dashboard/app.py`` serves, and ``static/dashboard.css`` only uses ``var(--name)``. The page is one neutral ground
tinted toward burgundy; the accent is spent on the primary button, the selection state and one key number per view. Text is one solid colour in each mode; hierarchy comes from size and weight.
Depth is one surface step lighter than the page plus a hairline border (``BORDER_ALPHA`` of the text colour).
"""
from __future__ import annotations

BORDER_ALPHA = 0.08   # hairline border: 6-10 % of the text colour over the surface beneath it

LIGHT = {
    "bg": "#F5EFEE", "surface": "#FCF9F8", "text": "#1D1214", "accent": "#7C1D33", "on_accent": "#FFFFFF",
    "chart_1": "#3A2E30", "chart_2": "#6B5F61", "chart_3": "#8F8385",
}
DARK = {
    "bg": "#130D0F", "surface": "#1B1215", "text": "#F1E9E7", "accent": "#D4637B", "on_accent": "#130D0F",
    "chart_1": "#CFC4C2", "chart_2": "#968A89", "chart_3": "#6E6362",
}
MODES = {"light": LIGHT, "dark": DARK}

# Faces (D-353, D-401). Display: page titles and section headings. Text: everything else. Mono: IDs, hashes, IPs, commands.
FONTS = {"display": "Salt Black Combat", "text": "Source Serif 4", "mono": "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"}


def _rgb(hex_colour: str) -> tuple:
    h = hex_colour.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def blend(fg: str, bg: str, alpha: float) -> str:
    """``fg`` at ``alpha`` over ``bg`` as a solid hex (what a hairline looks like on that surface)."""
    return "#" + "".join(f"{round(alpha * a + (1 - alpha) * b):02X}" for a, b in zip(_rgb(fg), _rgb(bg)))


def _linear(c: int) -> float:
    c /= 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def contrast(a: str, b: str) -> float:
    """WCAG 2.x contrast ratio of two hex colours."""
    la, lb = (0.2126 * _linear(r) + 0.7152 * _linear(g) + 0.0722 * _linear(bl) for r, g, bl in (_rgb(a), _rgb(b)))
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def border(mode: str) -> str:
    t = MODES[mode]
    return blend(t["text"], t["surface"], BORDER_ALPHA)


def block(t: dict) -> str:
    return "".join(f"--{k.replace('_', '-')}:{v};" for k, v in t.items())


def css() -> str:
    """The theme stylesheet (served as ``/tokens.css``). ``data-theme`` on ``<html>`` is ``light``, ``dark`` or ``system``
    (also when absent): system follows ``prefers-color-scheme``. The hairline is the text colour at BORDER_ALPHA."""
    hairline = f"--border:color-mix(in srgb,var(--text) {round(BORDER_ALPHA * 100)}%,transparent);"
    return (f":root{{{block(LIGHT)}{hairline}color-scheme:light}}\n"
            f"@media (prefers-color-scheme:dark){{:root:not([data-theme=\"light\"]):not([data-theme=\"dark\"]){{{block(DARK)}color-scheme:dark}}}}\n"
            f":root[data-theme=\"dark\"]{{{block(DARK)}color-scheme:dark}}\n"
            f":root[data-theme=\"light\"]{{{block(LIGHT)}color-scheme:light}}\n")
