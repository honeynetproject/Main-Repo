"""The session incident report as a document (D-367): sections, tables, figures and every fixed sentence.

``build(content)`` lays the content record of ``service.ReportService.content`` out with ``pdf.Doc``; ``render`` returns the
bytes. Nothing here reads the database or invents a value: a missing value prints as "not recorded". Every table or
paragraph states its basis, one of the evidence classes (observed, deception artefact, inferred, agent decision,
implementation) and one label: [LAB] the real Cowrie in the isolated lab, [SIM] simulator results, [IMPL] implementation
facts (D-226). All fixed prose is in ``TEXT`` so a test can read what the report says without any data.
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from . import pdf
from . import tokens as T

NR = "not recorded"
IMP = "implementation [IMPL]"

TEXT = {
    "intro": "This report was generated automatically from the platform database for one closed session of the isolated "
             "research laboratory. Every table states its basis: what was observed, what the platform showed the "
             "attacker, what the classifier inferred and what the agent decided. It contains no analyst interpretation.",
    "contain_none": "No containment record exists in the Safety Guard store at generation. A missing record can mean that "
                    "nothing was contained or that the store was unreadable; AI Core cannot tell the two apart.",
    "contain_final": "Final: block {block}, disconnect {disc}, verified {ver}.",
    "contain_pending": "NOT FINAL at generation: block {block}, disconnect {disc}. The Safety Guard had not finished when the "
                       "300-second wait ended, so the outcome below is the record as it stood and may differ later.",
    "classes": [("Observed fact", "A Cowrie event as stored by AI Core: connection, login counts, commands, timestamps."),
                ("Deception artefact", "Content the platform showed the attacker (profiles, decoys, lures, simulated downloads). "
                                       "Project-made and never attacker data or an indicator."),
                ("Inference", "Classifier or rule-fallback labels and scores. Not ground truth."),
                ("Agent decision", "The action the agent chose, the controller's result and the reward computed afterwards."),
                ("Analyst interpretation", "None recorded: this report is produced automatically.")],
    "labels": [("[LAB]", "Produced by the real Cowrie honeypot or the live platform in the isolated laboratory."),
               ("[SIM]", "Produced by the offline simulator, never by a live session."),
               ("[IMPL]", "A fact about the implementation (versions, formats, rules), not a measurement.")],
    "decision_note": "Controller result: 'accepted, no final result' means the controller took the action and has recorded "
                     "no final status; it is not shown as applied (D-031). Effect time is the extension's own event.",
    "deception_note": "Nothing was downloaded: simulated downloads fetch nothing (D-218). A URL typed by the attacker is "
                      "observed input. Decoy and lure identifiers are project-made fakes, not attacker data or indicators. "
                      "At most 60 events are listed; the counts above are complete.",
    "commands_note": "Passwords typed by the attacker are never included. Commands are shown as typed except where a known "
                     "password pattern was replaced by [redacted]; the patterns are not exhaustive. Control characters and "
                     "characters the fonts lack appear as escapes such as \\x1b. At most 400 commands are listed.",
    "reward_note": "Values are shown to four decimal places; the database holds the stored values. Reward weights were "
                   "calibrated in the Phase 13C simulator [SIM] and frozen (D-319); the values in this session come from its "
                   "live telemetry [LAB]. No claim is made here that the agent learned.",
    "reward_note_sim": "Values are shown to four decimal places; the database holds the stored values. Reward weights were "
                       "calibrated in the Phase 13C simulator [SIM] and frozen (D-319); the values in this report are synthetic "
                       "test data [SIM]. No claim is made here that the agent learned.",
    "classification_note": "The model reads only the first 128 tokens of the cumulative command text (about the first 15 "
                           "commands), so later commands never change a label. 'Harmless' often co-occurs with attack labels "
                           "and does not mean benign. Rule-fallback scores (1 or 0) are not probabilities.",
    "limits": [
        ("Scope. The platform runs only in an isolated research laboratory. This report makes no statement about "
         "real-world attackers or about any effect outside the laboratory.", "IMPL"),
        ("Learning. The report records what the agent decided and what reward it computed. It does not assess whether "
         "the agent learned or whether a deception changed the attacker's behaviour, and it summarizes no campaign; the "
         "committed Phase 13C evidence is the place for that.", "IMPL"),
        ("Labels. Observed facts, deception artefacts, classifier labels and agent decisions are kept apart in every "
         "table. Simulator results carry [SIM]; nothing from a simulator is presented as a live observation.", "IMPL"),
        ("Deception. A decision counts as applied only when the controller recorded a final applied result (D-031). "
         "Simulated downloads fetch nothing (D-218). Decoy and lure content is never reported as attacker data or as an "
         "indicator.", "IMPL"),
        ("Containment. Block and disconnect statuses come from the Safety Guard's own record and are shown separately. "
         "A record still pending after the wait is shown as pending, not as a result.", "IMPL"),
        ("Display. Timestamps are shown as stored (UTC). Characters are limited to what the report fonts contain; others "
         "show as escapes. Reward values are shown to four decimals. A value the platform did not record prints as "
         "'not recorded', and image digests are not recorded at all.", "IMPL"),
        ("Indicators. The source address is a value observed on the honeypot connection. The STIX bundle holds "
         "observed data only: no indicator, no maliciousness claim and no ATT&CK technique.", "IMPL"),
    ],
}
STATIC = (TEXT, "Session incident report", "Autonomous Cyber Deception Platform", NR, "Item", "Value", "Basis")


def nr(v) -> str:
    return NR if v is None or v == "" else str(v)


def pairs(d: dict, sep: str) -> str:
    """key=value text for a stored detail map: a missing value is 'not recorded', never Python's 'None' or 'True'."""
    return sep.join(f"{k}={'true' if v is True else 'false' if v is False else nr(v)}" for k, v in d.items())


