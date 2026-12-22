"""Row and text formatting for the dashboard. Standard library only, so both project venvs can test it.

Every rule that decides what an analyst reads lives here: ``accepted`` is never shown as ``applied`` (D-031), a failed
block is a failure, reward components come from the closed transition, shadow decisions have no reward and say that
they were never sent (a shadow choice is recorded only, D-215; it is not a controller failure).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Iterable, Optional

# cdp-actions-v2 (docs/DECEPTION_ACTIONS.md, ai_core/adaptive/actions.py); a test compares this table with the registry.
ACTION_CODES = {0: "NO_OP", 1: "RETURN_TO_SAFE_PROFILE", 2: "PROFILE_A_DEFAULT", 3: "PROFILE_B_HIGH_ENGAGEMENT",
                4: "PROFILE_C_DELAYED_RESPONSE", 5: "PROFILE_D_DECOY_RICH", 6: "PROFILE_E_INFORMATIVE_BREADCRUMBS",
                7: "PROFILE_F_CONTROLLED_FRICTION", 8: "PROFILE_G_CONTEXTUAL_RESPONSES"}
FEATURES = ("stage", "tempo", "last_reaction", "engaged", "profile_family", "risk")
COMPONENTS = ("novelty", "engagement", "ioc", "dwell", "switch_cost", "action_failure", "inconsistency")

# Controller lifecycle (D-031): only a final read-back result is "applied".
STATUS_TEXT = {"applied": "Applied (read-back confirmed)", "accepted": "Accepted, not yet confirmed applied",
               "requested": "Requested", "not_submitted": "Not submitted", "noop": "No-op (nothing to apply)",
               "rejected": "Rejected", "failed": "Failed", "expired": "Expired"}
BLOCK_TEXT = {"verified": "Block verified", "failed": "Block failed", "pending": "Block pending",
              "skipped": "Block skipped (not enforcing)", "refused_protected": "Block refused (protected address)"}
DISCONNECT_TEXT = {"verified": "Disconnect verified", "not_live": "Session no longer live", "failed": "Disconnect failed",
                   "pending": "Disconnect pending", "skipped": "Disconnect skipped (not enforcing)"}
METHOD_TEXT = {"distilbert": "DistilBERT", "distilbert_with_rule_evidence": "DistilBERT (uncertain) with rule evidence",
               "rule_fallback": "Rule fallback", "none": "No classifier"}
SESSION_TEXT = {"active": "Active", "closed": "Closed", "contained": "Contained", "timed_out": "Timed out"}
FAILURES = frozenset({"failed", "rejected", "expired"})

FALLBACK_NOTE = ("The classifier runs on the 23-rule fallback: it never produces Impact, Other or Harmless, its scores "
                 "are rule hits (1/0), not probabilities, and model confidence is always LOW.")
HARMLESS_NOTE = ("Labels are project labels (D-010). Harmless is an ordinary label that often appears together with "
                 "attack labels; it does not mean benign. Short sessions are not classified before the checkpoint "
                 "(15 commands by default).")
NO_REWARD = {"shadow": "no reward: shadow", "act-frozen": "no reward: act-frozen (not learning)", "off": "no reward: off"}


def action_label(action) -> str:
    return "none" if action is None else f"{action} {ACTION_CODES.get(action, '?')}"


def status_text(status) -> str:
    return STATUS_TEXT.get(status, str(status))


def is_failure(status) -> bool:
    return status in FAILURES


# Words that get a state icon in the tables (check, x, clock); everything else is plain text. The words always stay.
STATE_OK = frozenset({STATUS_TEXT["applied"], BLOCK_TEXT["verified"], DISCONNECT_TEXT["verified"]})
STATE_FAIL = frozenset({STATUS_TEXT[k] for k in FAILURES} | {BLOCK_TEXT["failed"], DISCONNECT_TEXT["failed"]})
STATE_WAIT = frozenset({STATUS_TEXT["accepted"], STATUS_TEXT["requested"], BLOCK_TEXT["pending"], DISCONNECT_TEXT["pending"]})


def state_kind(text) -> Optional[str]:
    return "ok" if text in STATE_OK else "fail" if text in STATE_FAIL else "wait" if text in STATE_WAIT else None


def parse_time(value) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def seconds_between(start, end) -> Optional[float]:
    a, b = parse_time(start), parse_time(end)
    return None if a is None or b is None else (b - a).total_seconds()


def seconds_text(seconds) -> str:
    if seconds is None:
        return "n/a"
    return f"{seconds * 1000:.0f} ms" if abs(seconds) < 1 else f"{seconds:.1f} s"


def clock(value) -> str:
    t = parse_time(value)
    return "n/a" if t is None else t.strftime("%Y-%m-%d %H:%M:%S")


def features_text(features: dict) -> str:
    return " / ".join(str((features or {}).get(k, "?")) for k in FEATURES)


def policy_text(policy) -> str:
    """The controller's permitted-action policy: AI Core publishes the whole document, the dashboard shows its identity."""
    if isinstance(policy, dict):
        return f"{policy.get('version', '?')}, {'valid' if policy.get('valid') else 'NOT VALID'}, sha256 {str(policy.get('sha256') or '')[:12]}..."
    return str(policy) if policy else "n/a"


