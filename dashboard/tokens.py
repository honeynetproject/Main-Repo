"""Design tokens (D-355, D-406): the only file that writes a colour. Standard library only.

Everything else reads these sets through CSS custom properties: ``css()`` builds the theme stylesheet that
``dashboard/app.py`` serves, and ``static/dashboard.css`` only uses ``var(--name)``.

The Signal Line world (D-406): warm near-white or near-black grounds with a red-brown undertone, an ink top bar as the
shell, and one blood-red accent (owner, 2026-12-11: "a red like blood undertone" instead of the pink burgundy). Blood red is
reserved for the live path of the platform and for what the platform did (a deception applied, a block, something to
notice); the attacker's record stays in ink. Text is one solid colour in each mode; hierarchy comes from size and weight.
Depth is one surface step lighter than the page, a hairline border (``BORDER_ALPHA`` of the text colour) and a soft shadow.
``accent`` is the red that text and the primary button use (4.5:1); ``blood`` is the deeper red of graphics (the line, rings,
bars, decision marks, deception bands; 3:1 is enough there), so dark mode can stay blood red instead of turning vermilion.
In light mode the two are the same colour.
"""
from __future__ import annotations

BORDER_ALPHA = 0.08   # hairline border: 6-10 % of the text colour over the surface beneath it

LIGHT = {
    "bg": "#F3EEEE", "surface": "#FFFAFA", "text": "#1C1211", "accent": "#8C0B0B", "on_accent": "#FFFFFF",
    "chart_1": "#3B2E2C", "chart_2": "#6C5F5C", "chart_3": "#918480",
    "shell": "#1C1211", "on_shell": "#F3EBE8", "shell_mark": "#EB4545", "tint": "#F7E7E4",
    "blood": "#8C0B0B", "on_blood": "#FFFFFF",
}
DARK = {
    "bg": "#120C0B", "surface": "#1B1312", "text": "#F2EAE7", "accent": "#EB4545", "on_accent": "#120C0B",
    "chart_1": "#D2C6C3", "chart_2": "#998C89", "chart_3": "#706461",
    "shell": "#0A0605", "on_shell": "#F2EAE7", "shell_mark": "#EB4545", "tint": "#241210",
    "blood": "#CC1F1F", "on_blood": "#FFFFFF",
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
