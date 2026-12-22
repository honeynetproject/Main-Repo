"""The session incident report as a document (D-367; story first since cdp-report-v3, D-403): sections, tables, figures and
every fixed sentence. Page 1 tells what happened in plain words; the evidence follows in reading order (what the attacker
did, what the platform did, what the classifier said, containment); every identifier, hash and per-decision record is in
the technical appendix at the end.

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
    "hybrid_intro": "The classification is hybrid (D-428): the DistilBERT model (or, when the model is unavailable, the "
                    "fallback rules) and the technique rules of cdp-detect-v1 read the same commands, and both are shown. "
                    "The model learned the attack stages from labelled sessions; the rules name exactly what a command did.",
    "steps_note": "A new row starts when either side changes. Live updates are for people only; the agent reads the "
                  "classification from 15 commands on. The model reads about the first 15 commands, the rules read every "
                  "command, so in a long session the rules can find what the model never saw.",
    "detection_note_v5": "Each technique is a match of the rule catalogue cdp-detect-v1 on the raw command text, named after "
                         "MITRE ATT&CK; each command is shown with its number in the table of commands and, like there, with "
                         "known password patterns replaced by [redacted]. The rules carry no measured precision and their "
                         "severities are a judgement (D-425).",
    "detection_note": "Each technique is a match of the rule catalogue cdp-detect-v1 on the raw command text, named after "
                      "MITRE ATT&CK; the numbers are the command numbers in the table of commands. The rules carry no "
                      "measured precision and their severities are a judgement (D-425).",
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
        ("Techniques. Technique detections are signature matches: they name what a rule recognised, catch only what "
         "someone wrote a rule for, and are an inference like the classifier labels. Commands no rule explains are "
         "listed so that nothing is hidden.", "IMPL"),
        ("Containment. Block and disconnect statuses come from the Safety Guard's own record and are shown separately. "
         "A record still pending after the wait is shown as pending, not as a result.", "IMPL"),
        ("Display. Timestamps are shown as stored (UTC). Characters are limited to what the report fonts contain; others "
         "show as escapes. Reward values are shown to four decimals. A value the platform did not record prints as "
         "'not recorded', and image digests are not recorded at all.", "IMPL"),
        ("Indicators. The source address is a value observed on the honeypot connection. The STIX bundle holds "
         "observed data only: no indicator, no maliciousness claim and no ATT&CK technique.", "IMPL"),
    ],
}
# Plain words for codes (the dashboard uses the same words; a test keeps the two tables equal).
ACTION_WORDS = {0: "No change", 1: "Safe baseline", 2: "Default Cowrie", 3: "High engagement", 4: "Delayed responses",
                5: "Decoy files", 6: "Breadcrumbs", 7: "Controlled friction", 8: "Contextual responses"}
MODE_WORDS = {"off": "off", "shadow": "observing only (it decided, nothing was sent to the honeypot)",
              "act-frozen": "acting with a fixed policy (its decisions go to the honeypot, it learns nothing)",
              "act-learn": "acting and learning (its decisions go to the honeypot and it updates its table)"}
POLICY_WORDS = {"agent": "the trained agent", "static-a": "a fixed baseline that always keeps the default profile",
                "random": "a random choice (evaluation baseline)", "rule-v2": "an expert rule (evaluation baseline)"}
PROFILE_WORDS = {"SAFE_BASELINE": "Safe baseline", "PROFILE_A": "Default Cowrie", "PROFILE_B": "High engagement",
                 "PROFILE_C": "Delayed responses", "PROFILE_D": "Decoy files", "PROFILE_E": "Breadcrumbs",
                 "PROFILE_F": "Controlled friction", "PROFILE_G": "Contextual responses"}
EVENT_WORDS = {"profile_applied": "deception profile switched", "net_blocked": "network tool blocked",
               "download_simulated": "download simulated (nothing fetched)", "exec_simulated": "execution simulated",
               "pkg_simulated": "package install simulated", "delay_applied": "answer delayed", "decoy_access": "decoy file opened",
               "lure_followed": "lure followed", "friction": "permission error shown", "template_served": "tailored answer shown",
               "inconsistency": "answer differed from an earlier one"}
METHOD_WORDS = {"distilbert": "the DistilBERT model", "distilbert_with_rule_evidence": "the model, uncertain, with rule evidence",
                "rule_fallback": "rules only, because the model was not available", "none": "no classifier"}
CLOSURE_WORDS = {"cowrie.session.closed": "when the connection closed", "inferred_timeout": "after a period of inactivity (an inferred timeout)"}
FALLBACK_SOURCE_WORDS = {"confirmed": "fallback and technique rules agree", "model_only": "fallback rules only",
                         "rules_only": "technique rules only"}
TRIGGER_WORDS = {"display": "live update", "first_checkpoint": "agent checkpoint", "growth": "agent checkpoint",
                 "close": "session closed"}
TECHNIQUE_COMMANDS_SHOWN, TECHNIQUE_COMMAND_CHARS = 3, 48
SOURCE_WORDS = {"confirmed": "classifier and technique rules agree", "model_only": "classifier only",
                "rules_only": "technique rules only"}
STATIC = (TEXT, SOURCE_WORDS, "Session incident report", "Autonomous Cyber Deception Platform", NR, "Item", "Value", "Basis")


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
    observing = bool(decisions) and all(d.get("mode") == "shadow" for d in decisions)

    def kind(d) -> str:
        """on = changed the honeypot (applied); noop = chose no change; off = chose a change that was not applied."""
        return "noop" if not d.get("selected_action") else "on" if d.get("result_status") == "applied" else "off"

    def mark(cv, px, y, k, r=4.4):
        if k == "noop":
            cv.dot(px, y, 1.9, "chart_3")
        elif k == "on":
            cv.dot(px, y, r + 1.2, "page")
            cv.dot(px, y, r, "accent")
        else:
            cv.dot(px, y, r, "text")
            cv.dot(px, y, r - 1.4, "page")

    def paint(cv: pdf.Canvas):
        fs, lab_w = T.SIZES["furniture"], 96.0
        plot = cv.w - lab_w
        px_ = lambda v: None if x(v, plot) is None else lab_w + x(v, plot)          # noqa: E731
        y_hp, y_cmd, y_dec, y_axis = 4.0, 44.0, 84.0, 112.0
        # lane 1: the honeypot's profile; a deception profile in the accent, stock Cowrie (PROFILE_A) neutral
        cv.text(0, y_hp + 13, "Honeypot", fs, "strong")
        if not events:
            cv.rect(lab_w, y_hp, plot, 18, fill="chart_fill")
            cv.text(lab_w + plot / 2, y_hp + 12.5, "Default Cowrie the whole time (no profile change recorded)", fs,
                    "italic", "text", "middle")
        segs = [(lab_w, events[0]["details"].get("previous_profile"))] if events else []
        segs += [(px_(e["at"]), e["profile"]) for e in events if px_(e["at"]) is not None]
        for i, (x0, code) in enumerate(segs):
            x1 = segs[i + 1][0] - 1.5 if i + 1 < len(segs) else cv.w          # a small gap between segments
            deception = code not in (None, "PROFILE_A")
            cv.rect(x0, y_hp, max(x1 - x0, 0.8), 18, fill="accent" if deception else "chart_fill")
            label = PROFILE_WORDS.get(code, nr(code))
            if cv.width(label, fs, "strong") + 8 < x1 - x0:
                cv.text(x0 + 4, y_hp + 12.5, label, fs, "strong", "page" if deception else "text")
        # lane 2: attacker commands
        cv.text(0, y_cmd + 3, "Attacker commands", fs, "strong")
        for cm in c.get("commands") or []:
            px = px_(cm["at"])
            if px is not None:
                cv.line(px, y_cmd - 7, px, y_cmd + 7, "chart_1", 1.1)
        # lane 3: agent decisions, a label per run of the same mark and choice
        cv.text(0, y_dec + 3, "Agent decisions", fs, "strong")
        times = "×" if cv.doc.fonts["strong"].has("×") else "x"
        rows = {y_dec - 9.0: -1.0, y_dec + 15.0: -1.0}
        i = 0
        while i < len(decisions):
            j = i
            while j + 1 < len(decisions) and (kind(decisions[j + 1]), decisions[j + 1].get("selected_action")) == \
                    (kind(decisions[i]), decisions[i].get("selected_action")):
                j += 1
            d, n = decisions[i], j - i + 1
            px = px_(d["decided_at"])
            if kind(d) != "noop" and px is not None:
                text = ACTION_WORDS.get(d["selected_action"], str(d["selected_action"])) + (f" {times}{n}" if 1 < n < 100 else "")
                tw = cv.width(text, fs, "strong")
                flip = px - 3 + tw > cv.w
                lx = px + 3 - tw if flip else px - 3
                row = next((ry for ry, end in rows.items() if lx > end + 6), None)
                if row is not None:
                    cv.text(px + 3 if flip else lx, row, text, fs, "strong", "text", "end" if flip else "start")
                    rows[row] = px + 3 if flip else lx + tw
            i = j + 1
        for d in decisions:
            px = px_(d["decided_at"])
            if px is not None:
                mark(cv, px, y_dec, kind(d))
        if rec and px_(rec.get("created_at")) is not None:
            px = px_(rec["created_at"])
            cv.line(px, y_hp - 2, px, y_axis, "accent", 1.6)
            cv.text(px + (-4 if px > cv.w * 0.7 else 4), y_axis - 3, "containment record", fs, "strong", "accent",
                    "end" if px > cv.w * 0.7 else "start")
        # the time axis: round elapsed times, then the stored start and end
        cv.line(lab_w, y_axis, cv.w, y_axis, "text", T.RULES["fine"])
        cv.text(0, y_axis + 11, "Time since start", fs, "text", "muted")
        for t in time_ticks(span):
            tx = lab_w + plot * t / span
            cv.line(tx, y_axis, tx, y_axis + 3, "text", T.RULES["fine"])
            cv.text(tx, y_axis + 12, elapsed_text(t), fs, "text", "muted", "start" if t == 0 else "middle")
        cv.text(lab_w, y_axis + 25, f"Started {nr(s['started_at'])}, last activity {nr(s['ended_at'] or s['last_activity_at'])}",
                fs, "text", "muted")
        # legend
        lx, ly = 0.0, y_axis + 44
        items = [("on", "Changed the honeypot"),
                 ("off", "Chose a change, not sent (observing only)" if observing else "Chose a change that was not applied"),
                 ("noop", "Chose no change"), ("cmd", "Command")]
        for k, text in items:
            if lx and lx + 12 + cv.width(text, fs) > cv.w:            # wrap rather than run past the margin
                lx, ly = 0.0, ly + 14
            if k == "cmd":
                cv.line(lx + 4, ly - 6, lx + 4, ly + 4, "chart_1", 1.1)
            else:
                mark(cv, lx + 4, ly - 1, k, 4.0)
            cv.text(lx + 12, ly + 2, text, fs, "text")
            lx += 12 + cv.width(text, fs) + 16
    return paint


TICK_STEPS = (5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400)


def elapsed_text(s: float) -> str:
    """An axis label in whole units, at most two digits per unit, so the traceability rule never sees a computed long
    number (the same rule as the dashboard's ``dashboard/charts.py``, which ai_core may not import)."""
    s = int(round(s))
    if s == 0:
        return "0"
    if s >= 86400 and s % 86400 == 0:
        return f"{s // 86400} d"
    if s >= 3600:
        return f"{s // 3600} h" + (f" {s % 3600 // 60} min" if s % 3600 else "")
    if s >= 60:
        return f"{s // 60} min" + (f" {s % 60} s" if s % 60 else "")
    return f"{s} s"


def time_ticks(span: float, most: int = 6) -> list:
    step = next((t for t in TICK_STEPS if span / t <= most), TICK_STEPS[-1])
    return [i * step for i in range(int(span // step) + 1)]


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
    doc.table(caption, ["Item", "Value", "Basis"], rows, [24, 52, 24])


def duration(ms) -> str:
    """'3 min 22 s' from stored milliseconds; small numbers only, so every printed number stays traceable."""
    if ms is None:
        return NR
    sec = int(round(ms / 1000))
    m, sec = divmod(sec, 60)
    h, m = divmod(m, 60)
    return f"{h} h {m} min" if h else f"{m} min {sec} s" if m else f"{sec} s"


def hms(v) -> str:
    t = _t(v)
    return NR if t is None else t.strftime("%H:%M:%S")


def runs(rows: list) -> list:
    """Consecutive rows equal in every column but the first (a number) as one row whose first column reads 'a to b'."""
    out: list = []
    for r in rows:
        if out and tuple(out[-1][1][1:]) == tuple(r[1:]):
            out[-1][0][1] = r[0]
        else:
            out.append([[r[0], r[0]], list(r)])
    return [tuple([str(a) if a == b else f"{a} to {b}"] + r[1:]) for (a, b), r in out]


def words(table: dict, key) -> str:
    return table.get(key, NR if key in (None, "") else str(key))


def session_ms(s: dict):
    """Stored duration, else the stored start and end apart; None when neither is known."""
    if s["duration_ms"] is not None:
        return s["duration_ms"]
    a, b = _t(s["started_at"]), _t(s["ended_at"] or s["last_activity_at"])
    return None if a is None or b is None else (b - a).total_seconds() * 1000


def step_rows(hist: list) -> list:
    """Classification steps as table rows, consecutive steps with the same labels on both sides merged (D-428)."""
    rows = []
    for h in hist:
        key = (tuple(h["labels"]), tuple(h.get("rule_labels") or ()), h["method"])
        why = TRIGGER_WORDS.get(h["trigger"], str(h["trigger"]))
        if rows and rows[-1]["key"] == key:
            rows[-1]["to"] = h["command_count"]
            if why not in rows[-1]["why"]:
                rows[-1]["why"].append(why)
            continue
        rows.append({"key": key, "from": h["command_count"], "to": h["command_count"], "why": [why],
                     "model": ("fallback rules: " if h["method"] == "rule_fallback" else "") + (", ".join(h["labels"]) or "none"),
                     "rules": ", ".join(h.get("rule_labels") or ()) or "none"})
    return [(f"{r['from']} command{'' if r['from'] == 1 else 's'}" if r["from"] == r["to"] else f"{r['from']} to {r['to']} commands",
             ", ".join(r["why"]), r["model"], r["rules"]) for r in rows]


def technique_commands(indices: list, commands: list) -> str:
    """'#7 cat /etc/shadow; #13 cat /etc/shadow': the commands as the commands table shows them (already redacted)."""
    text = {x["n"]: x["text"] for x in commands}
    parts = []
    for i in indices[:TECHNIQUE_COMMANDS_SHOWN]:
        t = " ".join(str(text.get(i, "")).split())
        if len(t) > TECHNIQUE_COMMAND_CHARS:
            t = t[:TECHNIQUE_COMMAND_CHARS - 3] + "..."
        parts.append(f"#{i} {t}".rstrip())
    more = len(indices) - TECHNIQUE_COMMANDS_SHOWN
    return "; ".join(parts) + (f"; and {more} more" if more > 0 else "")


def summary_sentences(c: dict) -> str:
    """The plain account on page 1: built only from the content record, nothing interpreted."""
    s, dec, dc, cl = c["session"], c["decisions"], c["deception"], c["classification"]
    n, ms = s["command_count"], session_ms(s)
    out = [f"The attacker from {nr(s['source_ip'])} typed {n} command{'' if n == 1 else 's'}"
           + (f" over {duration(ms)}" if ms is not None else "")
           + (f"; the session ended {CLOSURE_WORDS.get(s['closure_reason'], '(' + str(s['closure_reason']) + ')')}." if s["closure_reason"] else ".")]
    found = (c.get("detections") or {}).get("labels") if c.get("detections") is not None else None
    rules = "" if found is None else f"; the technique rules found {', '.join(found) or 'nothing'}"
    out.append(f"The classifier labelled it {', '.join(cl['labels']) or 'with no label'}, using {words(METHOD_WORDS, cl['method'])}"
               f"{rules}; a label is an inference, not ground truth." if cl else
               "No classification is recorded" + (f"; the technique rules found {', '.join(found) or 'nothing'}." if found is not None else "."))
    if dec:
        applied = [d for d in dec if d["result_status"] == "applied" and d["selected_action"]]
        modes, pols = distinct(d["mode"] for d in dec), distinct(d["policy"] for d in dec)
        n_dec = f"{len(dec)} decision{'' if len(dec) == 1 else 's'}"
        if applied:
            what = f"{n_dec}, {len(applied)} applied, the last to {ACTION_WORDS.get(applied[-1]['selected_action'])}."
        elif all(d["selected_action"] == 0 for d in dec):
            what = f"{n_dec}, all of them 'no change', so nothing needed applying and the deception stayed as it was."
        else:
            what = f"{n_dec}, none applied, so the deception stayed as it was."
        out.append(f"The agent was {words(MODE_WORDS, modes)}, following {words(POLICY_WORDS, pols)}: {what}")
    else:
        out.append("The agent made no decision.")
    out.append(f"The honeypot recorded {dc['total']} deception event{'' if dc['total'] == 1 else 's'}: "
               + ", ".join(words(EVENT_WORDS, k) for k in sorted(dc["counts"])) + "." if dc["total"] else
               "The honeypot recorded no deception event.")
    rec, state = c["containment"], c["containment_state"]
    out.append("The Safety Guard has no containment record for this session (section 5 explains what that can mean)."
               if state == "none" or rec is None else
               f"The Safety Guard contained it: block {nr(rec['block_status'])}, disconnect {nr(rec['disconnect_status'])}"
               + (" (not final when this report was written)." if state == "pending" else "."))
    return " ".join(out)


def build(c: dict) -> pdf.Doc:
    s, dec, dc, cl = c["session"], c["decisions"], c["deception"], c["classification"]
    lab = c.get("data_label", "LAB")                    # LAB: a live lab session; SIM: synthetic test data (samples, fixtures)
    OBS, INF, AGT, GRD = f"observed [{lab}]", f"inferred [{lab}]", f"agent decision [{lab}]", f"guard record [{lab}]"
    sid, p = s["session_id"], c["provenance"]
    doc = pdf.Doc(f"CDP session incident report {sid}", c["generated_at"], header_left="Autonomous Cyber Deception Platform",
                  header_right=f"Session {sid}", footer_left=f"{c['report_version']}  generated {c['generated_at']}")
    doc.title_block("Session Incident Report", "Autonomous Cyber Deception Platform - isolated research lab",
                    "What happened in one honeypot session, written automatically from the platform database. "
                    "Research laboratory data only.",
                    [("Session", sid), ("Source address", nr(s["source_ip"])), ("Started (UTC)", nr(s["started_at"])),
                     ("Ended (UTC) and reason", f"{nr(s['ended_at'])} ({nr(s['closure_reason'])})"), ("Report ID", c["report_id"])])

    doc.heading(1, "Summary")
    doc.para(summary_sentences(c), lab)
    doc.contents_here()
    doc.page_break()

    doc.heading(1, "What the Attacker Did")
    if c["commands"]:
        days = {str(x["at"])[:10] for x in c["commands"] if x["at"]}
        one_day = len(days) == 1
        doc.table("Commands typed by the attacker, in order (observed)" + (f", times on {days.pop()} UTC" if one_day else ""),
                  ["#", "Time (UTC)", "Command"],
                  [(x["n"], hms(x["at"]) if one_day else nr(x["at"]), x["text"]) for x in c["commands"]],
                  [6, 18 if one_day else 30, 76 if one_day else 64], ["r", "l", "l"], lab,
                  TEXT["commands_note"] + (f" {c['commands_total']} commands were typed; the first {len(c['commands'])} are listed."
                                           if c["commands_truncated"] else ""))
    else:
        doc.para("No command was typed in this session.", lab)

    doc.heading(1, "What the Platform Did")
    if dec:
        doc.para(f"The agent was {words(MODE_WORDS, distinct(d['mode'] for d in dec))}, following "
                 f"{words(POLICY_WORDS, distinct(d['policy'] for d in dec))}. Identical decisions in a row are shown as one line; "
                 "the appendix lists every decision.", lab)
        paint = timeline_painter(c, doc.n_table + 1)
        merged = runs([(n, words(ACTION_WORDS, d["selected_action"]) + f" (action {d['selected_action']})", _result(d))
                       for n, d in enumerate(dec, 1)])
        doc.table("Agent decisions (agent decision)", ["Decisions", "First at (UTC)", "Choice", "Controller result"],
                  [(r[0], hms(dec[int(r[0].split(" ")[0]) - 1]["decided_at"]), r[1], r[2]) for r in merged],
                  [16, 18, 36, 30], ["l", "l", "l", "l"], lab, TEXT["decision_note"])
        if paint:
            doc.figure("The session over time: honeypot profile, attacker commands and agent decisions", 178, paint, lab,
                       "Honeypot profiles come from the extension's profile events, named where the name fits. Runs of the "
                       "same decision carry one label; the table above lists every run. A containment mark, if any, is "
                       "the Safety Guard record.")
    else:
        doc.para("No agent decision is recorded for this session.", lab)
    if dc["total"]:
        doc.table("Deception events by type (deception artefact)", ["Event type", "Count", "Meaning"],
                  [(k, n, words(EVENT_WORDS, k)) for k, n in sorted(dc["counts"].items())], [30, 12, 58], ["l", "r", "l"], lab)
        doc.table("Deception events in order (deception artefact)", ["Time (UTC)", "Event", "Profile", "Details"],
                  [(ts2(e["at"]), e["type"], nr(e["profile"]), pairs(e["details"], "; ") or "none")
                   for e in dc["items"]], [19, 22, 14, 45], ["l", "l", "l", "l"], lab, TEXT["deception_note"])
    steps = [(n, d) for n, d in enumerate(dec, 1) if d["reward"] is not None]
    if steps:
        doc.figure("Reward per transition and running total", 140, reward_painter([(n, d["reward"]) for n, d in steps]), lab,
                   "The components of every reward and the learning update are in the appendix.")

    doc.heading(1, "What the Classifier Said")
    hist = c.get("classification_history")
    if hist is not None:                                 # D-428: absent from content built before cdp-report-v5
        doc.para(TEXT["hybrid_intro"], lab)
        if c.get("intent"):
            fallback = cl is not None and cl["method"] == "rule_fallback"
            doc.table("Hybrid result: labels by source (classifier and technique rules)", ["Label", "Source"],
                      [(r["label"], (FALLBACK_SOURCE_WORDS if fallback else SOURCE_WORDS).get(r["source"], r["source"]))
                       for r in c["intent"]], [35, 65], tag=lab)
        if hist:
            doc.table("Classification over time: the classifier and the technique rules at each step",
                      ["After", "Why", "Classifier labels", "Technique rules"], step_rows(hist),
                      [16, 22, 31, 31], ["l", "l", "l", "l"], lab,
                      TEXT["steps_note"] + (f" The last {len(hist)} of {c['classification_steps_total']} classifications are shown."
                                            if c.get("classification_steps_total", 0) > len(hist) else ""))
    if cl is None:
        doc.para("No classification is recorded for this session.", lab)
    else:
        doc.table("Classifier output (an inference, not ground truth)", ["Item", "Value"], [
            ("Labels", ", ".join(cl["labels"]) or "none"), ("Method", nr(cl["method"])), ("Status", nr(cl["status"])),
            ("Taken at", nr(cl["trigger"])), ("Commands considered", nr(cl["command_count"])),
            ("Input truncated", nr(cl["truncated"])), ("Recorded (UTC)", nr(cl["created_at"]))]
            + ([("Technique rules, same commands", ", ".join(cl["rule_labels"]) or "none")] if "rule_labels" in cl else []),
            [30, 70], tag=lab)
        if cl["scores"]:
            kind = "probabilities" if cl["score_type"] == "model_probability" else f"scores ({nr(cl['score_type'])}, not probabilities)"
            doc.table(f"Label {kind}", ["Label", "Score", "Predicted"],
                      [(k, f4(v), "yes" if k in cl["labels"] else "no") for k, v in cl["scores"].items()],
                      [50, 25, 25], ["l", "r", "l"], lab, TEXT["classification_note"])
        else:
            doc.note(TEXT["classification_note"])

    det = c.get("detections")
    if det is not None:                                  # D-427: absent from content built before cdp-report-v4
        doc.heading(1, "Attack Techniques")
        if det["detections"]:
            rank = {s_: n for n, s_ in enumerate(("critical", "high", "medium", "low"))}
            rows = sorted(det["detections"], key=lambda d: (rank.get(d["severity"], 9), d["commands"][0]))
            v5 = "classification_history" in c           # D-428: v5 shows the commands themselves
            doc.table("Techniques matched by the rule catalogue (an inference, not ground truth)",
                      ["Technique", "Tactic", "Severity", "Commands"],
                      [(f"{d['technique']} {d['name']}", d["tactic"], d["severity"],
                        technique_commands(d["commands"], c["commands"]) if v5 else ", ".join(f"#{i}" for i in d["commands"]))
                       for d in rows], [34, 18, 10, 38] if v5 else [46, 22, 12, 20], ["l", "l", "l", "l"], lab,
                      (TEXT["detection_note_v5"] if v5 else TEXT["detection_note"]) + f" Catalogue {det['version']}.")
        else:
            doc.para("No technique rule matched a command of this session.", lab)
        if c.get("intent") and "classification_history" not in c:       # v4 kept it here; v5 opens the classifier section with it
            doc.table("Labels by source (classifier and technique rules)", ["Label", "Source"],
                      [(r["label"], SOURCE_WORDS.get(r["source"], r["source"])) for r in c["intent"]], [35, 65], tag=lab)
        if det["unexplained_commands"]:
            doc.para("Commands no rule explains: " + ", ".join(f"#{i}" for i in det["unexplained_commands"]) + ".", lab)

    doc.heading(1, "Containment")
    rec = c["containment"]
    if rec is None:
        doc.para(containment_line(c), lab)
    else:
        doc.table("Safety Guard record (the guard's own statuses, shown separately)", ["Item", "Value"], [
            ("Outcome at generation", containment_line(c)), ("Trigger", nr(rec["trigger_id"])), ("Origin", nr(rec["origin"])),
            ("Mode", nr(rec["mode"])), ("Block status", nr(rec["block_status"])), ("Disconnect status", nr(rec["disconnect_status"])),
            ("Verified", "yes" if rec["verified"] else "no"), ("Opened (UTC)", nr(rec["created_at"])),
            ("Completed (UTC)", nr(rec["completed_at"])), ("Reason", nr(rec["reason"]))], [30, 70], tag=lab)

    doc.heading(1, "Limitations")
    for text, tag in TEXT["limits"]:
        doc.bullets([text], tag)

    doc.heading(1, "Technical Appendix")
    doc.heading(2, "Provenance")
    cur = p["cursor"]
    doc.table("Report and build", ["Item", "Value"], [
        ("Report version", c["report_version"]), ("Generated (UTC)", c["generated_at"]),
        ("Database schema version", nr(p["schema_version"])), ("Session finalized (UTC)", nr(p["finalized_at"])),
        ("Action catalogue (this build)", p["action_catalogue"]), ("Image digests", NR)], [26, 74], tag="IMPL")
    rows = [("Content SHA-256", c["content_sha256"]),
            ("Source database cursor", NR if cur is None else
             f"log file {cur['log_file_id'].split(':')[-1][:12]}, committed offset {cur['committed_offset']}, updated {cur['updated_at']}")]
    if dec:
        rows += [("Agent mode", distinct(d["mode"] for d in dec)), ("Agent policy", distinct(d["policy"] for d in dec)),
                 ("State version", distinct(d["state_version"] for d in dec)), ("Reward version", distinct(d["reward_version"] for d in dec)),
                 ("Q-table SHA-256", distinct(d["qtable_sha256"] for d in dec)), ("Agent config SHA-256", distinct(d["config_sha256"] for d in dec)),
                 ("Reward config SHA-256", distinct(d["reward_config_sha256"] for d in dec))]
    if dc["total"]:
        rows.append(("Extension version", distinct(dc["extension_versions"])))
    if cl:
        rows.append(("Classifier", f"{nr(cl['method'])}, model {nr(cl['model_version'])}, rules {nr(cl['rule_set_version'])}"))
    doc.table("Data, agent and classifier identity in this session", ["Item", "Value"], rows, [26, 74], tag=lab)   # a hash fits one line
    doc.heading(2, "Evidence classes and labels")
    doc.table("Evidence classes used in this report", ["Class", "Meaning"], TEXT["classes"], [24, 76], tag="IMPL")
    doc.table("Labels on every datum", ["Label", "Meaning"], TEXT["labels"], [14, 86], tag="IMPL")
    doc.heading(2, "Session record")
    doc.table("Counts and connection as Cowrie recorded them (observed)", ["Item", "Value"], [
        ("Events stored", str(s["event_count"])), ("Commands typed", str(s["command_count"])),
        ("Login attempts failed", str(s["logins_failed"])), ("Login attempts succeeded", str(s["logins_succeeded"])),
        ("Downloads recorded by Cowrie", nr(s["download_count"])), ("Destination port", nr(s["dst_port"])),
        ("Protocol", nr(s["protocol"])), ("Duration (ms)", nr(s["duration_ms"])),
        ("Agent decisions", str(len(dec)) if dec else "none recorded")], [40, 60], tag=lab)
    if dec:
        doc.heading(2, "Every agent decision")
        doc.table("Agent decisions in order (agent decision)", ["#", "Decided (UTC)", "Kind", "Mode", "Action", "Target profile",
                                                                "Explored", "Submitted"],
                  [(n, ts2(d["decided_at"]), d["kind"], d["mode"], d["selected_action"], nr(d["target_profile"]),
                    "yes" if d["explored"] else "no", "yes" if d["submitted"] else "no") for n, d in enumerate(dec, 1)],
                  [4, 21, 13, 12, 9, 15, 12, 14], ["r", "l", "l", "l", "r", "l", "l", "l"], lab)
        doc.table("Controller results and observed effect (identical rows in a row merged)",
                  ["#", "Controller result", "Applied (UTC)", "Effect event (UTC)", "First command (UTC)"],
                  runs([(n, _result(d), ts2(d["applied_at"]), ts2(d["effect_event_at"]), ts2(d["first_command_at"]))
                        for n, d in enumerate(dec, 1)]), [9, 25, 22, 22, 22], ["l", "l", "l", "l", "l"], lab, TEXT["decision_note"])
        doc.table("Agent state at each decision (the observation as recorded; identical rows in a row merged)",
                  ["#", "State", "Observation features"],
                  runs([(n, d["state_id"], pairs(d["features"], ", ") or NR) for n, d in enumerate(dec, 1)]),
                  [10, 10, 80], ["l", "r", "l"], lab)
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
    return doc


def _result(d: dict) -> str:
    if d["result_status"]:
        return d["result_status"] + (f" ({d['result_code']})" if d["result_code"] else "")
    return "accepted, no final result" if d["submitted"] else "not submitted"


def render(c: dict) -> bytes:
    return build(c).render()