def cap_note(shown: int, limit: int, what: str, total=None) -> str:
    """A list that hit its request limit must say so: the numbers beside it count only what was fetched."""
    if shown < limit:
        return ""
    return f"Counts and rows cover the newest {limit:,} {what}" + (f" of {total:,}" if total else "") + "; older ones are not included."


def labels_text(labels) -> str:
    return ", ".join(labels) if labels else "none"


# ---- sessions and classification ------------------------------------------------------------------------
def latest_predictions(predictions: Iterable[dict]) -> dict:
    """session_id -> its newest prediction (the API lists newest first)."""
    latest: dict = {}
    for p in predictions:
        latest.setdefault(p["session_id"], p)
    return latest


def session_rows(sessions: list, predictions: list) -> list:
    latest = latest_predictions(predictions)
    rows = []
    for s in sessions:
        p = latest.get(s["session_id"]) or {}
        rows.append({"Session": s["session_id"], "Source": s.get("source_ip") or "n/a",
                     "Status": SESSION_TEXT.get(s["status"], s["status"]), "Started": clock(s.get("started_at")),
                     "Last event": clock(s.get("last_activity_at")),
                     "Duration": seconds_text(seconds_between(s.get("started_at"), s.get("ended_at") or s.get("last_activity_at"))),
                     "Commands": s.get("command_count", 0), "Labels": labels_text(p.get("predicted_labels")) if p else "not classified",
                     "Classifier": METHOD_TEXT.get(p.get("method"), "n/a") if p else "n/a"})
    return rows


def prediction_rows(predictions: list) -> list:
    return [{"Time": clock(p.get("created_at")), "Session": p.get("session_id"), "Trigger": p.get("trigger"),
             "Commands": p.get("command_count"), "Classifier": METHOD_TEXT.get(p.get("method"), p.get("method")),
             "Result": p.get("status"), "Labels": labels_text(p.get("predicted_labels")),
             "Tokens": p.get("token_count"), "Truncated": "yes" if p.get("truncated") else "no"} for p in predictions]


