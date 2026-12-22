"""Phase 17: report lifecycle, R-09 ordering, content integrity, labels, privacy, STIX policy, PDF checks, API (D-365..D-368).

Everything runs on synthetic data: the Phase 16 seed (a platform database and a Safety Guard store) with the contained
sessions closed, and small worlds built from explicit events. No Phase 10 data is read.
"""
import hashlib
import json
import re
import shutil
import sqlite3
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from ai_core.persistence import db as DB
from ai_core.persistence import connect, init_schema
from ai_core.detection import engine as detection
from ai_core.reports import pdf, report_doc, service as svc_mod, stix, tokens
from ai_core.reports.service import GRACE_S, MAX_ATTEMPTS, MAX_WAIT_S, report_id_for, redact_command
from tests.phase17_helpers import H, at, copy_world, make_event, mini_world, pending, seed_world, service

ROOT = Path(__file__).resolve().parents[2]
TS = re.compile(r"\d{4}-\d{2}-\d{2}[T\s]+\d{2}:\d{2}:\d{2}(?:\.\d+)?Z")
NUM = re.compile(r"(?<![0-9A-Za-z_])\d+(?:\.\d+)?(?![0-9A-Za-z_])")
HEX = re.compile(r"\b[0-9a-f]{12,}\b")


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    return seed_world(tmp_path_factory.mktemp("world"))


@pytest.fixture
def world(base, tmp_path):
    conn, lookup = copy_world(base, tmp_path / "w")
    yield conn, lookup, tmp_path / "w" / "reports"
    conn.close()


FURNITURE = re.compile(r"Autonomous Cyber Deception Platform Session \S+|cdp-report-v\d generated \S+ Page \d+ of \d+")


def text_of(report_dir, sid):
    """The report's text with the running header and footer removed, so a sentence that crosses a page reads whole."""
    flat = " ".join(pdf.extract_text((report_dir / f"{report_id_for(sid)}.pdf").read_bytes()).split())
    return " ".join(FURNITURE.sub(" ", flat).split())


def row(conn, sid):
    r = conn.execute("SELECT * FROM reports WHERE session_id=?", (sid,)).fetchone()
    return None if r is None else dict(r)


# ---- lifecycle and R-09 ----------------------------------------------------------------------------------------------

def test_a_report_waits_for_the_grace_period_then_becomes_ready(world):
    conn, lookup, rd = world
    t = [at(GRACE_S - 10)]
    s = service(conn, rd, lookup, now=lambda: t[0])
    assert s.generate(H.A) is None
    r = row(conn, H.A)
    assert (r["status"], r["pdf_path"], r["stix_path"], r["content_sha256"]) == ("pending", "", "", "")
    assert not list(rd.glob("*"))
    t[0] = at(GRACE_S + 5)
    assert s.generate(H.A)["session_id"] == H.A
    r = row(conn, H.A)
    assert (r["status"], r["error"], r["generated_at"]) == ("ready", None, at(GRACE_S + 5))
    assert hashlib.sha256((rd / r["pdf_path"]).read_bytes()).hexdigest() == r["pdf_sha256"]
    assert hashlib.sha256((rd / r["stix_path"]).read_bytes()).hexdigest() == r["stix_sha256"]


def test_a_pending_guard_holds_the_report_until_the_cap_and_then_marks_it_not_final(world):
    conn, _, rd = world
    t = [at(GRACE_S + 5)]
    s = service(conn, rd, lambda sid: pending(), now=lambda: t[0])
    for later in (GRACE_S + 5, MAX_WAIT_S - 1):
        t[0] = at(later)
        assert s.generate(H.A) is None and row(conn, H.A)["status"] == "pending"
    t[0] = at(MAX_WAIT_S + 1)
    assert s.generate(H.A) is not None
    text = text_of(rd, H.A)
    assert "NOT FINAL at generation: block pending, disconnect pending" in text and "Block status pending" in text
    bundle = json.loads((rd / f"{report_id_for(H.A)}.stix.json").read_text())
    note = next(o for o in bundle["objects"] if o["type"] == "note")
    assert note["x_cdp_containment_state"] == "pending" and note["x_cdp_containment"]["block_status"] == "pending"


def test_a_guard_that_finishes_releases_the_report_with_both_final_statuses_separately(world):
    conn, _, rd = world
    state = {"rec": pending()}
    t = [at(GRACE_S + 5)]
    s = service(conn, rd, lambda sid: state["rec"], now=lambda: t[0])
    assert s.generate(H.A) is None
    state["rec"] = pending(block_status="failed", disconnect_status="verified", verified=0, completed_at=at(8))
    t[0] = at(GRACE_S + 20)
    assert s.generate(H.A) is not None
    text = text_of(rd, H.A)
    assert "Final: block failed, disconnect verified, verified no." in text
    assert "Block status failed" in text and "Disconnect status verified" in text      # a failed block is not hidden by the disconnect


