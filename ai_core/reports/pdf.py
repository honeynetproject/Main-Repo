"""Deterministic report PDF writer (D-367): embedded TrueType subsets, tables, vector figures, a contents list and
"Page n of N", standard library only.

``Doc`` lays blocks out on A4 pages (headings with automatic numbers, paragraphs, tables that repeat their header across
pages, figures drawn with vector operators, notes) and ``render`` writes the file. Text is never interpreted as markup:
attacker-typed commands go through ``clean`` only, which shows a control character or a character the font lacks as a
visible escape (``\\x1b``, ``\\u202e``) instead of dropping it. The output has no random identifier and no timestamp except
the creation time the caller passes, and the compression level is fixed, so the same blocks always give the same bytes.
Every colour, size and font name comes from ``tokens``.
"""
from __future__ import annotations

import hashlib
import re
import zlib
from datetime import datetime
from typing import Callable, Dict, List, Optional, Sequence

from . import tokens as T
from .ttf import TTF

PRODUCER = "cdp-report-pdf-v2"


def _rg(name: str) -> str:
    h = T.COLOURS[name].lstrip("#")
    return " ".join(f"{int(h[i:i + 2], 16) / 255:.3f}" for i in (0, 2, 4))


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class Canvas:
    """A figure's drawing surface: origin top-left of the figure box, y grows downward, units are points."""

    def __init__(self, doc: "Doc", x: float, y: float, w: float, h: float):
        self.doc, self.x, self.y, self.w, self.h = doc, x, y, w, h
        self.ops = doc.pages[doc.pi]

    def width(self, s: str, size: float, font: str = "text") -> float:
        return self.doc.width(font, size, self.doc.clean(font, s))

    def rect(self, x, y, w, h, fill: Optional[str] = None, stroke: Optional[str] = None, lw: float = T.RULES["fine"]):
        px, py = self.x + x, T.PAGE_H - (self.y + y + h)
        if fill:
            self.ops.append(f"{_rg(fill)} rg {px:.2f} {py:.2f} {w:.2f} {h:.2f} re f")
        if stroke:
            self.ops.append(f"{_rg(stroke)} RG {lw:.2f} w {px:.2f} {py:.2f} {w:.2f} {h:.2f} re S")

    def line(self, x1, y1, x2, y2, colour: str = "text", lw: float = T.RULES["fine"], dash: str = ""):
        a, b = (self.x + x1, T.PAGE_H - (self.y + y1)), (self.x + x2, T.PAGE_H - (self.y + y2))
        self.ops.append(f"{_rg(colour)} RG {lw:.2f} w [{dash}] 0 d {a[0]:.2f} {a[1]:.2f} m {b[0]:.2f} {b[1]:.2f} l S [] 0 d")

    def poly(self, points: Sequence, colour: str = "text", lw: float = 1.5):
        pts = [(self.x + x, T.PAGE_H - (self.y + y)) for x, y in points]
        path = f"{pts[0][0]:.2f} {pts[0][1]:.2f} m " + " ".join(f"{x:.2f} {y:.2f} l" for x, y in pts[1:])
        self.ops.append(f"{_rg(colour)} RG {lw:.2f} w 1 j 1 J {path} S")

    def dot(self, x, y, r: float, fill: str = "text"):
        k, cx, cy = 0.5523 * r, self.x + x, T.PAGE_H - (self.y + y)
        self.ops.append(f"{_rg(fill)} rg {cx + r:.2f} {cy:.2f} m "
                        f"{cx + r:.2f} {cy + k:.2f} {cx + k:.2f} {cy + r:.2f} {cx:.2f} {cy + r:.2f} c "
                        f"{cx - k:.2f} {cy + r:.2f} {cx - r:.2f} {cy + k:.2f} {cx - r:.2f} {cy:.2f} c "
                        f"{cx - r:.2f} {cy - k:.2f} {cx - k:.2f} {cy - r:.2f} {cx:.2f} {cy - r:.2f} c "
                        f"{cx + k:.2f} {cy - r:.2f} {cx + r:.2f} {cy - k:.2f} {cx + r:.2f} {cy:.2f} c f")

    def text(self, x, y, s: str, size: float = T.SIZES["small"], font: str = "text", colour: str = "text",
             anchor: str = "start") -> None:
        s = self.doc.clean(font, s)
        w = self.doc.width(font, size, s)
        x -= w / 2 if anchor == "middle" else w if anchor == "end" else 0
        self.doc.put(self.ops, font, size, self.x + x, self.y + y, s, colour)