def label_counts(predictions: list) -> list:
    """Label frequency over each session's newest classification, as rows (label, sessions)."""
    counts: dict = defaultdict(int)
    for p in latest_predictions(predictions).values():
        for label in p.get("predicted_labels") or ():
            counts[label] += 1
    return [{"Label": k, "Sessions": v} for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


# ---- agent decisions, transitions and reward ---------------------------------------------------------------
SHADOW_NOT_SENT = "shadow mode records the choice and never sends it to the controller"
SHADOW_RUN_TEXT = "the agent is only observing"          # the session timeline's plain-language form (D-400)


def shadow_not_sent(d: dict) -> bool:
    """A shadow decision that chose a real action: by design it was never sent (D-215). Without saying so, the row reads
    "selected PROFILE_X, executed No-op, not submitted", which looks like a controller that ignored the agent."""
    return d.get("mode") == "shadow" and d.get("status") == "not_submitted" and d.get("selected_action") not in (None, 0)


def executed_text(d: dict) -> str:
    if d.get("executed_action") is None:
        return "pending (no final result yet)"
    text = action_label(d["executed_action"])
    return f"{text} (shadow: not sent)" if shadow_not_sent(d) else text


def controller_text(d: dict) -> str:
    text = status_text(d.get("status"))
    return f"{text}: {SHADOW_NOT_SENT}" if shadow_not_sent(d) else text


def reward_text(d: dict) -> str:
    if d.get("mode") in NO_REWARD:
        return NO_REWARD[d["mode"]]
    return "pending (transition open)" if d.get("reward") is None else f"{d['reward']:+.2f}"


def latency_texts(d: dict) -> dict:
    """Decision-to-applied is on AI Core's clock; the effect event and the first command are on Cowrie's event clock."""
    return {"Committed to decided": seconds_text(seconds_between(d.get("committed_at"), d.get("decided_at"))),
            "Decided to applied": seconds_text(seconds_between(d.get("decided_at"), d.get("applied_at"))),
            "Decided to effect event": seconds_text(seconds_between(d.get("decided_at"), d.get("effect_event_at"))),
            "Effect event to first command": seconds_text(seconds_between(d.get("effect_event_at"), d.get("first_command_at")))}


def decision_rows(decisions: list) -> list:
    """One row per decision; the controller column is the final result, never a guess (D-031)."""
    rows = []
    for d in decisions:
        lat = latency_texts(d)
        rows.append({"Time": clock(d.get("decided_at")), "Kind": d.get("kind"), "Mode": d.get("mode"),
                     "Policy": d.get("policy"), "State": d.get("state_id"), "Features": features_text(d.get("features")),
                     "Permitted": " ".join(map(str, d.get("permitted") or [])) or "none",
                     "Selected": action_label(d.get("selected_action")), "Executed": executed_text(d),
                     "Epsilon": f"{d.get('epsilon', 0):.2f}", "Choice": "explored" if d.get("explored") else "greedy",
                     "Controller": controller_text(d), "Result code": d.get("result_code") or "",
                     "Reward": reward_text(d), "Decided to applied": lat["Decided to applied"],
                     "Decided to effect event": lat["Decided to effect event"]})
    return rows


def component_rows(items: list) -> list:
    """Reward components per closed transition or per decision that has one (cdp-adaptive-reward-v2)."""
    rows = []
    for t in items:
        comps = t.get("components_json") or t.get("reward_components") or {}
        total = t.get("reward")
        rows.append({"Time": clock(t.get("created_at") or t.get("decided_at")),
                     **({"Session": t["session_id"]} if "session_id" in t else {}),
                     "Executed": action_label(t.get("executed_action")),
                     **{c.replace("_", " ").capitalize(): f"{comps.get(c, 0):+.2f}" for c in COMPONENTS},
                     "Total": "n/a" if total is None else f"{total:+.2f}"})
    return rows


def profile_effects(transitions: list) -> list:
    """Per executed action: applications, the share of reward windows with engagement or inconsistency, mean reward.

    Engagement and inconsistency come from the reward components of closed transitions, so they are window counts, not
    event counts; per-event counts need the selected session's events (``deception_event_rows``)."""
    groups: dict = defaultdict(list)
    for t in transitions:
        groups[t["executed_action"]].append(t)
    rows = []
    for action in sorted(groups):
        ts = groups[action]
        comps = [t.get("components_json") or {} for t in ts]
        n = len(ts)
        eng = sum(1 for c in comps if c.get("engagement", 0) > 0)
        inc = sum(1 for c in comps if c.get("inconsistency", 0) < 0)
        rows.append({"Executed action": action_label(action), "Windows": n,
                     "Applied": sum(1 for t in ts if t.get("result") == "applied"),
                     "Windows with engagement": eng, "Engagement share": f"{100 * eng / n:.0f} %",
                     "Windows with inconsistency": inc, "Failed requests": sum(1 for t in ts if t.get("result") in FAILURES),
                     "Mean reward": f"{sum(t['reward'] for t in ts) / n:+.2f}"})
    return rows


def deception_event_rows(events: list) -> list:
    """cdp.deception.* events of one or more sessions, counted per (profile, event type)."""
    counts: dict = defaultdict(int)
    for e in events:
        kind = e.get("source_event_type") or ""
        if kind.startswith("cdp.deception."):
            counts[((e.get("raw_event") or {}).get("profile") or "n/a", kind.removeprefix("cdp.deception."))] += 1
    return [{"Profile": p, "Event": k, "Count": n} for (p, k), n in sorted(counts.items())]


def learning_series(learning: dict, window: int = 20) -> list:
    """Chronological per-episode reward and its rolling mean, from /agent/learning (which lists newest first)."""
    episodes = list(reversed(learning.get("episodes") or []))
    out = []
    for i, e in enumerate(episodes):
        recent = [x["reward_total"] or 0 for x in episodes[max(0, i - window + 1): i + 1]]
        out.append({"episode": i + 1, "session_id": e["session_id"], "reward": e["reward_total"] or 0,
                    "rolling": sum(recent) / len(recent)})
    return out


def executed_action_rows(learning: dict) -> list:
    return [{"Executed action": action_label(int(a)), "Transitions": n}
            for a, n in sorted((learning.get("totals") or {}).get("executed_actions", {}).items(), key=lambda kv: int(kv[0]))]


# ---- containment -------------------------------------------------------------------------------------------
def containment_rows(items: list) -> list:
    """Block and disconnect are separate columns (D-031, D-036); each keeps its own wording and failure."""
    rows = []
    for c in items:
        block = (c.get("detail_json") or {}).get("block") or {}
        rows.append({"Session": c.get("session_id"), "Source": c.get("source_ip"), "Trigger": c.get("trigger_id"),
                     "Origin": c.get("origin"), "Mode": c.get("mode"),
                     "Block": BLOCK_TEXT.get(c.get("block_status"), c.get("block_status")),
                     "Disconnect": DISCONNECT_TEXT.get(c.get("disconnect_status"), c.get("disconnect_status")),
                     "Verified": "yes" if c.get("verified") else "no", "Created": clock(c.get("created_at")),
                     "Completed": clock(c.get("completed_at")),
                     "Detail": " ".join(str(block[k]) for k in ("code", "detail") if block.get(k)) or ""})
    return rows


# ---- reports -----------------------------------------------------------------------------------------------------
def report_rows(reports: list) -> list:
    return [{"Report": r["report_id"], "Session": r["session_id"], "Created": clock(r.get("created_at")),
             "Content SHA-256": (r.get("content_sha256") or "")[:16] + "..."} for r in reports]


# ---- plain language (the redesign, D-400): every code the analyst sees gets words; the codes stay in "Technical details" --
MODE_TEXT = {"off": "Off: the agent makes no decisions",
             "shadow": "Observing only: the agent decides but nothing is sent to the honeypot",
             "act-frozen": "Acting with a fixed policy: decisions go to the honeypot, nothing is learned",
             "act-learn": "Acting and learning: decisions go to the honeypot and the agent updates its table"}
MODE_SHORT = {"off": "Off", "shadow": "Observing only", "act-frozen": "Acting, not learning", "act-learn": "Acting and learning"}
POLICY_TEXT = {"agent": "The trained agent", "static-a": "Fixed baseline (always the default profile)",
               "random": "Random choice (evaluation baseline)", "rule-v2": "Expert rule (evaluation baseline)"}
CLASSIFIER_TEXT = {"distilbert": "DistilBERT model", "rule_fallback": "Rules only (the model is not available)",
                   "not_started": "Not started yet", "unavailable": "Not available"}
ACTION_TEXT = {0: "No change", 1: "Safe baseline", 2: "Default Cowrie", 3: "High engagement", 4: "Delayed responses",
               5: "Decoy files", 6: "Breadcrumbs", 7: "Controlled friction", 8: "Contextual responses"}
ACTION_HELP = {0: "keep the current profile", 1: "a restricted system where network tools are missing",
               2: "stock Cowrie answers; network tools fail as offline", 3: "downloads, execution and installs are simulated",
               4: "each command answers after a short delay", 5: "fake credential and data files to find",
               6: "hints that point to other machines", 7: "plausible permission errors on persistence attempts",
               8: "a busier server with tailored answers"}
PROFILE_TEXT = {"SAFE_BASELINE": "Safe baseline", "PROFILE_A": "Default Cowrie", "PROFILE_B": "High engagement",
                "PROFILE_C": "Delayed responses", "PROFILE_D": "Decoy files", "PROFILE_E": "Breadcrumbs",
                "PROFILE_F": "Controlled friction", "PROFILE_G": "Contextual responses"}
EVENT_TEXT = {"profile_applied": "Deception switched to", "net_blocked": "Network tool blocked",
              "download_simulated": "Download simulated (nothing fetched)", "exec_simulated": "Execution simulated",
              "pkg_simulated": "Package install simulated", "delay_applied": "Answer delayed", "decoy_access": "Decoy file opened",
              "lure_followed": "Lure followed", "friction": "Permission error shown", "template_served": "Tailored answer shown",
              "inconsistency": "Answer differed from an earlier one"}
RESULT_TEXT = {"applied": "applied", "accepted": "sent, not yet confirmed", "requested": "sent, not yet confirmed",
               "not_submitted": "not sent", "rejected": "refused", "failed": "failed", "expired": "expired", "noop": "nothing to apply"}


def mode_help(mode) -> str:
    return MODE_TEXT.get(mode, "").split(": ", 1)[-1]


def plain(table: dict, key, fallback: str = "unknown") -> str:
    return table.get(key, str(key) if key not in (None, "") else fallback)


def duration_text(seconds) -> str:
    """'3 min 22 s'; small numbers only, so the report's traceability rule holds for it too."""
    if seconds is None:
        return "n/a"
    s = int(round(seconds))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h} h {m} min" if h else f"{m} min {s} s" if m else f"{s} s"