def test_an_unreadable_guard_record_waits_for_the_cap(world):
    conn, _, rd = world
    def broken(sid):
        raise sqlite3.OperationalError("locked")
    t = [at(GRACE_S + 60)]
    s = service(conn, rd, broken, now=lambda: t[0])
    assert s.generate(H.A) is None and row(conn, H.A)["status"] == "pending"
    t[0] = at(MAX_WAIT_S + 1)
    assert s.generate(H.A) is not None and row(conn, H.A)["status"] == "ready"


def test_accepted_is_never_shown_as_applied(world):
    conn, lookup, rd = world
    service(conn, rd, lookup).generate(H.A)
    text = text_of(rd, H.A)
    assert "accepted, no final result" in text and "failed (switch_limit)" in text
    c = service(conn, rd, lookup).content(H.A, at(1))
    assert [d["result_status"] for d in c["decisions"]] == ["applied", "failed", "applied", None]


def test_a_failure_is_recorded_and_the_retry_is_idempotent(world, monkeypatch):
    conn, lookup, rd = world
    s = service(conn, rd, lookup)
    real = report_doc.render
    monkeypatch.setattr(report_doc, "render", lambda c: (_ for _ in ()).throw(RuntimeError("boom with command text rm -rf")))
    assert s.generate(H.A) is None
    r = row(conn, H.A)
    assert (r["status"], r["error"], r["attempts"], r["pdf_path"]) == ("failed", "RuntimeError", 1, "")
    assert "rm -rf" not in json.dumps(r) and not list(rd.glob("*.pdf"))                 # the category only, never content
    monkeypatch.setattr(report_doc, "render", real)
    assert s.generate(H.A) is not None
    r = row(conn, H.A)
    assert (r["status"], r["error"], r["attempts"]) == ("ready", None, 2)
    blob = (rd / r["pdf_path"]).read_bytes()
    assert s.generate(H.A) is None and s.sweep() >= 0
    assert (rd / r["pdf_path"]).read_bytes() == blob and row(conn, H.A)["attempts"] == 2     # a ready report is never rewritten


def test_failed_reports_stop_being_retried_after_the_maximum_attempts(world, monkeypatch):
    conn, lookup, rd = world
    s = service(conn, rd, lookup)
    monkeypatch.setattr(report_doc, "render", lambda c: (_ for _ in ()).throw(ValueError("x")))
    for _ in range(MAX_ATTEMPTS + 2):
        s.sweep(limit=1000)
    assert row(conn, H.A)["status"] == "failed" and row(conn, H.A)["attempts"] == MAX_ATTEMPTS


def test_the_guard_constants_equal_the_live_pipeline_rule():
    from ai_core.orchestrator import pipeline
    assert (GRACE_S, MAX_WAIT_S) == (pipeline.FINALIZE_GRACE_S, pipeline.FINALIZE_MAX_WAIT_S)


def test_the_action_catalogue_version_is_the_registry_version():
    from ai_core.adaptive.actions import REGISTRY_VERSION
    assert svc_mod.ACTION_CATALOGUE == REGISTRY_VERSION


# ---- determinism -------------------------------------------------------------------------------------------------------

def test_the_same_data_gives_identical_bytes(base, tmp_path):
    out = []
    for n in (1, 2):
        conn, lookup = copy_world(base, tmp_path / f"w{n}")
        s = service(conn, tmp_path / f"w{n}" / "reports", lookup)
        for sid in (H.A, H.C):
            s.generate(sid)
        out.append([(tmp_path / f"w{n}" / "reports" / f"{report_id_for(sid)}.{ext}").read_bytes()
                    for sid in (H.A, H.C) for ext in ("pdf", "stix.json")])
    assert out[0] == out[1] and all(out[0])


# ---- content integrity and labels --------------------------------------------------------------------------------------