class Doc:
    def __init__(self, title: str, created: str, *, header_left: str = "", header_right: str = "",
                 footer_left: str = ""):
        self.title, self.created = title, created
        self.header_left, self.header_right, self.footer_left = header_left, header_right, footer_left
        self.fonts: Dict[str, TTF] = {k: TTF((T.FONT_DIR / f).read_bytes()) for k, (f, _) in T.FONTS.items()}
        self.used: Dict[str, set] = {k: set() for k in self.fonts}
        self._adv: Dict[tuple, float] = {}
        self.pages: List[List[str]] = []
        self.pi = 0                          # index of the page being drawn
        self._held: List[dict] = []          # consecutive headings with nothing drawn after them (kept with the next block)
        self.sec = [0, 0]
        self.n_table = self.n_fig = 0
        self.toc: List[tuple] = []
        self.blocks: List[dict] = []          # what was laid out, for tests: kind, tag, text, headers, rows
        self.toc_at: Optional[tuple] = None
        self.W = T.PAGE_W - 2 * T.MARGIN_X
        self.limit = T.PAGE_H - T.MARGIN_BOTTOM
        self.new_page()

    # ---- text ---------------------------------------------------------------------------------------------
    def clean(self, font: str, text) -> str:
        f, out = self.fonts[font], []
        for ch in str(text):
            o = ord(ch)
            if o < 32 and ch != "\n" or 127 <= o < 160:
                out.append(f"\\x{o:02x}")
                continue
            try:
                ch.encode("cp1252")
                shown = ch == "\n" or f.has(ch)
            except UnicodeEncodeError:
                shown = False
            out.append(ch if shown else (f"\\u{o:04x}" if o < 0x10000 else f"\\U{o:08x}"))
        return "".join(out)

    def width(self, font: str, size: float, s: str) -> float:
        f, total = self.fonts[font], 0
        for ch in s:
            k = (font, ch)
            if k not in self._adv:
                self._adv[k] = f.advance(ch)
            total += self._adv[k]
        return total * size / f.upm

    def wrap(self, font: str, size: float, text, width: float) -> List[str]:
        lines: List[str] = []
        for para in self.clean(font, text).split("\n"):
            line = ""
            for word in para.split(" "):
                while self.width(font, size, word) > width:        # a token wider than the column: split it
                    k = 1
                    while k < len(word) and self.width(font, size, word[:k + 1]) <= width:
                        k += 1
                    if line:
                        lines.append(line)
                        line = ""
                    lines.append(word[:k])
                    word = word[k:]
                cand = word if not line else line + " " + word
                if line and self.width(font, size, cand) > width:
                    lines.append(line)
                    cand = word
                line = cand
            lines.append(line)
        return lines

    def put(self, ops: list, font: str, size: float, x: float, y_base: float, s: str, colour: str = "text") -> None:
        if not s:
            return
        self.used[font].update(s)
        pdf = _esc(s.encode("cp1252").decode("latin-1"))
        ops.append(f"BT {_rg(colour)} rg /F{font} {size} Tf {x:.2f} {T.PAGE_H - y_base:.2f} Td ({pdf}) Tj ET")

    def _lines(self, font, size, lead, lines, x, colour="text", align="l", width=None, first_top=None):
        """Draw wrapped lines at self.y and advance it (or draw at ``first_top`` and leave it); they must fit the page."""
        top = self.y if first_top is None else first_top
        self._held = []
        for ln in lines:
            base = top + (lead - size) / 2 + size * 0.82
            w = self.width(font, size, ln)
            xx = x if align == "l" else x + (width - w if align == "r" else (width - w) / 2)
            self.put(self.pages[self.pi], font, size, xx, base, ln, colour)
            top += lead
        if first_top is None:
            self.y = top
        return top

    # ---- page flow ----------------------------------------------------------------------------------------
    def new_page(self) -> None:
        self.pages.append([f"{_rg('page')} rg 0 0 {T.PAGE_W} {T.PAGE_H} re f"])
        self.pi = len(self.pages) - 1
        self.y = T.MARGIN_TOP

    def ensure(self, h: float) -> None:
        """Start a new page when ``h`` does not fit; headings with nothing drawn after them move along with the block."""
        if self.y + h <= self.limit:
            return
        held = [x for x in self._held if x["page"] == self.pi]
        if held and held[0]["top"]:
            held = []                                  # the chain already starts the page: moving it gains nothing
        if held:
            del self.pages[self.pi][held[0]["start"]:]
        self.new_page()
        for x in held:
            x["start"], x["page"], x["top"] = len(self.pages[self.pi]), self.pi, self.y == T.MARGIN_TOP
            self._draw_heading(*x["args"])
            level, num, text = x["args"]
            self.toc[x["toc"]] = (level, num, text, len(self.pages))
        self._held = held

    def _rule(self, y: float, colour: str, lw: float, x0: Optional[float] = None, x1: Optional[float] = None) -> None:
        x0 = T.MARGIN_X if x0 is None else x0
        x1 = T.MARGIN_X + self.W if x1 is None else x1
        self._held = []
        self.pages[self.pi].append(f"{_rg(colour)} RG {lw:.2f} w {x0:.2f} {T.PAGE_H - y:.2f} m {x1:.2f} {T.PAGE_H - y:.2f} l S")

    def title_block(self, title: str, kicker: str, subtitle: str, meta: Sequence[Sequence[str]]) -> None:
        S = T.SIZES
        self._lines("strong", S["furniture"], 12, [kicker], T.MARGIN_X, "muted")
        self.y += 18
        h = S["title"] * 1.25
        self._lines("display", S["title"], h, self.wrap("display", S["title"], title, self.W), T.MARGIN_X)
        self.y += 4
        self._rule(self.y, "accent", 1.5)
        self.y += 12
        self._lines("italic", S["subtitle"], S["subtitle"] * 1.4, self.wrap("italic", S["subtitle"], subtitle, self.W), T.MARGIN_X, "muted")
        self.y += 14
        sz, lead = S["small"], S["small"] * T.LEADING["small"]
        lw = 112.0
        self._rule(self.y, "rule", T.RULES["hair"])
        for label, value in meta:
            lines = self.wrap("text", sz, value, self.W - lw)
            rh = max(len(lines), 1) * lead + 2 * T.SPACE["cell_y"]
            self._lines("strong", sz, lead, [label], T.MARGIN_X, first_top=self.y + T.SPACE["cell_y"])
            self._lines("text", sz, lead, lines, T.MARGIN_X + lw, first_top=self.y + T.SPACE["cell_y"])
            self.y += rh
            self._rule(self.y, "rule", T.RULES["hair"])
        self.y += 16

    def contents_here(self) -> None:
        """Reserve this spot (page 1) for the contents list, drawn once the page numbers are known."""
        self.toc_at = (len(self.pages) - 1, self.y)

    def page_break(self) -> None:
        self.new_page()

    def heading(self, level: int, text: str) -> None:
        if level == 1:
            self.sec[0] += 1
            self.sec[1] = 0
            num = str(self.sec[0])
            self.ensure(T.SPACE["before_h1"] + T.SIZES["h1"] * 1.2 + T.SPACE["after_h1"] + 70)
        else:
            self.sec[1] += 1
            num = f"{self.sec[0]}.{self.sec[1]}"
            self.ensure(T.SPACE["before_h2"] + T.SIZES["h2"] * 1.3 + T.SPACE["after_h2"] + 50)
        held = [x for x in self._held if x["page"] == self.pi]
        entry = {"page": self.pi, "start": len(self.pages[self.pi]), "args": (level, num, text), "top": self.y == T.MARGIN_TOP}
        self._draw_heading(level, num, text)
        self.toc.append((level, num, text, len(self.pages)))
        entry["toc"] = len(self.toc) - 1
        self._held = held + [entry]

    def _draw_heading(self, level: int, num: str, text: str) -> None:
        S = T.SIZES
        if level == 1:
            if self.y > T.MARGIN_TOP:
                self.y += T.SPACE["before_h1"]
            h, nw = S["h1"] * T.LEADING["h1"], 26.0
            self._lines("strong", S["h1"], h, [num], T.MARGIN_X, "accent", first_top=self.y)
            self._lines("display", S["h1"], h, self.wrap("display", S["h1"], text, self.W - nw), T.MARGIN_X + nw)
            self.y += 3
            self._rule(self.y, "accent", T.RULES["fine"])
            self.y += T.SPACE["after_h1"]
        else:
            if self.y > T.MARGIN_TOP:
                self.y += T.SPACE["before_h2"]
            h, nw = S["h2"] * T.LEADING["h2"], 30.0
            self._lines("strong", S["h2"], h, [num], T.MARGIN_X, "accent", first_top=self.y)
            self._lines("strong", S["h2"], h, self.wrap("strong", S["h2"], text, self.W - nw), T.MARGIN_X + nw)
            self.y += T.SPACE["after_h2"]

    def para(self, text: str, tag: str = "", *, font: str = "text", size: float = T.SIZES["body"],
             lead_key: str = "body", colour: str = "text", indent: float = 0.0) -> None:
        lead = size * T.LEADING[lead_key]
        self.blocks.append({"kind": "para", "tag": tag, "text": text})
        lines = self.wrap(font, size, text + (f" [{tag}]" if tag else ""), self.W - indent)
        for ln in lines:
            self.ensure(lead)
            self._lines(font, size, lead, [ln], T.MARGIN_X + indent, colour)
        self.y += T.SPACE["para"]

    def bullets(self, items: Sequence[str], tag: str = "") -> None:
        sz, lead = T.SIZES["body"], T.SIZES["body"] * T.LEADING["body"]
        for it in items:
            self.blocks.append({"kind": "bullet", "tag": tag, "text": it})
            lines = self.wrap("text", sz, it + (f" [{tag}]" if tag else ""), self.W - 16)
            for i, ln in enumerate(lines):
                self.ensure(lead)
                if i == 0:
                    self._lines("strong", sz, lead, [chr(0x2013)], T.MARGIN_X + 2, "accent")
                    self.y -= lead
                self._lines("text", sz, lead, [ln], T.MARGIN_X + 16)
            self.y += 2
        self.y += T.SPACE["para"] - 2

    def note(self, text: str) -> None:
        sz, lead = T.SIZES["small"], T.SIZES["small"] * T.LEADING["small"]
        lines = self.wrap("italic", sz, "Note. " + text, self.W)
        self.ensure(len(lines) * lead)                                          # a note is never split across pages
        for ln in lines:
            self.ensure(lead)
            self._lines("italic", sz, lead, [ln], T.MARGIN_X, "muted")
        self.y += T.SPACE["para"]

    # ---- tables and figures -------------------------------------------------------------------------------
    def table(self, caption: str, headers: Sequence[str], rows: Sequence[Sequence], widths: Sequence[float],
              aligns: Optional[Sequence[str]] = None, tag: str = "", note: str = "") -> None:
        self.n_table += 1
        self.blocks.append({"kind": "table", "tag": tag, "text": caption, "note": note, "headers": list(headers),
                            "rows": [list(r) for r in rows]})
        sz, lead = T.SIZES["small"], T.SIZES["small"] * T.LEADING["small"]
        cx, cy = T.SPACE["cell_x"], T.SPACE["cell_y"]
        total = float(sum(widths))
        cw = [self.W * w / total for w in widths]
        aligns = list(aligns or ["l"] * len(headers))
        head = [self.wrap("strong", sz, h, cw[i] - 2 * cx) for i, h in enumerate(headers)]
        body = [[self.wrap("text", sz, c, cw[i] - 2 * cx) for i, c in enumerate(r)] for r in rows]
        height = lambda cells: max(len(c) for c in cells) * lead + 2 * cy      # noqa: E731 - local helper
        cap = self.wrap("strong", sz, f"Table {self.n_table}. {caption}" + (f" [{tag}]" if tag else ""), self.W)

        def draw_row(cells, font, rh):
            x = T.MARGIN_X
            for i, lines in enumerate(cells):
                self._lines(font, sz, lead, lines, x + cx, align=aligns[i], width=cw[i] - 2 * cx, first_top=self.y + cy)
                x += cw[i]
            self.y += rh

        def draw_head(label):
            if label:
                self._lines("italic", sz, lead, [label], T.MARGIN_X, "muted")
            self._rule(self.y, "text", T.RULES["heavy"])
            draw_row(head, "strong", height(head))
            self._rule(self.y, "text", T.RULES["fine"])

        first = height(body[0]) if body else 0
        whole = len(cap) * lead + 6 + height(head) + sum(height(r) for r in body) + 8
        if len(body) <= 14 and whole <= self.limit - T.MARGIN_TOP - 70:       # a short table is not split across pages
            self.ensure(whole)
        self.ensure(len(cap) * lead + 6 + height(head) + first + 8)
        self._lines("strong", sz, lead, cap, T.MARGIN_X)
        self.y += 6
        draw_head("")
        for r in body:
            rh = height(r)
            if self.y + rh > self.limit:
                self._rule(self.y, "text", T.RULES["fine"])
                self.new_page()
                draw_head(f"Table {self.n_table} (continued)")
            draw_row(r, "text", rh)
            self._rule(self.y, "rule", T.RULES["hair"])
        self._rule(self.y, "text", T.RULES["fine"])
        self.y += 6
        if note:
            self.note(note)
        else:
            self.y += T.SPACE["block"] - 6

    def figure(self, caption: str, height: float, paint: Callable[[Canvas], None], tag: str = "", note: str = "") -> None:
        self.n_fig += 1
        self.blocks.append({"kind": "figure", "tag": tag, "text": caption, "note": note})
        sz, lead = T.SIZES["small"], T.SIZES["small"] * T.LEADING["small"]
        cap = self.wrap("strong", sz, f"Figure {self.n_fig}. {caption}" + (f" [{tag}]" if tag else ""), self.W)
        self.ensure(height + 8 + len(cap) * lead + 24)
        self._held = []
        paint(Canvas(self, T.MARGIN_X, self.y, self.W, height))
        self.y += height + 8
        self._lines("strong", sz, lead, cap, T.MARGIN_X)
        self.y += 6
        if note:
            self.note(note)
        else:
            self.y += T.SPACE["block"] - 6

    # ---- output -------------------------------------------------------------------------------------------
    def _furniture(self) -> None:
        n = len(self.pages)
        sz = T.SIZES["furniture"]
        if self.toc_at is not None:
            page, y = self.toc_at
            self.pi, self.y = page, y                                          # draw on the contents page
            lead = T.SIZES["small"] * 1.55
            self._lines("strong", T.SIZES["small"], lead, ["Contents"], T.MARGIN_X)
            for level, num, text, pg in self.toc:
                if self.y + lead > self.limit:
                    raise ValueError("the contents list does not fit on its page")
                ind = 0 if level == 1 else 18
                font = "strong" if level == 1 else "text"
                label = f"{num}  {text}"
                lw = self.width(font, T.SIZES["small"], label)
                pw = self.width("text", T.SIZES["small"], str(pg))
                self._lines(font, T.SIZES["small"], lead, [label], T.MARGIN_X + ind)
                self._lines("text", T.SIZES["small"], lead, [str(pg)], T.MARGIN_X, align="r", width=self.W, first_top=self.y - lead)
                ly = self.y - lead / 2 + 2
                self.pages[page].append(f"{_rg('rule')} RG 0.5 w [0.6 2.4] 0 d {T.MARGIN_X + ind + lw + 6:.2f} {T.PAGE_H - ly:.2f} m "
                                        f"{T.MARGIN_X + self.W - pw - 6:.2f} {T.PAGE_H - ly:.2f} l S [] 0 d")
            self.pi = len(self.pages) - 1
        for i, ops in enumerate(self.pages):
            if i > 0:
                self.put(ops, "text", sz, T.MARGIN_X, T.HEADER_Y, self.clean("text", self.header_left), "muted")
                s = self.clean("text", self.header_right)
                self.put(ops, "text", sz, T.MARGIN_X + self.W - self.width("text", sz, s), T.HEADER_Y, s, "muted")
                ops.append(f"{_rg('rule')} RG {T.RULES['hair']} w {T.MARGIN_X:.2f} {T.PAGE_H - T.HEADER_Y - 8:.2f} m "
                           f"{T.MARGIN_X + self.W:.2f} {T.PAGE_H - T.HEADER_Y - 8:.2f} l S")
            ops.append(f"{_rg('rule')} RG {T.RULES['hair']} w {T.MARGIN_X:.2f} {T.PAGE_H - T.FOOTER_Y + 13:.2f} m "
                       f"{T.MARGIN_X + self.W:.2f} {T.PAGE_H - T.FOOTER_Y + 13:.2f} l S")
            self.put(ops, "text", sz, T.MARGIN_X, T.FOOTER_Y, self.clean("text", self.footer_left), "muted")
            s = f"Page {i + 1} of {n}"
            self.put(ops, "text", sz, T.MARGIN_X + self.W - self.width("text", sz, s), T.FOOTER_Y, s, "muted")

    def render(self) -> bytes:
        self._furniture()
        names = sorted(k for k in self.fonts if self.used[k])
        n, font_obj = 3, {}
        for k in names:
            font_obj[k] = n + 2
            n += 3
        first_page, pages = n, len(self.pages)
        res = "<< /Font << " + " ".join(f"/F{k} {font_obj[k]} 0 R" for k in names) + " >> >>"
        objs: List[bytes] = [b"<< /Type /Catalog /Pages 2 0 R /Lang (en) /ViewerPreferences << /DisplayDocTitle true >> >>",
                             ("<< /Type /Pages /Kids [" + " ".join(f"{first_page + 2 * i} 0 R" for i in range(pages))
                              + f"] /Count {pages} >>").encode()]
        for k in names:
            f, ps = self.fonts[k], T.FONTS[k][1]
            chars = sorted(self.used[k])
            raw = f.subset(chars)
            tag = "".join(chr(65 + b % 26) for b in hashlib.md5((ps + "".join(chars)).encode()).digest()[:6])
            sc = 1000 / f.upm
            flags = 32 | (2 if k != "display" else 0) | (64 if k == "italic" else 0)
            widths = []
            for code in range(32, 256):
                ch = bytes([code]).decode("cp1252", errors="replace")
                widths.append(0 if ch == chr(0xFFFD) else round(f.advance(ch) * sc))
            objs.append((f"<< /Type /FontDescriptor /FontName /{tag}+{ps} /Flags {flags} /FontBBox "
                         f"[{' '.join(str(round(v * sc)) for v in f.bbox)}] /ItalicAngle {f.italic_angle:g} "
                         f"/Ascent {round(f.ascent * sc)} /Descent {round(f.descent * sc)} /CapHeight {round(f.cap_height * sc)} "
                         f"/StemV {110 if k == 'strong' else 80} /FontFile2 {len(objs) + 2} 0 R >>").encode())
            z = zlib.compress(raw, 9)
            objs.append(f"<< /Length {len(z)} /Length1 {len(raw)} /Filter /FlateDecode >>\nstream\n".encode() + z + b"\nendstream")
            objs.append((f"<< /Type /Font /Subtype /TrueType /BaseFont /{tag}+{ps} /FirstChar 32 /LastChar 255 /Widths "
                         f"[{' '.join(map(str, widths))}] /FontDescriptor {len(objs) - 1} 0 R /Encoding /WinAnsiEncoding >>").encode())
        for i, ops in enumerate(self.pages):
            z = zlib.compress("\n".join(ops).encode("latin-1"), 9)
            objs.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {T.PAGE_W} {T.PAGE_H}] /Resources {res} "
                         f"/Contents {first_page + 2 * i + 1} 0 R >>").encode())
            objs.append(f"<< /Length {len(z)} /Filter /FlateDecode >>\nstream\n".encode() + z + b"\nendstream")
        info = f"<< /Title ({_esc(self.clean('text', self.title).encode('ascii', 'replace').decode())}) /Producer ({PRODUCER})"
        try:
            info += datetime.fromisoformat(self.created.replace("Z", "+00:00")).strftime(" /CreationDate (D:%Y%m%d%H%M%SZ)")
        except ValueError:
            pass
        objs.append((info + " >>").encode())
        out, offsets = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"), []
        for num, body in enumerate(objs, start=1):
            offsets.append(len(out))
            out += f"{num} 0 obj\n".encode() + body + b"\nendobj\n"
        file_id = hashlib.md5(bytes(out)).hexdigest()
        xref = len(out)
        out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
        for off in offsets:
            out += f"{off:010d} 00000 n \n".encode()
        out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Info {len(objs)} 0 R /ID [<{file_id}> <{file_id}>] >>\n"
                f"startxref\n{xref}\n%%EOF\n").encode()
        return bytes(out)


def extract_text(pdf: bytes) -> str:
    """The text the report shows, in drawing order, one string per line (tests and the consistency check)."""
    out = []
    for m in re.finditer(rb"<< /Length \d+ /Filter /FlateDecode >>\nstream\n(.*?)\nendstream", pdf, re.S):
        data = zlib.decompress(m.group(1)).decode("latin-1")
        for t in re.finditer(r"\(((?:\\.|[^\\)])*)\) Tj", data):
            s = re.sub(r"\\(.)", r"\1", t.group(1))
            out.append(s.encode("latin-1").decode("cp1252", errors="replace"))
    return "\n".join(out)