def when_text(value) -> str:
    """'Dec 10, 21:11' (UTC). The year appears only when it is not the current one would be noise in a lab week."""
    t = parse_time(value)
    return "n/a" if t is None else t.strftime("%b %d, %H:%M").replace(" 0", " ")


def time_text(value) -> str:
    t = parse_time(value)
    return "n/a" if t is None else t.strftime("%H:%M:%S")


def intent_text(labels) -> str:
    return ", ".join(labels) if labels else "not classified yet"


def session_status_text(s: dict) -> str:
    return SESSION_TEXT.get(s.get("status"), s.get("status") or "unknown")


def session_list(sessions: list, predictions: list) -> list:
    """The compact Sessions list: one row a session, plain words, the newest classification."""
    latest = latest_predictions(predictions)
    out = []
    for s in sessions:
        p = latest.get(s["session_id"]) or {}
        out.append({"id": s["session_id"], "when": when_text(s.get("started_at")), "source": s.get("source_ip") or "n/a",
                    "duration": duration_text(seconds_between(s.get("started_at"), s.get("ended_at") or s.get("last_activity_at"))),
                    "commands": s.get("command_count", 0), "intent": intent_text(p.get("predicted_labels")),
                    "status": session_status_text(s), "status_key": s.get("status")})
    return out