def db_dump(*paths) -> str:
    chunks = []
    for p in paths:
        c = sqlite3.connect(p)
        for (name,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for r in c.execute(f"SELECT * FROM {name}"):
                chunks.append(" ".join(str(x) for x in r if x is not None))
        c.close()
    return "\n".join(chunks)


def numbers_in(text):
    out = set(NUM.findall(text))
    out |= {f"{float(n):.4f}" for n in out if "." in n}          # stored floats are shown to four decimals
    return out


@pytest.mark.parametrize("sid", [H.A, H.C, H.E])
def test_every_number_and_timestamp_in_the_pdf_is_traceable_to_the_database(world, sid):
    conn, lookup, rd = world
    s = service(conn, rd, lookup)
    assert s.generate(sid) is not None
    c = s.content(sid, at(3600), lookup(sid))
    doc = report_doc.build(c)
    text = pdf.extract_text((rd / f"{report_id_for(sid)}.pdf").read_bytes())
    dump = db_dump(conn.execute("PRAGMA database_list").fetchone()[2], rd.parent / "guard.sqlite3")
    static = (json.dumps(report_doc.TEXT) + " cdp-report-v4 cdp-actions-v2 SHA-256 "     # D-427: the technique catalogue
              + detection.default().version + " " + detection.CATALOGUE_PATH.read_text())
    flat = " ".join(text.split())
    stamps = {t.replace(" ", "T") for t in TS.findall(flat)}
    known = set(TS.findall(dump))
    assert stamps and stamps <= known, sorted(stamps - known)
    rest = TS.sub(" ", flat)
    hexes = set(HEX.findall(rest))
    assert all(h in dump or h in static for h in hexes), sorted(h for h in hexes if h not in dump)
    rest = HEX.sub(" ", rest)
    for _, num, title, _ in doc.toc:                                   # automatic furniture: section, table, figure and page numbers
        rest = rest.replace(f"{num} {title}", " ")
    rest = re.sub(r"Table \d+(?: \(continued\))?|Figure \d+|Page \d+ of \d+|decisions \d+ to \d+|#\d+", " ", rest)
    allowed = numbers_in(dump) | numbers_in(static)
    unexplained = {n for n in NUM.findall(rest) if n not in allowed and ("." in n or len(n) >= 3)}
    assert not unexplained, sorted(unexplained)
    # counts are aggregates of rows: they must equal an independent query
    n_cmd = conn.execute("SELECT COUNT(*) FROM commands WHERE session_id=?", (sid,)).fetchone()[0]
    n_dec = conn.execute("SELECT COUNT(*) FROM adaptive_decisions WHERE session_id=?", (sid,)).fetchone()[0]
    assert c["session"]["command_count"] == n_cmd == c["commands_total"] and len(c["decisions"]) == n_dec


def test_a_missing_detail_value_prints_not_recorded_never_a_python_literal(world):
    """Found in the first live report (OT-29): a net_blocked event with no decision id printed 'decision_id=None'."""
    conn, lookup, rd = world
    assert report_doc.pairs({"decision_id": None, "ok": True, "off": False, "host": "h"}, "; ") == (
        "decision_id=not recorded; ok=true; off=false; host=h")
    c = service(conn, rd, lookup).content(H.A, at(3600), lookup(H.A))
    c["deception"]["items"][0]["details"].update(decision_id=None, simulated=True)
    c["decisions"][0]["features"]["last_reaction"] = None
    text = " ".join(pdf.extract_text(report_doc.render(c)).split())
    assert "decision_id=not recorded" in text and "simulated=true" in text and "last_reaction=not recorded" in text
    assert not re.search(r"\b(None|True|False)\b", text.replace("None recorded:", ""))   # that phrase is fixed prose (Table 3)


def test_nothing_is_invented_for_a_session_without_data(tmp_path):
    ev = [make_event("e0", "cowrie.session.connect", "2026-12-02T09:00:00.000000Z"),
          make_event("e0", "cowrie.session.closed", "2026-12-02T09:00:05.000000Z", duration=5)]
    conn = mini_world(tmp_path, ev)
    s = service(conn, tmp_path / "r", now=lambda: "2026-12-03T00:00:00.000000Z")
    assert s.generate("e0") is not None
    text = text_of(tmp_path / "r", "e0")
    assert "No command was typed" in text and "No classification is recorded" in text
    assert "No agent decision is recorded" in text and "Agent decisions (agent decision)" not in text   # data-driven parts
    assert "Reward and learning update" not in text and "Every agent decision" not in text
    assert "No containment record exists" in text and "Image digests not recorded" in text
    assert "Destination port not recorded" in text


@pytest.mark.parametrize("sid", [H.A, H.C, H.E])
def test_the_timeline_figure_has_named_lanes_a_round_time_axis_and_a_legend(world, sid):
    """2026-12-11: the owner found the old figure unreadable (no lane names, numbered dots, no time scale)."""
    conn, lookup, rd = world
    s = service(conn, rd, lookup)
    assert s.generate(sid) is not None
    text = text_of(rd, sid)
    c = s.content(sid, at(3600), lookup(sid))
    if not c["decisions"]:
        assert "The session over time" not in text
        return
    assert "Figure" in text and "The session over time: honeypot profile, attacker commands and agent decisions" in text
    for words in ("Honeypot", "Attacker commands", "Agent decisions", "Time since start", "Changed the honeypot",
                  "Chose no change", "Command"):
        assert words in text, words
    profile_events = [e for e in c["deception"]["items"] if e["type"] == "profile_applied"]
    assert ("Default Cowrie the whole time" in text) == (not profile_events)
    assert "number = decision number" not in text and "time axis proportional" not in text      # the old figure's furniture


def test_pdf_axis_labels_use_the_dashboard_rule():
    from dashboard import charts
    for span in (7, 59, 61, 173, 559, 3599, 7300, 90000):
        assert report_doc.time_ticks(span) == charts.time_ticks(span)
        assert [report_doc.elapsed_text(t) for t in report_doc.time_ticks(span)] == [charts.elapsed_text(t) for t in charts.time_ticks(span)]


@pytest.mark.parametrize("sid", [H.A, H.C])
def test_every_datum_carries_one_label_and_simulator_text_carries_sim(world, sid):
    conn, lookup, _ = world
    c = service(conn, Path("unused"), lookup).content(sid, at(3600), lookup(sid))
    doc = report_doc.build(c)
    labelled = re.compile(r"\[(LAB|SIM|IMPL)\]")
    assert doc.blocks
    for b in doc.blocks:
        if b["kind"] == "table" and b["headers"][-1] == "Basis":
            assert all(len(labelled.findall(r[-1])) == 1 for r in b["rows"]), b["text"]
        else:
            assert b["tag"] in ("LAB", "SIM", "IMPL"), b
        words = b["text"] + " " + b.get("note", "") + " ".join(str(x) for r in b.get("rows", []) for x in r)
        if "imulator" in words:
            assert "[SIM]" in words, words
    assert any(b["tag"] == "LAB" for b in doc.blocks) and any(b["tag"] == "IMPL" for b in doc.blocks)
    assert all("benign" not in b["text"] or "not mean benign" in b["text"] for b in doc.blocks)


def test_the_report_has_a_limitations_section_with_every_limit(world):
    conn, lookup, rd = world
    service(conn, rd, lookup).generate(H.A)
    text = text_of(rd, H.A)
    assert re.search(r"\d Limitations", text)
    for limit, _ in report_doc.TEXT["limits"]:
        assert " ".join(limit.split()) in text
    for needle in ("no statement about real-world attackers", "does not assess whether the agent learned",
                   "Simulated downloads fetch nothing (D-218)", "no ATT&CK technique"):
        assert needle in text


def test_no_learning_claim_and_no_decoy_content_as_an_indicator(world):
    conn, lookup, rd = world
    service(conn, rd, lookup).generate(H.A)
    text = text_of(rd, H.A)
    assert not re.search(r"\b(learned successfully|improved|learning success|proved)\b", text)
    bundle = (rd / f"{report_id_for(H.A)}.stix.json").read_text()
    for decoy in ("d-aws-creds", "/root/.aws/credentials", "198.51.100.7"):        # a decoy id, a decoy path, a typed URL host
        assert decoy not in bundle
    assert "decoy_access" in text and "d-aws-creds" in text                          # shown as a deception artefact in the PDF only


# ---- privacy -----------------------------------------------------------------------------------------------------------

SECRETS = ["S3cr3tPW", "TopSecret123", "AdminPass9", "WgetPass7", "ChPass99x", "FtpPass42", "RedisPw88", "hunter2login"]


def test_attacker_typed_passwords_never_reach_the_report(tmp_path):
    cmds = ["sshpass -p S3cr3tPW ssh root@10.0.0.9", "mysql -u root -pTopSecret123 -e 'show databases'",
            "curl -u admin:AdminPass9 http://10.0.0.8/x", "wget --password=WgetPass7 http://10.0.0.8/y",
            "echo 'root:ChPass99x' | chpasswd", "git clone ftp://bob:FtpPass42@10.0.0.7/r", "redis-cli -h 10.0.0.6 -a RedisPw88 ping",
            "mkdir -p /tmp/x && ssh -p 2222 host && ps -p 1"]
    ev = [make_event("p0", "cowrie.session.connect", "2026-12-02T09:00:00.000000Z", dst_port=2222, protocol="ssh"),
          make_event("p0", "cowrie.login.success", "2026-12-02T09:00:01.000000Z", username="root", password="hunter2login")]
    ev += [make_event("p0", "cowrie.command.input", f"2026-12-02T09:00:{2 + i:02d}.000000Z", input=c) for i, c in enumerate(cmds)]
    ev.append(make_event("p0", "cowrie.session.closed", "2026-12-02T09:01:00.000000Z", duration=60))
    conn = mini_world(tmp_path, ev)
    s = service(conn, tmp_path / "r", now=lambda: "2026-12-03T00:00:00.000000Z")
    s.generate("p0")
    blobs = [text_of(tmp_path / "r", "p0"), (tmp_path / "r" / f"{report_id_for('p0')}.stix.json").read_text(),
             json.dumps(s.content("p0", "x"))]
    for secret in SECRETS:
        assert all(secret not in b for b in blobs), secret
    assert "[redacted]" in blobs[0] and "mkdir -p /tmp/x && ssh -p 2222 host && ps -p 1" in blobs[0]
    assert "Login attempts succeeded 1" in blobs[0]                                  # counted, never shown


def test_redaction_keeps_ordinary_commands():
    for cmd in ("mkdir -p /tmp/a", "ssh -p 22 host", "ps -p 1", "nc -p 4444 -l", "curl http://x/a?user=a", "echo a:b | cat"):
        assert redact_command(cmd) == cmd


# ---- STIX policy and validation ----------------------------------------------------------------------------------------

def bundle_of(conn, sid, lookup=lambda s: None):
    return stix.build_bundle(service(conn, Path("unused"), lookup).content(sid, at(3600), lookup(sid)))


def test_the_bundle_has_observed_data_only_and_no_indicator(world):
    conn, lookup, _ = world
    b = bundle_of(conn, H.A)
    kinds = sorted(o["type"] for o in b["objects"])
    assert kinds == ["identity", "ipv4-addr", "network-traffic", "note", "observed-data"]
    dumped = json.dumps(b)
    assert "indicator" not in dumped and '"pattern"' not in dumped and "attack-pattern" not in dumped
    assert stix.validate_bundle(b) == []
    addr = next(o for o in b["objects"] if o["type"] == "ipv4-addr")
    assert addr["value"] == "10.77.10.20" and addr["id"] == stix.sco_id("ipv4-addr", addr)


def test_the_destination_port_and_protocol_come_from_the_connect_event_or_are_omitted(tmp_path, world):
    conn, lookup, _ = world
    traffic = next(o for o in bundle_of(conn, H.A)["objects"] if o["type"] == "network-traffic")
    assert "dst_port" not in traffic and traffic["protocols"] == ["ipv4", "tcp"]       # the seed has no connect port: never guessed
    ev = [make_event("q0", "cowrie.session.connect", "2026-12-02T09:00:00.000000Z", dst_port=2222, protocol="ssh"),
          make_event("q0", "cowrie.session.closed", "2026-12-02T09:00:05.000000Z", duration=5)]
    c2 = mini_world(tmp_path, ev)
    traffic = next(o for o in bundle_of(c2, "q0")["objects"] if o["type"] == "network-traffic")
    assert traffic["dst_port"] == 2222 and traffic["protocols"] == ["ipv4", "tcp", "ssh"]


def test_the_project_check_rejects_broken_bundles(world):
    conn, lookup, _ = world
    good = bundle_of(conn, H.A)
    assert stix.validate_bundle(good) == []
    bad = json.loads(json.dumps(good))
    bad["objects"].append({"type": "indicator", "spec_version": "2.1", "id": "indicator--" + good["id"].split("--")[1],
                           "created": "2026-12-01T00:00:00.000Z", "modified": "2026-12-01T00:00:00.000Z"})
    assert any("unexpected type indicator" in p for p in stix.validate_bundle(bad))
    bad = json.loads(json.dumps(good))
    next(o for o in bad["objects"] if o["type"] == "note")["object_refs"].append("ipv4-addr--" + good["id"].split("--")[1])
    assert any("dangling object_ref" in p for p in stix.validate_bundle(bad))
    bad = json.loads(json.dumps(good))
    next(o for o in bad["objects"] if o["type"] == "ipv4-addr")["value"] = "10.0.0.1"
    assert any("SCO id" in p for p in stix.validate_bundle(bad))
    bad = json.loads(json.dumps(good))
    del next(o for o in bad["objects"] if o["type"] == "note")["content"]
    assert any("missing content" in p for p in stix.validate_bundle(bad))


# ---- T14: the two files agree --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("sid", [H.A, H.C, H.E])
def test_stix_and_pdf_agree_on_session_times_and_containment(world, sid):
    conn, lookup, rd = world
    s = service(conn, rd, lookup)
    s.generate(sid)
    text = text_of(rd, sid)
    bundle = json.loads((rd / f"{report_id_for(sid)}.stix.json").read_text())
    obs = next(o for o in bundle["objects"] if o["type"] == "observed-data")
    note = next(o for o in bundle["objects"] if o["type"] == "note")
    sess = dict(conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone())
    assert obs["x_cdp_session_id"] == sid and sid in text
    assert obs["first_observed"] == stix._ts(sess["started_at_utc"]) and obs["last_observed"] == stix._ts(sess["closed_at_utc"])
    assert sess["started_at_utc"] in text and sess["closed_at_utc"] in text            # the PDF prints the stored times verbatim
    rec = lookup(sid)
    state = note["x_cdp_containment_state"]
    assert state == svc_mod.containment_state(rec)
    if rec:
        c = note["x_cdp_containment"]
        assert (c["block_status"], c["disconnect_status"]) == (rec["block_status"], rec["disconnect_status"])
        assert f"Block status {rec['block_status']}" in text and f"Disconnect status {rec['disconnect_status']}" in text
    else:
        assert "No containment record exists" in text and "x_cdp_containment" not in note


# ---- the PDF opens in a standard parser, fonts are embedded, contents match -----------------------------------------------

poppler = pytest.mark.skipif(not all(shutil.which(t) for t in ("pdfinfo", "pdffonts", "pdftotext")), reason="poppler tools absent")


def run(*args):
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout


@poppler
@pytest.mark.parametrize("sid", [H.A, H.C])
def test_the_pdf_opens_in_poppler_with_embedded_fonts_and_a_matching_contents_list(world, sid):
    conn, lookup, rd = world
    s = service(conn, rd, lookup)
    s.generate(sid)
    path = rd / f"{report_id_for(sid)}.pdf"
    info = run("pdfinfo", str(path))
    pages = int(re.search(r"Pages:\s+(\d+)", info).group(1))
    assert re.search(rf"Title:\s+CDP session incident report {sid}", info)
    fonts = [ln.split() for ln in run("pdffonts", str(path)).splitlines()[2:]]
    assert {f[0].split("+")[1] for f in fonts} == {"SaltBlackCombat", "SourceSerif4", "SourceSerif4-Italic", "SourceSerif4-SemiBold"}
    assert all(f[3:6] == ["yes", "yes", "no"] for f in fonts)                      # embedded, subset, no ToUnicode map (WinAnsi)
    doc = report_doc.build(s.content(sid, at(3600), lookup(sid)))
    last = run("pdftotext", "-f", str(pages), "-l", str(pages), str(path), "-")
    assert f"Page {pages} of {pages}" in last
    first = run("pdftotext", "-layout", "-f", "1", "-l", "1", str(path), "-")
    assert "Session Incident Report" in first and "Contents" in first
    for level, num, title, page in doc.toc:
        page_text = run("pdftotext", "-layout", "-f", str(page), "-l", str(page), str(path), "-")
        assert title in page_text, (num, title, page)                         # each contents entry is on its page
        assert re.search(rf"^\s*{re.escape(num)}\s+{re.escape(title)}\s+{page}\s*$", first, re.M), (num, title, page)
        if level == 1:
            assert re.search(rf"^\s*{re.escape(num)}\s+{re.escape(title)}\s*$", page_text, re.M), (num, title)   # a major section starts with its number
    assert pages == len(doc.pages)


@poppler
def test_pages_render_in_color_and_in_grayscale(world, tmp_path):
    conn, lookup, rd = world
    service(conn, rd, lookup).generate(H.A)
    path = rd / f"{report_id_for(H.A)}.pdf"
    if not shutil.which("pdftoppm"):
        pytest.skip("pdftoppm absent")
    for flag, name in (([], "c"), (["-gray"], "g")):
        run("pdftoppm", "-r", "40", "-png", *flag, "-f", "1", "-l", "3", str(path), str(tmp_path / name))
    assert len(list(tmp_path.glob("c-*.png"))) == 3 and len(list(tmp_path.glob("g-*.png"))) == 3


# ---- one place for colours, sizes and fonts -------------------------------------------------------------------------------

def test_the_colours_equal_the_dashboards_light_tokens_and_read_well():
    from dashboard.tokens import LIGHT, contrast
    for k in ("accent", "text", "chart_1", "chart_2", "chart_3"):
        assert tokens.COLOURS[k].lower() == LIGHT[k].lower(), k
    page = tokens.COLOURS["page"]
    assert contrast(tokens.COLOURS["text"], page) >= 7 and contrast(tokens.COLOURS["muted"], page) >= 4.5
    assert contrast(tokens.COLOURS["accent"], page) >= 4.5 and contrast(tokens.COLOURS["chart_3"], page) >= 3
    assert tokens.SIZES["body"] >= 10 and min(tokens.SIZES[k] for k in ("small", "furniture")) >= 9


def test_no_colour_or_font_literal_outside_the_token_block_and_no_emoji():
    emoji = lambda s: any(0x1F000 <= ord(c) <= 0x1FAFF or 0x2600 <= ord(c) <= 0x27BF or 0x2B00 <= ord(c) <= 0x2BFF or ord(c) == 0xFE0F for c in s)
    files = [p for p in (ROOT / "ai_core/reports").glob("*.py")] + [ROOT / "tests/unit/test_phase17_reports.py",
                                                                    ROOT / "tests/unit/test_phase17_pdf_engine.py"]
    for p in files:
        src = p.read_text()
        assert not emoji(src), p
        if p.name in ("tokens.py", "test_phase17_reports.py", "test_phase17_pdf_engine.py"):
            continue
        assert not re.search(r"#[0-9A-Fa-f]{6}\b|\brgb\(|Helvetica|\bTimes\b|Courier|SourceSerif|Saltblack|\.ttf['\"]", src), p


def test_the_fonts_allow_embedding_and_the_licence_facts_are_recorded():
    for _, (fname, _) in tokens.FONTS.items():
        data = (tokens.FONT_DIR / fname).read_bytes()
        n = int.from_bytes(data[4:6], "big")
        tabs = {data[12 + 16 * i:16 + 16 * i].decode(): int.from_bytes(data[20 + 16 * i:24 + 16 * i], "big") for i in range(n)}
        fs_type = int.from_bytes(data[tabs["OS/2"] + 8:tabs["OS/2"] + 10], "big")
        assert fs_type & 0x0002 == 0, fname                                    # restricted-licence embedding is not set
    lic = (tokens.FONT_DIR / "LICENSES.txt").read_text()
    assert "demo for personal use" in lic and "D-364" in lic and "SIL Open Font License" in lic


# ---- API -----------------------------------------------------------------------------------------------------------------

def get(url):
    try:
        with urllib.request.urlopen(url) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def test_the_api_lists_ready_reports_by_default_and_the_lifecycle_on_request(world):
    from ai_core.api.server import ApiContext
    conn, lookup, rd = world
    t = [at(GRACE_S - 5)]
    s = service(conn, rd, lookup, now=lambda: t[0])
    s.generate(H.A)                                            # pending: inside the grace period
    t[0] = at(3600)
    s.generate(H.B)                                            # ready
    ctx = ApiContext(rd.parent / "platform.sqlite3", report_dir=rd, guard_db_path=rd.parent / "guard.sqlite3")
    with H.serve(ctx) as url:
        _, body, _ = get(f"{url}/api/v1/reports")
        items = json.loads(body)["items"]
        assert [i["session_id"] for i in items] == [H.B]
        assert set(items[0]) == {"report_id", "session_id", "content_sha256", "stix_sha256", "pdf_sha256", "created_at"}   # the Phase 16 shape
        _, body, _ = get(f"{url}/api/v1/reports?status=pending")
        assert [(i["session_id"], i["status"], i["error"]) for i in json.loads(body)["items"]] == [(H.A, "pending", None)]
        _, body, _ = get(f"{url}/api/v1/reports?status=all")
        assert {i["status"] for i in json.loads(body)["items"]} == {"pending", "ready"}
        assert get(f"{url}/api/v1/reports?status=bogus")[0] == 400
        code, body, _ = get(f"{url}/api/v1/reports/{report_id_for(H.A)}/download?format=pdf")
        assert code == 404 and json.loads(body) == {"error": "report_not_ready", "status": "pending"}
        code, body, headers = get(f"{url}/api/v1/reports/{report_id_for(H.B)}/download?format=pdf")
        assert code == 200 and body.startswith(b"%PDF") and headers["Content-Type"] == "application/pdf"
        code, body, headers = get(f"{url}/api/v1/reports/{report_id_for(H.B)}/download?format=stix")
        assert code == 200 and json.loads(body)["type"] == "bundle"
        assert json.loads(get(f"{url}/api/v1/sessions/{H.A}")[1])["report"] is None      # a pending report is not a report yet
        assert json.loads(get(f"{url}/api/v1/sessions/{H.B}")[1])["report"]["report_id"] == report_id_for(H.B)


# ---- schema v4 -----------------------------------------------------------------------------------------------------------

def test_the_v4_migration_is_additive_backs_up_once_and_keeps_old_reports_ready(tmp_path):
    path = tmp_path / "platform.sqlite3"
    conn = connect(path)
    conn.executescript(DB.DDL)                                         # reports as version 3 wrote it: eight columns
    conn.execute("INSERT INTO meta(key, value) VALUES('schema_version', '3')")
    conn.execute("INSERT INTO reports VALUES('r1','s1','c','a.stix.json','a.pdf','x','y','2026-11-01T00:00:00.000000Z')")
    init_schema(conn)
    assert len(list(tmp_path.glob("platform.sqlite3.bak-schema3-*"))) == 1
    cols = {r[1] for r in conn.execute("PRAGMA table_info(reports)")}
    assert {"status", "error", "attempts", "generated_at"} <= cols
    assert tuple(conn.execute("SELECT status, error, attempts, generated_at, pdf_path FROM reports").fetchone()) == ("ready", None, 0, None, "a.pdf")
    assert conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(DB.SCHEMA_VERSION)
    init_schema(conn)
    assert len(list(tmp_path.glob("platform.sqlite3.bak-*"))) == 1


def test_synthetic_data_is_labelled_sim_on_every_datum_and_lab_data_never_is(base, tmp_path):
    conn, lookup = copy_world(base, tmp_path / "w")
    sim = service(conn, tmp_path / "w" / "sim", lookup, data_label="SIM")
    lab = service(conn, tmp_path / "w" / "lab", lookup)
    c_sim, c_lab = sim.content(H.A, at(3600), None), lab.content(H.A, at(3600), None)
    assert (c_sim["data_label"], c_lab["data_label"]) == ("SIM", "LAB")
    blocks = report_doc.build(c_sim).blocks
    assert {b["tag"] for b in blocks if b["tag"]} <= {"SIM", "IMPL"} and any(b["tag"] == "SIM" for b in blocks)
    sim_text = " ".join(f"{b['text']} {b.get('note', '')} {' '.join(str(x) for r in b.get('rows', []) for x in r)}" for b in blocks
                        if b["tag"] != "IMPL" and not (b["kind"] == "table" and b["headers"] == ["Label", "Meaning"]))
    assert "[LAB]" not in sim_text and "synthetic test data [SIM]" in sim_text
    lab_blocks = report_doc.build(c_lab).blocks
    assert "SIM" not in {b["tag"] for b in lab_blocks}
    assert next(o for o in stix.build_bundle(c_sim)["objects"] if o["type"] == "note")["x_cdp_data_label"] == "SIM"
    with pytest.raises(ValueError):
        service(conn, tmp_path / "x", data_label="REAL")


# ---- the idle tick releases held reports (a closed session must not wait for the next Cowrie event) -------------------------

def test_the_idle_tick_sweeps_held_sessions_without_a_new_event(tmp_path):
    from ai_core.service import make_tick
    ev = [make_event("t0", "cowrie.session.connect", "2026-12-02T09:00:00.000000Z"),
          make_event("t0", "cowrie.session.closed", "2026-12-02T09:00:05.000000Z", duration=5)]
    conn = mini_world(tmp_path, ev)
    clock, mono = ["2026-12-02T09:00:07.000000Z"], [100.0]
    s = service(conn, tmp_path / "r", now=lambda: clock[0])
    calls = []

    class Pipe:
        def tick(self): calls.append("tick")
        def sweep_closed(self): calls.append("sweep_closed")

    tick = make_tick(Pipe(), s, every_s=5.0, now=lambda: mono[0])
    tick()                                                       # 2 s after the close: held, the row is pending
    assert row(conn, "t0")["status"] == "pending" and calls == ["tick", "sweep_closed"]
    clock[0], mono[0] = "2026-12-02T09:00:30.000000Z", 102.0
    tick()                                                       # inside the throttle window: only the controller results
    assert row(conn, "t0")["status"] == "pending" and calls[-1] == "tick"
    mono[0] = 106.0
    tick()                                                       # past the grace period and the window: released
    assert row(conn, "t0")["status"] == "ready"
    n = len(calls)
    mono[0] = 120.0
    tick()                                                       # nothing unfinished: no sweep at all
    assert calls[n:] == ["tick"] and not s.has_unfinished()
    assert make_tick(None, None)() is None                       # reports disabled, pipeline off: a no-op


def test_the_bundle_has_no_null_or_empty_value_and_the_project_check_flags_one(world):
    """The official validator rejected 'x_cdp_containment: null' (OT-27): a value that was not recorded is omitted."""
    conn, lookup, _ = world
    for sid in (H.A, H.C):
        b = bundle_of(conn, sid, lookup)
        assert stix._blank_paths(b) == [] and stix.validate_bundle(b) == []
    note = next(o for o in bundle_of(conn, H.A)["objects"] if o["type"] == "note")
    assert "x_cdp_containment" not in note and "result_status" not in json.dumps(note["x_cdp_decisions"][-1])    # accepted, no final status: absent, not null
    assert note["x_cdp_decisions"][0]["result_status"] == "applied"
    bad = json.loads(json.dumps(bundle_of(conn, H.A)))
    next(o for o in bad["objects"] if o["type"] == "note")["x_cdp_containment"] = None
    next(o for o in bad["objects"] if o["type"] == "note")["x_cdp_decisions"] = []
    problems = stix.validate_bundle(bad)
    assert any("x_cdp_containment" in p for p in problems) and any("x_cdp_decisions" in p for p in problems)
    assert stix._present({"a": 0, "b": False, "c": None, "d": [], "e": {"f": None, "g": ""}, "h": [None, 1, {}]}) == {"a": 0, "b": False, "h": [1]}
