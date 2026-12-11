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