def decision_runs(decisions: list) -> list:
    """Consecutive decisions with the same choice and the same controller result, as one line each. A shadow choice of a
    real action says why it was not sent, so it never reads as a controller that ignored the agent."""
    runs: list = []
    for n, d in enumerate(decisions, 1):
        shadow = shadow_not_sent(d)
        key = (d.get("selected_action"), d.get("status"), shadow)
        if runs and runs[-1]["key"] == key:
            runs[-1]["last"], runs[-1]["count"] = n, runs[-1]["count"] + 1
        else:
            result = plain(RESULT_TEXT, d.get("status")) + (f" ({SHADOW_RUN_TEXT})" if shadow else "")
            runs.append({"key": key, "first": n, "last": n, "count": 1, "at": d.get("decided_at"),
                         "action": plain(ACTION_TEXT, d.get("selected_action")), "result": result,
                         "applied": d.get("status") == "applied", "failed": is_failure(d.get("status"))})
    for r in runs:
        r["text"] = (f"Decision {r['first']}" if r["count"] == 1 else f"Decisions {r['first']} to {r['last']}") + \
                    f": {r['action']}, {r['result']}"
    return runs


def decision_marks(decisions: list, rel) -> list:
    """The agent lane of the session timeline: ``on`` changed the honeypot (applied), ``noop`` chose no change, ``off``
    chose a change that was not applied (not sent, refused, failed, expired or still waiting). ``rel`` turns a stored
    time into seconds since the session start (None when unknown)."""
    out = []
    for n, d in enumerate(decisions, 1):
        t = rel(d.get("decided_at"))
        if t is None:
            continue
        action = d.get("selected_action")
        kind = "noop" if not action else "on" if d.get("status") == "applied" else "off"
        result = plain(RESULT_TEXT, d.get("status")) + (f" ({SHADOW_RUN_TEXT})" if shadow_not_sent(d) else "")
        out.append({"t": t, "kind": kind, "label": plain(ACTION_TEXT, action),
                    "tip": f"Decision {n}, {time_text(d.get('decided_at'))} UTC: {plain(ACTION_TEXT, action)}, {result}"})
    return out


