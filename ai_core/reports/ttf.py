"""A minimal TrueType reader and subsetter for the report PDF (D-367), standard library only.

``TTF`` reads what the PDF writer needs (advance widths through the Unicode cmap, the font descriptor numbers) and
``subset`` returns a smaller font file that keeps every glyph id, so a simple TrueType font with WinAnsiEncoding stays
valid: unused glyph outlines are emptied, the optional tables (kerning, substitution, names) are dropped, and the
result is the same bytes for the same input. Only TrueType outlines (``glyf``) are supported.
"""
from __future__ import annotations

import struct
from typing import Dict, Iterable, Set

KEEP = ("cmap", "cvt ", "fpgm", "glyf", "head", "hhea", "hmtx", "loca", "maxp", "prep")


def _u16(d, o):
    return struct.unpack_from(">H", d, o)[0]


def _i16(d, o):
    return struct.unpack_from(">h", d, o)[0]


def _u32(d, o):
    return struct.unpack_from(">I", d, o)[0]


def _checksum(data: bytes) -> int:
    data += b"\0" * (-len(data) % 4)
    return sum(struct.unpack(">%dI" % (len(data) // 4), data)) & 0xFFFFFFFF


class TTF:
    def __init__(self, data: bytes):
        self.data = data
        n = _u16(data, 4)
        self.tables: Dict[str, bytes] = {}
        for i in range(n):
            tag = data[12 + 16 * i:16 + 16 * i].decode("latin-1")
            off, length = _u32(data, 20 + 16 * i), _u32(data, 24 + 16 * i)
            self.tables[tag] = data[off:off + length]
        if "glyf" not in self.tables:
            raise ValueError("only TrueType outlines (glyf) are supported")
        head, hhea, maxp = self.tables["head"], self.tables["hhea"], self.tables["maxp"]
        self.upm = _u16(head, 18)
        self.bbox = [_i16(head, 36), _i16(head, 38), _i16(head, 40), _i16(head, 42)]
        self.loca_long = _i16(head, 50) == 1
        self.ascent, self.descent = _i16(hhea, 4), _i16(hhea, 6)
        self.n_metrics, self.n_glyphs = _u16(hhea, 34), _u16(maxp, 4)
        os2 = self.tables.get("OS/2", b"")
        self.cap_height = _i16(os2, 88) if len(os2) >= 90 and _u16(os2, 0) >= 2 else int(self.ascent * 0.7)
        post = self.tables.get("post", b"")
        self.italic_angle = struct.unpack_from(">i", post, 4)[0] / 65536 if len(post) >= 8 else 0.0
        self.cmap = self._cmap()

    def _cmap(self) -> Dict[int, int]:
        t = self.tables["cmap"]
        for i in range(_u16(t, 2)):
            pid, eid, off = _u16(t, 4 + 8 * i), _u16(t, 6 + 8 * i), _u32(t, 8 + 8 * i)
            if (pid, eid) == (3, 1) and _u16(t, off) == 4:
                break
        else:
            raise ValueError("no (3,1) format 4 cmap")
        segs = _u16(t, off + 6) // 2
        ends = struct.unpack_from(">%dH" % segs, t, off + 14)
        starts = struct.unpack_from(">%dH" % segs, t, off + 16 + 2 * segs)
        deltas = struct.unpack_from(">%dh" % segs, t, off + 16 + 4 * segs)
        ro = off + 16 + 6 * segs
        offsets = struct.unpack_from(">%dH" % segs, t, ro)
        out: Dict[int, int] = {}
        for k in range(segs):
            for c in range(starts[k], ends[k] + 1):
                if c == 0xFFFF:
                    continue
                if offsets[k] == 0:
                    g = (c + deltas[k]) & 0xFFFF
                else:
                    p = ro + 2 * k + offsets[k] + 2 * (c - starts[k])
                    g = _u16(t, p)
                    g = (g + deltas[k]) & 0xFFFF if g else 0
                if g:
                    out[c] = g
        return out

    def has(self, ch: str) -> bool:
        return ord(ch) in self.cmap

    def advance(self, ch: str) -> int:
        """Advance width of ``ch`` in font units (0 when the font has no glyph for it)."""
        g = self.cmap.get(ord(ch))
        if g is None:
            return 0
        hmtx = self.tables["hmtx"]
        return _u16(hmtx, 4 * min(g, self.n_metrics - 1))

    # ---- subsetting -----------------------------------------------------------------------------------------
    def _loca(self) -> list:
        t, n = self.tables["loca"], self.n_glyphs + 1
        return list(struct.unpack_from(">%dI" % n, t)) if self.loca_long else [2 * v for v in struct.unpack_from(">%dH" % n, t)]

    def _glyph(self, loca: list, g: int) -> bytes:
        return self.tables["glyf"][loca[g]:loca[g + 1]]

    def _components(self, glyph: bytes) -> Iterable[int]:
        if len(glyph) < 10 or _i16(glyph, 0) >= 0:
            return
        o = 10
        while True:
            flags, gid = _u16(glyph, o), _u16(glyph, o + 2)
            yield gid
            o += 4 + (4 if flags & 0x1 else 2) + (2 if flags & 0x8 else 4 if flags & 0x40 else 8 if flags & 0x80 else 0)
            if not flags & 0x20:
                return

    def subset(self, chars: Iterable[str]) -> bytes:
        loca = self._loca()
        keep: Set[int] = {0}
        todo = [self.cmap[ord(c)] for c in set(chars) if ord(c) in self.cmap]
        while todo:
            g = todo.pop()
            if g in keep or g >= self.n_glyphs:
                continue
            keep.add(g)
            todo.extend(self._components(self._glyph(loca, g)))
        glyf, offsets = bytearray(), []
        for g in range(self.n_glyphs):
            offsets.append(len(glyf))
            if g in keep:
                glyf += self._glyph(loca, g)
                glyf += b"\0" * (-len(glyf) % 4)
        offsets.append(len(glyf))
        head = bytearray(self.tables["head"])
        struct.pack_into(">i", head, 8, 0)           # checkSumAdjustment, set below
        struct.pack_into(">h", head, 50, 1)          # long loca
        tables = {k: bytes(v) for k, v in self.tables.items() if k in KEEP}
        tables.update({"head": bytes(head), "glyf": bytes(glyf), "loca": struct.pack(">%dI" % len(offsets), *offsets)})
        tags = sorted(tables)
        out, off = bytearray(struct.pack(">IHHHH", 0x00010000, len(tags), *self._search(len(tags)))), 12 + 16 * len(tags)
        body = bytearray()
        for tag in tags:
            data = tables[tag]
            out += tag.encode("latin-1") + struct.pack(">III", _checksum(data), off + len(body), len(data))
            body += data + b"\0" * (-len(data) % 4)
        font = bytearray(out + body)
        adj = (0xB1B0AFBA - _checksum(bytes(font))) & 0xFFFFFFFF
        head_off = next(_u32(font, 12 + 16 * i + 8) for i, t in enumerate(tags) if t == "head")
        struct.pack_into(">I", font, head_off + 8, adj)
        return bytes(font)

    @staticmethod
    def _search(n: int):
        pow2 = 1 << (n.bit_length() - 1)
        return pow2 * 16, n.bit_length() - 1, n * 16 - pow2 * 16