def f4(v) -> str:
    return NR if v is None else f"{v:.4f}"


def ts2(v) -> str:
    """A stored timestamp over two lines (date, time) so it fits a narrow column; the digits are unchanged."""
    return NR if not v else str(v).replace("T", "\n", 1)


def distinct(values) -> str:
    return ", ".join(sorted({str(v) for v in values if v not in (None, "")})) or NR


def _t(v) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def containment_line(c: dict) -> str:
    rec, state = c["containment"], c["containment_state"]
    if state == "none" or rec is None:
        return TEXT["contain_none"]
    key = "contain_pending" if state == "pending" else "contain_final"
    return TEXT[key].format(block=nr(rec["block_status"]), disc=nr(rec["disconnect_status"]),
                            ver="yes" if rec["verified"] else "no")


# ---- figures ------------------------------------------------------------------------------------------------
def timeline_painter(c: dict, number_of_table: int):
    s, decisions = c["session"], c["decisions"]
    start, end = _t(s["started_at"]), _t(s["ended_at"] or s["last_activity_at"])
    if not start or not end or end <= start:
        return None
    span = (end - start).total_seconds()

    def x(v, w):
        t = _t(v)
        return None if t is None else max(0.0, min(1.0, (t - start).total_seconds() / span)) * w

    events = [e for e in c["deception"]["items"] if e["type"] == "profile_applied"]
    rec = c["containment"]

    def paint(cv: pdf.Canvas):
        w = cv.w
        cv.text(0, 10, "Active deception profile (from profile events)", T.SIZES["furniture"], "strong", "muted")
        cv.rect(0, 16, w, 30, stroke="chart_3", lw=T.RULES["hair"])
        marks = [(0.0, events[0]["details"].get("previous_profile"))] if events else []
        marks += [(x(e["at"], w), e["profile"]) for e in events if x(e["at"], w) is not None]
        if not events:
            cv.rect(0, 16, w, 30, fill="chart_fill", stroke="chart_2", lw=T.RULES["hair"])
        for i, (x0, name) in enumerate(marks):
            x1 = marks[i + 1][0] if i + 1 < len(marks) else w
            cv.rect(x0, 16, x1 - x0, 30, fill="chart_fill" if i % 2 == 0 else "rule", stroke="chart_2", lw=T.RULES["hair"])
            label = nr(name)
            if cv.width(label, T.SIZES["furniture"]) + 6 < x1 - x0:
                cv.text(x0 + 4, 35, label, T.SIZES["furniture"])
        if not events:
            cv.text(w / 2, 35, "no profile change recorded", T.SIZES["furniture"], "italic", "muted", "middle")
        cv.text(0, 68, f"Agent decisions (number = row of Table {number_of_table}; filled = applied, hollow = not applied or unconfirmed)",
                T.SIZES["furniture"], "strong", "muted")
        for n, d in enumerate(decisions, 1):
            px = x(d["decided_at"], w)
            if px is None:
                continue
            cv.dot(px, 90, 4.2, "chart_1")
            if d["result_status"] != "applied":
                cv.dot(px, 90, 2.4, "page")
            cv.text(px, 82, str(n), T.SIZES["furniture"], "text", "text", "middle")
        if rec and x(rec.get("created_at"), w) is not None:
            px = x(rec["created_at"], w)
            cv.line(px, 12, px, 108, "accent", 1.6)
            cv.text(px + (-4 if px > w * 0.7 else 4), 106, "containment record", T.SIZES["furniture"], "strong", "accent",
                    "end" if px > w * 0.7 else "start")
        cv.line(0, 114, w, 114, "text", T.RULES["fine"])
        cv.text(0, 128, nr(s["started_at"]), T.SIZES["furniture"], "text", "muted")
        cv.text(w, 128, nr(s["ended_at"] or s["last_activity_at"]), T.SIZES["furniture"], "text", "muted", "end")
        cv.text(w / 2, 128, "time axis proportional", T.SIZES["furniture"], "italic", "muted", "middle")
    return paint