def session_story(events: list, decisions: list, predictions: list = ()) -> list:
    """One time-ordered list: commands, deception events, logins and the close, with decision runs placed at their start,
    and every classification step whose labels changed (D-428)."""
    items, last = [], None
    for p in predictions or ():
        key = (tuple(p.get("predicted_labels") or ()), tuple(p.get("rule_labels") or ()), p.get("method"))
        if key == last:
            continue
        last, n = key, p.get("command_count")
        side = "fallback rules" if p.get("method") == FALLBACK_METHOD else "model"
        items.append({"at": p.get("created_at"), "kind": "classify",
                      "text": f"Classified after {n} command{'s' if n != 1 else ''}: {side} {labels_text(key[0])}; "
                              f"technique rules {labels_text(key[1])}"})
    for e in events:
        kind, raw = e.get("source_event_type") or "", e.get("raw_event") or {}
        if kind == "cowrie.command.input":
            items.append({"at": e.get("timestamp_utc"), "kind": "command", "text": raw.get("input", "")})
        elif kind.startswith("cdp.deception."):
            short = kind.removeprefix("cdp.deception.")
            detail = raw.get("path") or raw.get("url") or raw.get("host") or ""
            text = (f"{EVENT_TEXT['profile_applied']} {plain(PROFILE_TEXT, raw.get('profile'))}" if short == "profile_applied"
                    else plain(EVENT_TEXT, short) + (f": {detail}" if detail else ""))
            items.append({"at": e.get("timestamp_utc"), "kind": "deception", "text": text})
        elif kind in ("cowrie.login.success", "cowrie.login.failed"):
            items.append({"at": e.get("timestamp_utc"), "kind": "event",
                          "text": "Logged in" if kind.endswith("success") else "Login refused"})
        elif kind == "cowrie.session.closed":
            items.append({"at": e.get("timestamp_utc"), "kind": "event", "text": "Session closed"})
    for r in decision_runs(decisions):
        items.append({"at": r["at"], "kind": "decision", "text": r["text"], "applied": r["applied"], "failed": r["failed"]})
    return sorted(items, key=lambda i: (i["at"] or "", {"event": 0, "command": 1, "classify": 2, "decision": 3,
                                                        "deception": 4}[i["kind"]]))


