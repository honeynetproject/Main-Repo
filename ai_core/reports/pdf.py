"""A minimal, deterministic PDF writer (standard library; D-180): Helvetica text pages, no external fonts.

Only printable ASCII is written (anything else becomes '?'); long lines are wrapped. The output has a correct
cross-reference table and no timestamps, so the same lines always give the same bytes.
"""
from __future__ import annotations

from typing import Iterable, List

PAGE_W, PAGE_H, MARGIN, FONT_SIZE, LEADING, WRAP = 595, 842, 50, 9, 12, 100


def _clean(text: str) -> str:
    return "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in str(text))


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(lines: Iterable[str]) -> List[str]:
    out = []
    for line in lines:
        line = _clean(line)
        while len(line) > WRAP:
            out.append(line[:WRAP])
            line = "    " + line[WRAP:]
        out.append(line)
    return out


def render(lines: Iterable[str], title: str = "CDP report") -> bytes:
    wrapped = _wrap(lines)
    per_page = (PAGE_H - 2 * MARGIN) // LEADING
    pages = [wrapped[i:i + per_page] for i in range(0, max(1, len(wrapped)), per_page)] or [[]]
    objs: List[bytes] = []
    n_pages = len(pages)
    # object numbers: 1 catalog, 2 pages, 3 font, then (page, content) pairs, then info
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n_pages))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    for i, page in enumerate(pages):
        content_lines = [f"BT /F1 {FONT_SIZE} Tf {LEADING} TL {MARGIN} {PAGE_H - MARGIN} Td"]
        for line in page:
            content_lines.append(f"({_escape(line)}) Tj T*")
        content_lines.append("ET")
        stream = "\n".join(content_lines).encode("ascii")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] /Resources << /Font << /F1 3 0 R"
                    f" >> >> /Contents {5 + 2 * i} 0 R >>".encode())
        objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    objs.append(f"<< /Title ({_escape(_clean(title))}) /Producer (cdp-report-pdf-v1) >>".encode())
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for num, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{num} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Info {len(objs)} 0 R >>\nstartxref\n{xref}\n%%EOF\n").encode()
    return bytes(out)


def extract_text(pdf: bytes) -> str:
    """The text shown by ``render`` (tests and the consistency check), in page order."""
    out, i = [], 0
    data = pdf.decode("latin-1")
    while True:
        j = data.find("(", i)
        if j < 0:
            break
        k, buf = j + 1, []
        while k < len(data):
            c = data[k]
            if c == "\\" and k + 1 < len(data):
                buf.append(data[k + 1]); k += 2; continue
            if c == ")":
                break
            buf.append(c); k += 1
        if data[k + 1:k + 4] == " Tj":
            out.append("".join(buf))
        i = k + 1
    return "\n".join(out)
