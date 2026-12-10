"""Phase 17 PDF engine (D-367): wrapping, escapes, the TrueType subsetter, tables across pages, figures, determinism."""
import re

from ai_core.reports import pdf, report_doc, tokens
from ai_core.reports.ttf import TTF


def doc(**kw):
    return pdf.Doc("t", "2026-12-04T10:00:00.000000Z", header_left="h", header_right="r", footer_left="f", **kw)


def test_wrap_splits_a_token_wider_than_the_column_and_keeps_spacing():
    d = doc()
    lines = d.wrap("text", 9.5, "a" * 200, 100)
    assert len(lines) > 1 and "".join(lines) == "a" * 200 and all(d.width("text", 9.5, x) <= 100 for x in lines)
    assert d.wrap("text", 9.5, "ls  -la\n\nx", 300) == ["ls  -la", "", "x"]


def test_unprintable_text_becomes_a_visible_escape_never_markup_or_a_drop():
    d = doc()
    assert d.clean("text", "\x1b[0m") == "\\x1b[0m"
    assert d.clean("text", "a" + chr(0x202E) + "b") == "a\\u202eb" and d.clean("text", "x\U0001f600y") == "x\\U0001f600y"
    assert d.clean("display", chr(0xE9)) == "\\u00e9"                       # Salt Black Combat has no accents
    d.para("<img src=file:///etc/passwd> (paren) back\\slash", "LAB")       # text is never interpreted
    out = pdf.extract_text(d.render())
    assert "<img src=file:///etc/passwd> (paren) back\\slash [LAB]" in out


def test_the_subset_keeps_glyph_ids_and_empties_the_rest():
    f = TTF((tokens.FONT_DIR / "SourceSerif4-Regular.ttf").read_bytes())
    sub = TTF(f.subset("Hello " + chr(0xE9)))                                    # e-acute is a composite glyph
    assert len(sub.data) < len(f.data) / 8
    for ch in "Hello " + chr(0xE9):
        assert sub.cmap[ord(ch)] == f.cmap[ord(ch)] and sub.advance(ch) == f.advance(ch)
    loca = sub._loca()
    assert loca[f.cmap[ord("H")] + 1] > loca[f.cmap[ord("H")]]             # kept
    assert loca[f.cmap[ord("Z")] + 1] == loca[f.cmap[ord("Z")]]            # emptied
    assert f.advance("0") == f.advance("1") == f.advance("8")             # Source Serif 4's default figures are tabular


def test_a_long_table_repeats_its_header_on_every_page_and_keeps_rows_whole():
    d = doc()
    d.new_page()
    d.table("Many rows", ["#", "Command"], [(i, f"command number {i} " * 6) for i in range(1, 121)], [10, 90], ["r", "l"], "LAB")
    text = pdf.extract_text(d.render())
    pages = len(d.pages)
    assert pages > 2 and text.count("Table 1 (continued)") == pages - 2 and text.count("Command") >= pages - 1
    for i in (1, 60, 120):
        assert f"command number {i} command number {i} command number {i}" in " ".join(text.split())


def test_the_contents_page_numbers_follow_the_headings():
    d = doc()
    d.title_block("Title", "k", "s", [("a", "b")])
    d.contents_here()
    d.page_break()
    d.heading(1, "One")
    for _ in range(80):
        d.para("filler " * 40, "IMPL")
    d.heading(1, "Two")
    d.heading(2, "Two point one")
    out = d.render()
    assert [(n, t) for _, n, t, _ in d.toc] == [("1", "One"), ("2", "Two"), ("2.1", "Two point one")]
    assert d.toc[0][3] == 2 and d.toc[1][3] == len(d.pages) == d.toc[2][3]
    assert b"/Count %d" % len(d.pages) in out


def test_output_is_deterministic_and_carries_no_clock():
    def build():
        d = doc()
        d.heading(1, "A")
        d.para("same text", "IMPL")
        return d.render()
    assert build() == build()
    assert b"/CreationDate (D:20261204100000Z)" in build()