def session_summary(d: dict, labels, method, rule_labels=None) -> str:
    """One or two plain sentences: what the attacker did, what the platform did, how it ended. The classification names
    both sides of the hybrid view and where they agree (D-428)."""
    secs = seconds_between(d.get("started_at"), d.get("ended_at") or d.get("last_activity_at"))
    n = d.get("command_count", 0)
    parts = [f"{n} command{'s' if n != 1 else ''} typed over {duration_text(secs)}."]
    side = ("The fallback rules (model unavailable) label" if method == FALLBACK_METHOD
            else f"The {plain(METHOD_TEXT, method)} model labels")
    rules = list(rule_labels or ())
    if labels:
        both = sorted(set(labels) & set(rules))
        parts.append(f"{side} it {', '.join(labels)}; the technique rules found {', '.join(rules) or 'nothing'}"
                     + (f" (both: {', '.join(both)})." if both else "."))
    elif rules:
        parts.append(f"Not classified yet; the technique rules found {', '.join(rules)}.")
    decisions = d.get("decisions") or []
    applied = [x for x in decisions if x.get("status") == "applied" and x.get("selected_action")]
    modes = {x.get("mode") for x in decisions}
    if not decisions:
        parts.append("The agent made no decision.")
    elif modes == {"shadow"}:
        parts.append(f"The agent was observing only: {len(decisions)} decisions, nothing sent.")
    elif applied:
        parts.append(f"The deception changed {len(applied)} time{'s' if len(applied) != 1 else ''}, last to "
                     f"{plain(ACTION_TEXT, applied[-1]['selected_action'])}.")
    elif all(x.get("selected_action") == 0 for x in decisions):
        parts.append(f"The agent made {len(decisions)} decisions, all of them no change, so the deception stayed as it was.")
    else:
        parts.append(f"The agent made {len(decisions)} decisions and kept the deception as it was.")
    c = d.get("containment")
    parts.append("Not contained." if not c else
                 f"Contained: {BLOCK_TEXT.get(c.get('block_status'), c.get('block_status')).lower()}, "
                 f"{DISCONNECT_TEXT.get(c.get('disconnect_status'), c.get('disconnect_status')).lower()}.")
    return " ".join(parts)