def reward_painter(rows: List[tuple]):
    """rows: (decision number, reward). Bars are the per-transition rewards; the burgundy line is their running total."""
    run, cum = 0.0, []
    for _, r in rows:
        run += r
        cum.append(run)
    lo, hi = min([0.0] + [r for _, r in rows] + cum), max([0.0] + [r for _, r in rows] + cum)
    span = (hi - lo) or 1.0
    lo, span = lo - span * 0.12, span * 1.12                   # room below the lowest bar for its value label

    def paint(cv: pdf.Canvas):
        top, bot = 22.0, cv.h - 32.0
        yy = lambda v: top + (hi - v) / span * (bot - top)                     # noqa: E731
        cv.text(0, 10, "bars: reward per transition; burgundy line: running total of the bars shown",
                T.SIZES["furniture"], "strong", "muted")
        slot = cv.w / len(rows)
        for i, (n, r) in enumerate(rows):
            cx = slot * (i + 0.5)
            y0, y1 = sorted((yy(0), yy(r)))
            cv.rect(cx - slot * 0.3, y0, slot * 0.6, max(y1 - y0, 0.8), fill="chart_3", stroke="chart_1", lw=T.RULES["hair"])
            cv.text(cx, cv.h - 8, str(n), T.SIZES["furniture"], "text", "muted", "middle")
            if len(rows) <= 10:
                cv.text(cx, (y0 - 3) if r >= 0 else (y1 + 10), f4(r), T.SIZES["furniture"], "text", "text", "middle")
        cv.line(0, yy(0), cv.w, yy(0), "text", T.RULES["fine"])
        cv.text(2, yy(0) - 3, "0", T.SIZES["furniture"], "text", "muted")
        pts = [(slot * (i + 0.5), yy(v)) for i, v in enumerate(cum)]
        if len(pts) > 1:
            cv.poly(pts, "accent", 2.2)
        for px, py in pts:
            cv.dot(px, py, 3.2, "accent")
    return paint


