"""Report design tokens (D-367): the only file in ``ai_core/reports`` that writes a colour, a size or a font name.

The colours of the burgundy scheme equal the dashboard's light tokens (``dashboard/tokens.py``; a test compares them,
the dashboard itself is never edited). Burgundy is spent on four things only: section-number marks, fine separators,
the key figure series and the title rule. Everything else is charcoal on ivory, and every figure and table stays legible
in grayscale (series differ by lightness, stroke weight and direct labels, never by hue alone).
"""
from __future__ import annotations

from pathlib import Path

COLOURS = {
    "page": "#FBF8F2",       # ivory page ground (a very light tint: prints as near-white)
    "text": "#1C1211",       # ink, same as the dashboard's light text
    "muted": "#5A4E50",      # running header and footer, notes (contrast 7:1 on the page)
    "accent": "#8C0B0B",     # blood red, same as the dashboard's light accent (D-406)
    "rule": "#C9C2BC",       # fine neutral separators and table rules
    "chart_1": "#3B2E2C",    # neutral series (dashboard chart_1)
    "chart_2": "#6C5F5C",    # (dashboard chart_2)
    "chart_3": "#918480",    # (dashboard chart_3), the lightest neutral
    "chart_fill": "#E6E0DA",  # light neutral area fill
}

FONT_DIR = Path(__file__).resolve().parent / "fonts"
# Salt Black Combat: the title and the major section headings only. Source Serif 4: everything else.
FONTS = {
    "display": ("Saltblackcombat-Regular.ttf", "SaltBlackCombat"),
    "text": ("SourceSerif4-Regular.ttf", "SourceSerif4"),
    "italic": ("SourceSerif4-Italic.ttf", "SourceSerif4-Italic"),
    "strong": ("SourceSerif4-SemiBold.ttf", "SourceSerif4-SemiBold"),
}

# Sizes in points. Body text is never below 10 pt; tables, captions and notes are 9.5 pt, the running header and
# footer 9 pt. Leading is a multiple of the size.
SIZES = {"title": 30, "h1": 18, "h2": 12.5, "body": 10.5, "small": 9.5, "furniture": 9, "subtitle": 12}
LEADING = {"body": 1.45, "small": 1.32, "h1": 1.2, "h2": 1.25}

PAGE_W, PAGE_H = 595.28, 841.89          # A4
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 64.0, 82.0, 72.0
HEADER_Y, FOOTER_Y = 48.0, PAGE_H - 40.0  # baselines, measured from the top
SPACE = {"para": 7.0, "before_h1": 22.0, "after_h1": 12.0, "before_h2": 12.0, "after_h2": 5.0, "block": 12.0,
         "cell_x": 4.0, "cell_y": 3.0}
RULES = {"hair": 0.4, "fine": 0.75, "heavy": 1.0}