def hourly_counts(sessions: list, now, hours: int = 24) -> list:
    """Sessions started in each of the last ``hours`` hours (oldest first), as (hour label, count)."""
    from datetime import timedelta
    end = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    counts = [0] * hours
    for s in sessions:
        t = parse_time(s.get("started_at"))
        if t is not None and end - timedelta(hours=hours) <= t < end:
            counts[int((t - (end - timedelta(hours=hours))).total_seconds() // 3600)] += 1
    return [((end - timedelta(hours=hours - i)).strftime("%H:00"), c) for i, c in enumerate(counts)]


# ---- technique detections (cdp-detect-v1, D-425/D-426) ----------------------------------------------------------------
SOURCE_TEXT = {"confirmed": "model and rules agree", "model_only": "model only", "rules_only": "rules only"}
SEVERITY_ORDER = ("critical", "high", "medium", "low")
SEVERITY_KIND = {"critical": "crit", "high": "crit", "medium": "warn", "low": "neutral"}


TRIGGER_TEXT = {"display": "live update", "first_checkpoint": "agent checkpoint", "growth": "agent checkpoint",
                "checkpoint_15": "agent checkpoint", "close": "session closed"}
FALLBACK_METHOD = "rule_fallback"
FALLBACK_SOURCE_TEXT = {"confirmed": "fallback and technique rules agree", "model_only": "fallback rules only",
                        "rules_only": "technique rules only"}
EXAMPLE_SHOWN_CHARS = 60


def model_side_text(method) -> str:
    """Who produced the classifier side of a step: the model, or the fallback rules when the model was unavailable."""
    if method == FALLBACK_METHOD:
        return "Fallback rules (model unavailable)"
    return plain(METHOD_TEXT, method, "none yet")


def hybrid_text(method) -> str:
    """The "Classifier" fact of a session: both sides of the hybrid classification (D-428)."""
    if not method or method == "none":
        return "Not classified yet"
    if method == FALLBACK_METHOD:
        return "Fallback rules + technique rules (model unavailable)"
    return f"{plain(METHOD_TEXT, method)} + technique rules (hybrid)"


def classification_steps(predictions: list, limit: int = 40) -> list:
    """The session's classifications in order, both sides side by side (D-428). Consecutive steps with the same labels
    on both sides and the same classifier are one row ("after 8 to 13 commands"); labels new since the previous row are
    marked. At most ``limit`` rows, the newest kept."""
    rows = []
    for p in predictions or ():
        model, rules = list(p.get("predicted_labels") or ()), list(p.get("rule_labels") or ())
        key = (tuple(model), tuple(rules), p.get("method"))
        n, why = p.get("command_count"), TRIGGER_TEXT.get(p.get("trigger"), p.get("trigger") or "")
        if rows and rows[-1]["key"] == key:
            r = rows[-1]
            r["to"], r["count"] = n, r["count"] + 1
            if why not in r["why"]:
                r["why"].append(why)
            continue
        prev_m, prev_r = (set(rows[-1]["model_set"]), set(rows[-1]["rules_set"])) if rows else (set(), set())
        rows.append({"key": key, "from": n, "to": n, "count": 1, "time": time_text(p.get("created_at")), "why": [why],
                     "method": model_side_text(p.get("method")), "fallback": p.get("method") == FALLBACK_METHOD,
                     "model": [(label, bool(rows) and label not in prev_m) for label in model],
                     "rules": [(label, bool(rows) and label not in prev_r) for label in rules],
                     "agree": sorted(set(model) & set(rules)), "model_set": model, "rules_set": rules})
    for r in rows:
        r["after"] = (f"{r['from']} command{'s' if r['from'] != 1 else ''}" if r["from"] == r["to"]
                      else f"{r['from']} to {r['to']} commands")
        r["why_text"] = ", ".join(w for w in r["why"] if w) + (f" ({r['count']} classifications)" if r["count"] > 1 else "")
    return rows[-limit:]


def short_command(text: str, n: int = EXAMPLE_SHOWN_CHARS) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n - 1] + "\u2026"


def intent_rows(intent, method=None) -> list:
    """The fused labels of a session, each with where it comes from in plain words. When the model was unavailable the
    classifier side is the fallback rules, and the words say so (D-428)."""
    text = FALLBACK_SOURCE_TEXT if method == FALLBACK_METHOD else SOURCE_TEXT
    return [{"label": r["label"], "source": text.get(r["source"], r["source"]), "key": r["source"]}
            for r in intent or ()]


def technique_rows(found: Optional[dict], commands: list, shown: int = 2) -> list:
    """One row a detected technique, most severe first, with up to ``shown`` of the commands that triggered it."""
    rows = []
    for d in (found or {}).get("detections") or ():
        idx = [i for i in d.get("commands") or () if 0 < i <= len(commands)]
        rows.append({"technique": d["technique"], "name": d["name"], "tactic": d["tactic"], "label": d["label"],
                     "severity": d["severity"], "kind": SEVERITY_KIND.get(d["severity"], "neutral"),
                     "examples": [(i, commands[i - 1]) for i in idx[:shown]], "more": max(0, len(idx) - shown),
                     "first": idx[0] if idx else 0})
    order = {s: n for n, s in enumerate(SEVERITY_ORDER)}
    return sorted(rows, key=lambda r: (order.get(r["severity"], 9), r["first"]))


def unexplained_rows(found: Optional[dict], commands: list, shown: int = 6) -> list:
    return [(i, commands[i - 1]) for i in ((found or {}).get("unexplained_commands") or ())[:shown] if 0 < i <= len(commands)]


def technique_counts(detections: Optional[dict], top: int = 8) -> list:
    """Sessions per technique over the newest sessions, as bar rows ("T1105 Ingress Tool Transfer", sessions)."""
    names = (detections or {}).get("technique_names") or {}
    counts: dict = defaultdict(int)
    for item in (detections or {}).get("items") or ():
        for t in item.get("techniques") or ():
            counts[t] += 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top]
    examples = (detections or {}).get("technique_examples") or {}
    return [{"Technique": f"{t} {names.get(t, '')}".strip(), "Sessions": n,
             "examples": [{"session_id": e.get("session_id"), "n": e.get("n"), "text": e.get("text") or "",
                           "short": short_command(e.get("text") or "")} for e in examples.get(t) or ()]}
            for t, n in ranked]


def severe_sessions(detections: Optional[dict]) -> int:
    return sum(1 for i in (detections or {}).get("items") or () if i.get("highest_severity") in ("high", "critical"))