# ---- the document ---------------------------------------------------------------------------------------------
def kv(doc: pdf.Doc, caption: str, rows: list) -> None:
    doc.table(caption, ["Item", "Value", "Basis"], rows, [24, 46, 30])


def build(c: dict) -> pdf.Doc:
    s, dec, dc, cl = c["session"], c["decisions"], c["deception"], c["classification"]
    lab = c.get("data_label", "LAB")                    # LAB: a live lab session; SIM: synthetic test data (samples, fixtures)
    OBS, INF, AGT, ART, GRD = (f"observed [{lab}]", f"inferred [{lab}]", f"agent decision [{lab}]",
                               f"deception artefact [{lab}]", f"guard record [{lab}]")
    sid, p = s["session_id"], c["provenance"]
    doc = pdf.Doc(f"CDP session incident report {sid}", c["generated_at"], header_left="Autonomous Cyber Deception Platform",
                  header_right=f"Session {sid}", footer_left=f"{c['report_version']}  generated {c['generated_at']}")
    doc.title_block("Session Incident Report", "Autonomous Cyber Deception Platform - isolated research lab",
                    "Generated automatically from the platform database. Research laboratory data only.",
                    [("Session", sid), ("Source address", nr(s["source_ip"])), ("Report ID", c["report_id"]),
                     ("Generated (UTC)", c["generated_at"]), ("Content SHA-256", c["content_sha256"])])
    doc.contents_here()
    doc.page_break()

    doc.heading(1, "Incident Summary")
    doc.para(TEXT["intro"], "IMPL")
    ended = f"{nr(s['ended_at'])} ({nr(s['closure_reason'])})"
    kv(doc, "Session at a glance", [
        ("Session ID", sid, OBS), ("Source address", nr(s["source_ip"]), OBS), ("Started (UTC)", nr(s["started_at"]), OBS),
        ("Ended (UTC) and reason", ended, OBS), ("Commands typed", str(s["command_count"]), OBS),
        ("Intent labels", ", ".join(c["labels"]) or "none", INF),
        ("Agent decisions", str(len(dec)) if dec else "none recorded", AGT),
        ("Containment", containment_line(c), GRD)])

    doc.heading(1, "Provenance and Labels")
    doc.heading(2, "Provenance")
    cur = p["cursor"]
    rows = [("Report version", c["report_version"], IMP), ("Generated (UTC)", c["generated_at"], IMP),
            ("Database schema version", nr(p["schema_version"]), IMP),
            ("Source database cursor", NR if cur is None else
             f"log file {cur['log_file_id'].split(':')[-1][:12]}, committed offset {cur['committed_offset']}, updated {cur['updated_at']}", OBS),
            ("Session finalized (UTC)", nr(p["finalized_at"]), IMP), ("Image digests", NR, IMP)]
    if dec:
        rows += [("Agent mode", distinct(d["mode"] for d in dec), AGT), ("Agent policy", distinct(d["policy"] for d in dec), AGT),
                 ("State version", distinct(d["state_version"] for d in dec), AGT),
                 ("Reward version", distinct(d["reward_version"] for d in dec), AGT),
                 ("Action catalogue (this build)", p["action_catalogue"], IMP),
                 ("Q-table SHA-256", distinct(d["qtable_sha256"] for d in dec), AGT),
                 ("Agent config SHA-256", distinct(d["config_sha256"] for d in dec), AGT),
                 ("Reward config SHA-256", distinct(d["reward_config_sha256"] for d in dec), AGT)]
    if dc["total"]:
        rows.append(("Extension version", distinct(dc["extension_versions"]), ART))
    if cl:
        rows.append(("Classifier", f"{nr(cl['method'])}, model {nr(cl['model_version'])}, rules {nr(cl['rule_set_version'])}", INF))
    kv(doc, "Where this report came from", rows)
    doc.heading(2, "Evidence classes and labels")
    doc.table("Evidence classes used in this report", ["Class", "Meaning"], TEXT["classes"], [24, 76], tag="IMPL")
    doc.table("Labels on every datum", ["Label", "Meaning"], TEXT["labels"], [14, 86], tag="IMPL")

    doc.heading(1, "Observed Activity")
    doc.heading(2, "Session record")
    kv(doc, "Counts and connection as Cowrie recorded them", [
        ("Events stored", str(s["event_count"]), OBS), ("Commands typed", str(s["command_count"]), OBS),
        ("Login attempts failed", str(s["logins_failed"]), OBS), ("Login attempts succeeded", str(s["logins_succeeded"]), OBS),
        ("Downloads recorded by Cowrie", nr(s["download_count"]), OBS), ("Destination port", nr(s["dst_port"]), OBS),
        ("Protocol", nr(s["protocol"]), OBS), ("Duration (ms)", nr(s["duration_ms"]), OBS)])
    doc.heading(2, "Command timeline")
    if c["commands"]:
        doc.table("Commands typed by the attacker, in order (observed)", ["#", "Time (UTC)", "Command"],
                  [(x["n"], x["at"], x["text"]) for x in c["commands"]], [6, 30, 64], ["r", "l", "l"], lab,
                  TEXT["commands_note"] + (f" {c['commands_total']} commands were typed; the first {len(c['commands'])} are listed."
                                           if c["commands_truncated"] else ""))
    else:
        doc.para("No command was typed in this session.", lab)

    doc.heading(1, "Machine Inference")
    doc.heading(2, "Classification")
    if cl is None:
        doc.para("No classification is recorded for this session.", lab)
    else:
        kv(doc, "Classifier output (an inference, not ground truth)", [
            ("Method", nr(cl["method"]), INF), ("Status", nr(cl["status"]), INF), ("Taken at", nr(cl["trigger"]), INF),
            ("Commands considered", nr(cl["command_count"]), INF), ("Input truncated", nr(cl["truncated"]), INF),
            ("Labels", ", ".join(cl["labels"]) or "none", INF), ("Recorded (UTC)", nr(cl["created_at"]), INF)])
        if cl["scores"]:
            kind = "probabilities" if cl["score_type"] == "model_probability" else f"scores ({nr(cl['score_type'])}, not probabilities)"
            doc.table(f"Label {kind}", ["Label", "Score", "Predicted"],
                      [(k, f4(v), "yes" if k in cl["labels"] else "no") for k, v in cl["scores"].items()],
                      [50, 25, 25], ["l", "r", "l"], lab, TEXT["classification_note"])
        else:
            doc.note(TEXT["classification_note"])

    if dec or dc["total"]:
        doc.heading(1, "Adaptive Deception")
        doc.heading(2, "Decisions and profile timeline")
        if dec:
            paint = timeline_painter(c, doc.n_table + 1)
            doc.table("Agent decisions in order (agent decision)", ["#", "Decided (UTC)", "Kind", "Mode", "Action", "Target profile",
                                                                    "Explored", "Submitted"],
                      [(n, ts2(d["decided_at"]), d["kind"], d["mode"], d["selected_action"], nr(d["target_profile"]),
                        "yes" if d["explored"] else "no", "yes" if d["submitted"] else "no") for n, d in enumerate(dec, 1)],
                      [4, 21, 13, 12, 9, 15, 12, 14], ["r", "l", "l", "l", "r", "l", "l", "l"], lab)
            if paint:
                doc.figure("Deception profile and agent decisions over the session", 138, paint, lab,
                           "Profile segments come from the extension's profile events, labelled where the name fits; the "
                           "containment mark is the Safety Guard record, if any.")
            doc.table("Controller results and observed effect", ["#", "Controller result", "Applied (UTC)", "Effect event (UTC)",
                                                                  "First command (UTC)"],
                      [(n, _result(d), ts2(d["applied_at"]), ts2(d["effect_event_at"]), ts2(d["first_command_at"]))
                       for n, d in enumerate(dec, 1)], [5, 25, 23, 23, 24], ["r", "l", "l", "l", "l"], lab, TEXT["decision_note"])
            doc.heading(2, "Observation behind each decision")
            doc.table("Agent state at each decision (the observation as recorded)", ["#", "State", "Observation features"],
                      [(n, d["state_id"], pairs(d["features"], ", ") or NR)
                       for n, d in enumerate(dec, 1)], [6, 10, 84], ["r", "r", "l"], lab)
        else:
            doc.para("No agent decision is recorded for this session.", lab)
        if dc["total"]:
            doc.heading(2, "Deception telemetry")
            doc.table("Deception events by type (deception artefact)", ["Event type", "Count"],
                      sorted(dc["counts"].items()), [70, 30], ["l", "r"], lab)
            doc.table("Deception events in order (deception artefact)", ["Time (UTC)", "Event", "Profile", "Details"],
                      [(ts2(e["at"]), e["type"], nr(e["profile"]), pairs(e["details"], "; ") or "none")
                       for e in dc["items"]], [19, 22, 14, 45], ["l", "l", "l", "l"], lab, TEXT["deception_note"])
        steps = [(n, d) for n, d in enumerate(dec, 1) if d["reward"] is not None]
        if steps:
            doc.heading(2, "Reward and learning update")
            comps = []
            for _, d in steps:
                comps += [k for k in (d["components"] or {}) if k not in comps]
            for i in range(0, len(steps), 6):          # six transitions per table keep every number on one line
                part = steps[i:i + 6]
                doc.table(f"Reward and its components, decisions {part[0][0]} to {part[-1][0]} (agent decision)",
                          ["Component"] + [f"#{n}" for n, _ in part],
                          [("Result",) + tuple(nr(d["transition_result"]) for _, d in part),
                           ("Reward",) + tuple(f4(d["reward"]) for _, d in part)]
                          + [(k,) + tuple(f4((d["components"] or {}).get(k)) for _, d in part) for k in comps],
                          [28] + [72 / len(part)] * len(part), ["l"] + ["r"] * len(part), lab)
            doc.table("Learning update per transition (agent decision)", ["#", "Q before", "Q after", "Visits", "Window events",
                                                                          "Terminal"],
                      [(n, f4(d["old_q"]), f4(d["new_q"]), nr(d["visits"]), nr(d["window_events"]),
                        nr(d["terminal_reason"] if d["terminal"] else "no")) for n, d in steps],
                      [6, 16, 16, 14, 20, 28], ["r", "r", "r", "r", "r", "l"], lab, (TEXT["reward_note"] if lab == "LAB" else TEXT["reward_note_sim"]))
            doc.figure("Reward per transition and running total", 140, reward_painter([(n, d["reward"]) for n, d in steps]),
                       lab)

    doc.heading(1, "Containment and Safety Guard")
    rec = c["containment"]
    if rec is None:
        doc.para(containment_line(c), lab)
    else:
        kv(doc, "Safety Guard record (the guard's own statuses, shown separately)", [
            ("Outcome at generation", containment_line(c), GRD), ("Trigger", nr(rec["trigger_id"]), GRD),
            ("Origin", nr(rec["origin"]), GRD), ("Mode", nr(rec["mode"]), GRD), ("Block status", nr(rec["block_status"]), GRD),
            ("Disconnect status", nr(rec["disconnect_status"]), GRD), ("Verified", "yes" if rec["verified"] else "no", GRD),
            ("Opened (UTC)", nr(rec["created_at"]), GRD), ("Completed (UTC)", nr(rec["completed_at"]), GRD),
            ("Reason", nr(rec["reason"]), GRD)])

    doc.heading(1, "Limitations")
    for text, tag in TEXT["limits"]:
        doc.bullets([text], tag)
    return doc


def _result(d: dict) -> str:
    if d["result_status"]:
        return d["result_status"] + (f" ({d['result_code']})" if d["result_code"] else "")
    return "accepted, no final result" if d["submitted"] else "not submitted"


def render(c: dict) -> bytes:
    return build(c).render()
