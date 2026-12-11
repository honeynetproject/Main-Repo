"""Design tokens (D-355, D-406, D-407): the only file that writes a colour. Standard library only.

Everything else reads these sets through CSS custom properties: ``css()`` builds the theme stylesheet that
``dashboard/app.py`` serves, and ``static/dashboard.css`` only uses ``var(--name)``.

The category standard (D-407, owner 2026-12-11, craft bar Stripe and Sentry): a white or near-black content surface on a
slightly tinted page, a sidebar, hairline borders and soft shadows. Red is the brand and the critical state: ``accent`` is
the red of text and marks (4.5:1), ``blood`` the red of fills that carry ``on_blood`` text (owner: dark mode #B02727 for
fills, a lighter shade for red text). Green (``ok``) and amber (``warn``) are reserved for healthy and degraded status and
always come with a word; each has a ``*_tint`` badge ground. ``muted`` is secondary text.
"""
from __future__ import annotations

BORDER_ALPHA = 0.09   # hairline border: 6-10 % of the text colour over the surface beneath it

LIGHT = {
    "bg": "#F3EEEE", "surface": "#FFFFFF", "sidebar": "#FFFFFF", "text": "#1C1211", "muted": "#554A47",
    "accent": "#8C0B0B", "on_accent": "#FFFFFF", "blood": "#8C0B0B", "on_blood": "#FFFFFF", "tint": "#F7E7E4",
    "ok": "#1E7A4C", "ok_tint": "#E5F3EB", "warn": "#8A5300", "warn_tint": "#FBEFD8",
    "chart_1": "#3B2E2C", "chart_2": "#6C5F5C", "chart_3": "#918480",
}
DARK = {
    "bg": "#120C0B", "surface": "#1B1312", "sidebar": "#150F0E", "text": "#F2EAE7", "muted": "#B5A9A5",
    "accent": "#E05252", "on_accent": "#120C0B", "blood": "#B02727", "on_blood": "#FFFFFF", "tint": "#241210",
    "ok": "#5DC48D", "ok_tint": "#132A1E", "warn": "#E3B04B", "warn_tint": "#2D2210",
    "chart_1": "#D2C6C3", "chart_2": "#998C89", "chart_3": "#706461",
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