def test_the_pdf_structure_is_valid_xref_and_page_tree():
    out = doc().render()
    m = re.search(rb"startxref\n(\d+)\n%%EOF\n$", out)
    assert out.startswith(b"%PDF-1.7") and m and out[int(m.group(1)):].startswith(b"xref")
    entries = re.findall(rb"(\d{10}) 00000 n ", out)
    for num, off in enumerate(entries, start=1):
        assert out[int(off):].startswith(b"%d 0 obj" % num)


def test_figure_painters_survive_edge_cases():
    d = doc()
    d.new_page()
    d.figure("flat zero rewards", 140, report_doc.reward_painter([(1, 0.0)]), "LAB")
    d.figure("negative only", 140, report_doc.reward_painter([(1, -1.5), (2, -0.25)]), "LAB")
    d.figure("many bars", 140, report_doc.reward_painter([(i, (-1) ** i * i / 7) for i in range(1, 60)]), "LAB")
    sess = {"started_at": "2026-12-01T10:00:00.000000Z", "ended_at": "2026-12-01T10:00:30.000000Z", "last_activity_at": None}
    base = {"session": sess, "decisions": [], "deception": {"items": []}, "containment": None}
    d.figure("empty timeline", 138, report_doc.timeline_painter(base, 1), "LAB")
    rec = {"created_at": "2026-12-01T10:00:25.000000Z"}
    full = dict(base, decisions=[{"decided_at": "2026-12-01T10:00:05.000000Z", "result_status": "applied"},
                                 {"decided_at": "garbage", "result_status": None}],
                deception={"items": [{"type": "profile_applied", "at": "2026-12-01T10:00:06.000000Z", "profile": "PROFILE_D",
                                      "details": {"previous_profile": "PROFILE_A"}}]}, containment=rec)
    d.figure("full timeline", 138, report_doc.timeline_painter(full, 1), "LAB")
    assert report_doc.timeline_painter(dict(base, session=dict(sess, ended_at=sess["started_at"])), 1) is None
    assert pdf.extract_text(d.render())


def test_a_short_table_stays_on_one_page_and_a_long_one_may_split():
    d = doc()
    d.new_page()
    for _ in range(9):
        d.para("filler " * 60, "IMPL")
    d.table("Short", ["#", "x"], [(i, "row") for i in range(10)], [10, 90], tag="LAB")
    short_page = [i for i, ops in enumerate(d.pages) if any("Table 1." in o or "(Table 1" in o for o in ops)]
    assert len(short_page) == 1
    text = pdf.extract_text(d.render())
    assert "Table 1 (continued)" not in text


def test_a_note_is_never_split_across_two_pages():
    """Found in the first live report (OT-29): one line of a note stood at the foot of a page, the rest on the next."""
    straddled = 0
    for fillers in range(0, 45):
        d = doc()
        d.new_page()
        for _ in range(fillers):
            d.para("filler " * 9, "IMPL")
        d.note("alpha " * 60 + "OMEGA")
        pages = [i for i, ops in enumerate(d.pages) if any("Tj" in o and ("Note." in o or "OMEGA" in o) for o in ops)]
        straddled += len(d.pages) > 1
        assert len(set(pages)) == 1, (fillers, pages)
    assert straddled                                                            # the loop did cross a page boundary


def test_headings_with_nothing_after_them_move_to_the_next_page_with_their_block():
    d = doc()
    d.new_page()
    for _ in range(11):
        d.para("filler " * 60, "IMPL")
    d.heading(1, "Lonely major")
    d.heading(2, "Lonely minor")
    d.table("Table that fits only on the next page", ["#", "x"], [(i, "row " * 8) for i in range(14)], [10, 90], tag="LAB")
    pages = {t: p for _, _, t, p in d.toc}
    assert pages["Lonely major"] == pages["Lonely minor"]
    text_by_page = [" ".join(" ".join(o for o in ops if "Tj" in o).split()) for ops in d.pages]
    last_with_table = max(i for i, t in enumerate(text_by_page) if "Table 1." in t) + 1
    assert pages["Lonely minor"] == last_with_table                              # the headings sit on the table's page
    out = d.render()
    assert pdf.extract_text(out).count("Lonely major") == 1 and pdf.extract_text(out).count("Lonely minor") == 1
