"""The dashboard's screens (D-400, D-432, D-434): Overview, Sessions, one Session, Statistics, Techniques, Agent, and
How to read this. The Admin page (D-430) is served by ``dashboard/app.py``: it reads no AI Core data.

Each handler reads the AI Core API through the client and returns the context of its template. Standard library only
(Flask is imported in ``dashboard/app.py``), so the page logic is testable without a web framework. Handlers raise
``ApiError`` when AI Core cannot answer; the app turns that into a visible failure notice, never into an empty result.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from dashboard import attack, filters, format as fmt, stats
from dashboard.api_client import AiCoreClient, ApiError

SID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")   # the API's own session id rule
RID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
STATUSES = (("all", "All"), ("active", "Active"), ("closed", "Closed"), ("contained", "Contained"), ("timed_out", "Timed out"))
LIMITS = {"sessions": 200, "predictions": 500, "transitions": 1000, "events": 1000}
WINDOW = stats.WINDOW            # filters, Statistics and Techniques read the newest sessions the API returns at most
SHOWN = 200                      # rows of one filtered list


class Ctx:
    """The client and the clock. In mock mode "now" is the newest recorded activity, so the last-24-hours views show the
    recorded [SIM] data instead of an empty day."""

    def __init__(self, client: AiCoreClient, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.client, self._now = client, now

    def now(self, sessions: list) -> datetime:
        if self.client.mock:
            stamps = [t for t in (fmt.parse_time(s.get("last_activity_at")) for s in sessions) if t]
            if stamps:
                return max(stamps)
        return self._now()


@dataclass(frozen=True)
class Page:
    endpoint: str
    title: str
    rule: str
    template: str
    handler: Callable
    nav: str
    live: bool = True
    refresh: Optional[int] = None    # seconds between live refreshes when it differs from the default (2 to 5)


TRIGGER_TEXT = {"T-PF": "port forwarding attempted", "T-CF": "connection flood", "T-CMD": "command flood",
                "T-BL": "source on the operator blocklist"}
BLOCK_CAUSE_TEXT = {"executor_unreachable": "the firewall executor did not answer",
                    "executor_bad_reply": "the firewall executor gave an unreadable answer",
                    "backend_error": "the firewall rule could not be written", "protected_address": "the address is protected",
                    "outside_attacker_networks": "the address is outside the attacker network",
                    "block_limit_reached": "the executor holds its maximum number of blocks", "invalid_ip": "the address is not valid",
                    "state_unreadable": "the executor's saved blocks could not be read",
                    "block_not_verified": "the block could not be verified"}
ALERTS_SHOWN = 5
NEW_HOURS = 24


def alerts(status: dict, containments: list, now) -> dict:
    """The overview's Alerts card (D-437): live problems first, then every Safety Guard record whose block failed,
    newest first (the newest ``ALERTS_SHOWN``). A record is history: it stays in the card until a newer one pushes it
    out, and it is marked new for ``NEW_HOURS`` hours. Normal operation gives no item."""
    live = []
    if status.get("controller_status") == "unreachable":
        live.append({"kind": "live", "title": "Controller not answering",
                     "text": "No agent decision can be applied to the honeypot until it answers again.", "when": "now"})
    if (status.get("agent") or {}).get("queue_depth", 0) > 10:
        live.append({"kind": "live", "title": "Decisions waiting",
                     "text": "Decisions are waiting in the submission queue.", "when": "now"})
    failed = sorted((c for c in containments if c.get("block_status") == "failed"),
                    key=lambda c: c.get("created_at") or "", reverse=True)
    records = []
    for c in failed[:ALERTS_SHOWN]:
        detail = c.get("detail_json") if isinstance(c.get("detail_json"), dict) else {}
        code = (detail.get("block") or {}).get("code")
        at = fmt.parse_time(c.get("created_at"))
        records.append({
            "kind": "record", "title": "Block failed",
            "text": f"Blocking the source {c.get('source_ip')} failed"
                    + (f": {BLOCK_CAUSE_TEXT.get(code, str(code).replace('_', ' '))}" if code else "") + ". "
                    + fmt.DISCONNECT_TEXT.get(c.get("disconnect_status"), "Disconnect " + str(c.get("disconnect_status"))) + ".",
            "why": detail.get("reason") or TRIGGER_TEXT.get(c.get("trigger_id"), c.get("trigger_id") or ""),
            "source": c.get("source_ip"), "session_id": c.get("session_id"),
            "when": f"{fmt.when_text(c.get('created_at'))} UTC" if at else "time not recorded",
            "new": bool(at and now and (now - at).total_seconds() < NEW_HOURS * 3600)})
    return {"items": live + records, "count": len(live) + len(failed), "older": max(0, len(failed) - ALERTS_SHOWN),
            "failed_blocks": len(failed)}


ACT_MODES = ("act-frozen", "act-learn")


def _detections(c: AiCoreClient, limit: int) -> Optional[dict]:
    """``/api/v1/detections``, or None from an AI Core built before D-425 (it has no such route)."""
    try:
        return c.detections(limit)
    except ApiError as e:
        if e.status != 404:
            raise                                           # unreachable or failing: the page says so, as everywhere
        return None


def span_text(rows: list) -> str:
    """The guide words of a session list: the first and the last start time in view."""
    stamps = sorted(t for t in (fmt.parse_time(r.get("started_at")) for r in rows) if t)
    if not stamps:
        return ""
    first, last = fmt.when_text(stamps[0].isoformat()), fmt.when_text(stamps[-1].isoformat())
    if first == last:
        return f"{first} UTC"
    if stamps[0].date() == stamps[-1].date():
        return f"{first} to {stamps[-1].strftime('%H:%M')} UTC"
    return f"{first} to {last} UTC"


def stations(status: dict, mode: str, policy: str, sessions_24h, failed_blocks: int) -> list:
    """The Signal Line (D-406): the platform's path, honeypot to classifier to agent to controller, and the Safety Guard,
    which watches the honeypot on its own (nothing flows to it from the controller). ``kind`` is the ring: live, degraded,
    idle, off or alert; ``flow`` says whether anything reaches the station from the one before it."""
    core_ok = status.get("ai_core_status", "ok") == "ok"
    cls = status.get("classifier_mode")
    ctl = status.get("controller_status")
    acting = mode in ACT_MODES
    out = [{"name": "Honeypot", "state": "Recording", "kind": "live", "flow": None, "key": sessions_24h,
            "fact": "Sessions in the last 24 hours" + (f"; {status['active_sessions']} active now" if status.get("active_sessions") else "")},
           {"name": "Classifier", "state": fmt.plain(fmt.CLASSIFIER_TEXT, cls), "flow": core_ok,
            "kind": "degraded" if cls == "rule_fallback" else "off" if cls in ("not_started", "unavailable", None) else "live",
            "fact": "Fewer labels (never Impact, Other or Harmless) and no probabilities." if cls == "rule_fallback"
            else "Labels come from the trained model."},
           {"name": "Agent", "state": fmt.plain(fmt.MODE_SHORT, mode), "flow": core_ok and mode != "off",
            "kind": "off" if mode == "off" else "live",
            "fact": f"{fmt.mode_help(mode).capitalize()}. Policy: {fmt.plain(fmt.POLICY_TEXT, policy).lower()}."},
           {"name": "Controller", "flow": acting and ctl == "ok",
            "state": "Answering" if ctl == "ok" else fmt.plain({"unreachable": "Not answering", "not_configured": "Not configured"}, ctl),
            "kind": ("live" if acting else "idle") if ctl == "ok" else "alert" if ctl == "unreachable" else "off",
            "fact": "Applies the agent's decisions to the honeypot." + ("" if acting or ctl != "ok" else
                                                                         " Nothing reaches it while the agent only observes.")},
           {"name": "Safety Guard", "state": f"{status.get('contained_sessions', 0)} contained", "flow": None, "separate": True,
            "kind": "alert" if failed_blocks else "live",
            "fact": "Sessions it blocked or disconnected. It watches the honeypot on its own."
            + (f" {failed_blocks} block{'s' if failed_blocks != 1 else ''} failed." if failed_blocks else "")}]
    return out


def overview(x: Ctx, args, **_) -> dict:
    c = x.client
    status, sessions = c.status(), c.sessions("all", LIMITS["sessions"])
    predictions, containments = c.predictions(LIMITS["predictions"]), c.containments()
    now = x.now(sessions)
    hourly = fmt.hourly_counts(sessions, now)
    last24 = sum(n for _, n in hourly)
    oldest = fmt.parse_time(sessions[-1].get("started_at")) if sessions else None
    capped = len(sessions) >= LIMITS["sessions"] and oldest is not None and (now - oldest).total_seconds() < 86400
    agent = status.get("agent") or {}
    mode, policy = agent.get("mode") or status.get("orchestrator_mode", "off"), agent.get("policy", "agent")
    labels = fmt.label_counts(predictions)
    sessions_24h = f"{last24}+" if capped else last24
    found = _detections(c, LIMITS["sessions"])             # D-426
    meta = attack.technique_meta(found)
    techniques = []
    for t in fmt.technique_counts(found):                  # D-434: each technique with its tactic and severity
        m = meta.get(t["Technique"].split(" ", 1)[0]) or {}
        techniques.append({**t, "tactic": ", ".join(m.get("tactics") or ()), "severity": m.get("severity"),
                           "kind": attack.SEVERITY_KIND.get(m.get("severity"), "neutral")})
    return {
        "alerts": alerts(status, containments, now),
        "sessions_24h": sessions_24h,
        "stations": stations(status, mode, policy, sessions_24h,
                             sum(1 for c_ in containments if c_.get("block_status") == "failed")),
        "hourly": hourly,
        "intents": [{"Label": r["Label"], "Sessions": r["Sessions"]} for r in labels],
        "recent": fmt.session_list(sessions[:8], predictions),
        "recent_span": span_text(sessions[:8]),
        "total_sessions": status.get("sessions_total"),
        "techniques": techniques, "detections_available": found is not None,
        "techniques_top": max((t["Sessions"] for t in techniques), default=0) or 1,
        "severe_sessions": fmt.severe_sessions(found), "detections_scanned": len((found or {}).get("items") or ()),
        "detection_version": (found or {}).get("version"),
    }


def sessions(x: Ctx, args, **_) -> dict:
    keys = [k for k, _ in STATUSES]
    want = args.get("status") if args.get("status") in keys else "all"
    f = filters.parse(args)
    limit = WINDOW if f.active else LIMITS["sessions"]
    items, predictions = x.client.sessions(want, limit), x.client.predictions(1000)
    found = _detections(x.client, limit)
    rule_labels = {i["session_id"]: i.get("labels") or [] for i in (found or {}).get("items") or ()}
    techniques = {i["session_id"]: i.get("techniques") or [] for i in (found or {}).get("items") or ()}
    model_labels = {sid: p.get("predicted_labels") or [] for sid, p in fmt.latest_predictions(predictions).items()}
    matched = filters.apply(items, f, model_labels, rule_labels, techniques) if f.active else items
    rows = fmt.session_list(matched[:SHOWN] if f.active else matched, predictions)
    for r in rows:                                          # D-431: the rules' labels that the model did not give
        extra = [label for label in rule_labels.get(r["id"]) or () if label not in (model_labels.get(r["id"]) or ())]
        r["rules_only"] = ", ".join(extra)
    total = x.client.status().get("sessions_total") if want == "all" and len(items) >= limit else None
    notes = list(f.problems)
    if f.active:
        known = sum(1 for s in items if s.get("session_id") in model_labels)
        notes.append(f"The filters searched the newest {len(items):,} sessions" + (f" of {total:,}" if total else "")
                     + f" (the most the API returns at once); {len(matched):,} match"
                     + (f", the newest {SHOWN} are listed" if len(matched) > SHOWN else "") + ".")
        if f.type:
            notes.append(f"Attack type matches a label of the newest classification or of the technique rules. The model's "
                         f"labels are known for {known:,} of the searched sessions (the newest 1,000 classifications); for "
                         "the others only the technique rules' labels are used.")
        if f.technique and found is None:
            notes.append("The technique filter needs the updated AI Core (D-425), so no session matches it.")
    elif cap := fmt.cap_note(len(items), LIMITS["sessions"], "sessions", total):
        notes.append(cap)
    return {"statuses": STATUSES, "status_filter": want, "rows": rows, "span": span_text(matched),
            "filters": f, "filter_args": f.args(), "chips": filters.chips(f), "labels": filters.LABELS,
            "unclassified": filters.UNCLASSIFIED, "durations": [(k, t) for k, t, *_ in filters.DURATIONS],
            "matched_n": len(matched), "searched_n": len(items), "notes": notes, "note": ""}


def session(x: Ctx, args, sid: str = "", **_) -> dict:
    if not SID_RE.match(sid):
        return {"missing": True}
    c = x.client
    d = c.session(sid)
    events = c.events(sid, LIMITS["events"])
    decisions = d.get("decisions") or []
    pred = (d.get("predictions") or [{}])[-1]
    labels, method = pred.get("predicted_labels") or [], pred.get("method")
    start = fmt.parse_time(d.get("started_at"))
    end = fmt.parse_time(d.get("ended_at") or d.get("last_activity_at"))
    rel = lambda v: None if (start is None or fmt.parse_time(v) is None) else (fmt.parse_time(v) - start).total_seconds()  # noqa: E731
    commands = [(rel(e["timestamp_utc"]), (e.get("raw_event") or {}).get("input", ""))
                for e in events if e.get("source_event_type") == "cowrie.command.input"
                and ((e.get("raw_event") or {}).get("input") or "").strip()]   # an empty Enter is not a command (D-428)
    band = lambda code: (fmt.plain(fmt.PROFILE_TEXT, code), code != "PROFILE_A")   # noqa: E731  PROFILE_A = stock Cowrie
    profiles = [(rel(e["timestamp_utc"]), *band((e.get("raw_event") or {}).get("profile")))
                for e in events if e.get("source_event_type") == "cdp.deception.profile_applied"]
    first = next((e for e in events if e.get("source_event_type") == "cdp.deception.profile_applied"), None)
    if first and (first.get("raw_event") or {}).get("previous_profile"):
        profiles.insert(0, (0.0, *band(first["raw_event"]["previous_profile"])))
    containment = d.get("containment")
    deceptions = [e for e in events if (e.get("source_event_type") or "").startswith("cdp.deception.")]
    return {
        "sid": sid, "d": d,
        "heading": f"Session from {d.get('source_ip') or 'an unknown address'}",
        "subtitle": f"{fmt.when_text(d.get('started_at'))} UTC, {fmt.duration_text(fmt.seconds_between(d.get('started_at'), d.get('ended_at') or d.get('last_activity_at')))}, {fmt.session_status_text(d).lower()}",
        "summary": fmt.session_summary(d, labels, method, pred.get("rule_labels")),
        "commands_n": d.get("command_count", 0),
        "facts_row": [("Fallback rule labels" if method == fmt.FALLBACK_METHOD else "Model labels", fmt.intent_text(labels)), ("Classifier", fmt.hybrid_text(method)),
                      ("Agent decisions", str(len(decisions))),
                      ("Deception changes", str(sum(1 for x_ in decisions if x_.get("status") == "applied" and x_.get("selected_action"))))],
        "tl": {"start": 0.0, "end": None if start is None or end is None else (end - start).total_seconds(),
                     "commands": [(t, text) for t, text in commands if t is not None],
                     "decisions": fmt.decision_marks(decisions, rel),
                     "profiles": [p for p in profiles if p[0] is not None],
                     "contained_at": rel(containment.get("created_at")) if containment else None,
                     "start_clock": f"{fmt.when_text(d.get('started_at'))} UTC",
                     "observing": bool(decisions) and all(x_.get("mode") == "shadow" for x_ in decisions)},
        "story": [{**i, "time": fmt.time_text(i["at"])} for i in fmt.session_story(events, decisions, d.get("predictions"))],
        "steps": fmt.classification_steps(d.get("predictions")),
        "steps_have_rules": any("rule_labels" in p_ for p_ in d.get("predictions") or ()),
        "labels": labels, "harmless": "Harmless" in labels, "fallback": method == "rule_fallback",
        "containment": containment and {"block": fmt.BLOCK_TEXT.get(containment.get("block_status"), containment.get("block_status")),
                                        "block_failed": containment.get("block_status") == "failed",
                                        "disconnect": fmt.DISCONNECT_TEXT.get(containment.get("disconnect_status"), containment.get("disconnect_status")),
                                        "trigger": containment.get("trigger_id"), "rows": fmt.containment_rows([containment])},
        "report": d.get("report"),
        "deception_n": len(deceptions),
        "decision_rows": fmt.decision_rows(decisions),
        "component_rows": fmt.component_rows([x_ for x_ in decisions if x_.get("reward_components")]),
        "prediction_rows": fmt.prediction_rows([{**p, "session_id": sid} for p in d.get("predictions") or []]),
        # D-426: the technique detection layer and the fused intent (absent from an AI Core built before D-425)
        "detections_available": "detections" in d,
        "intent": fmt.intent_rows(d.get("intent"), method),
        "techniques": fmt.technique_rows(d.get("detections"), d.get("commands") or []),
        "technique_groups": attack.session_groups(fmt.technique_rows(d.get("detections"), d.get("commands") or [])),
        "unexplained": fmt.unexplained_rows(d.get("detections"), d.get("commands") or []),
        "unexplained_n": len((d.get("detections") or {}).get("unexplained_commands") or ()),
        "detection_version": (d.get("detections") or {}).get("version"),
    }


def statistics(x: Ctx, args, **_) -> dict:
    c = x.client
    status, sessions = c.status(), c.sessions("all", WINDOW)
    predictions, found = c.predictions(1000), _detections(c, WINDOW)
    out = stats.build(sessions, predictions, found, x.now(sessions), status.get("sessions_total"))
    return {**out, "subtitle": out["span"]}


def techniques(x: Ctx, args, **_) -> dict:
    c = x.client
    found = _detections(c, WINDOW)
    if found is None:
        return {"available": False}
    m = attack.matrix(found, c.sessions("all", WINDOW))
    return {"available": True, "m": m, "sky": attack.skyline(m), "version": found.get("version"),
            "figures": [("Techniques seen", str(m["technique_count"])), ("Tactics", str(m["tactic_count"])),
                        ("Sessions with a finding", stats.share(m["sessions_found"], m["sessions_scanned"])),
                        ("High or critical", stats.share(m["severe_sessions"], m["sessions_scanned"]))],
            "subtitle": f"The newest {m['sessions_scanned']:,} sessions, grouped by MITRE ATT&CK tactic"}


def agent(x: Ctx, args, **_) -> dict:
    c = x.client
    a, learning, transitions = c.agent_status(), c.agent_learning(500), c.agent_transitions(None, LIMITS["transitions"])
    mode, policy = a.get("mode", "off"), a.get("policy", "agent")
    effects = []
    for r in fmt.profile_effects(transitions):
        action = int(r["Executed action"].split(" ", 1)[0])
        effects.append({"Deception": fmt.ACTION_TEXT[action], "What it does": fmt.ACTION_HELP[action], "Applied": r["Applied"],
                        "Engagement followed": f"{r['Windows with engagement']} of {r['Windows']} ({r['Engagement share']})",
                        "Inconsistency noticed": r["Windows with inconsistency"], "Mean reward": r["Mean reward"]})
    series = fmt.learning_series(learning)
    v, ck = a.get("versions") or {}, a.get("last_checkpoint")
    return {
        "mode_short": fmt.plain(fmt.MODE_SHORT, mode), "mode_text": fmt.plain(fmt.MODE_TEXT, mode),
        "policy_text": fmt.plain(fmt.POLICY_TEXT, policy), "learning": bool(a.get("learning")),
        "epsilon": f"{100 * a.get('epsilon', 0):.0f} %", "decisions_total": a.get("decisions_total", 0),
        "controller_ok": bool(a.get("controller_health_ok")),
        "effects": effects, "effects_note": fmt.cap_note(len(transitions), LIMITS["transitions"], "closed transitions"),
        "actions": [{"Deception": fmt.ACTION_TEXT[int(k)], "Times": n} for k, n in
                    sorted(((learning.get("totals") or {}).get("executed_actions") or {}).items(), key=lambda kv: int(kv[0]))],
        "series": [{"name": "Per session", "values": [s["reward"] for s in series]},
                   {"name": "Rolling mean (20)", "values": [s["rolling"] for s in series], "key": True}] if series else [],
        "episodes": (learning.get("totals") or {}).get("episodes", 0),
        "technical": [("Mode code", mode, True), ("Policy code", policy, True), ("Updates", a.get("updates", 0), False),
                      ("States reached", a.get("states_reached", 0), False), ("Submission queue", a.get("queue_depth", 0), False),
                      ("Controller policy", fmt.policy_text(a.get("controller_policy")), True),
                      ("State, reward, actions", " / ".join(str(v.get(k, "?")) for k in ("state", "reward", "actions")), True),
                      ("Q-table loaded SHA-256", a.get("qtable_loaded_sha256") or "n/a", True),
                      ("Q-table payload SHA-256", a.get("qtable_payload_sha256") or "n/a", True),
                      ("Reward config SHA-256", a.get("config_sha256") or "n/a", True),
                      ("Agent config SHA-256", a.get("agent_config_sha256") or "n/a", True)],
        "counters": [{"Counter": k, "Value": n} for k, n in sorted((a.get("counters") or {}).items())],
        "checkpoint": [{"Reason": ck["reason"], "Updates": ck["updates"], "States": ck["states"], "Episodes": ck["episodes"],
                        "Written": fmt.clock(ck["created_at"]), "Payload SHA-256": ck["payload_sha256"][:16] + "..."}] if ck else [],
        "transitions": fmt.component_rows(transitions[:50]),
    }


def guide(x: Ctx, args, **_) -> dict:
    return {"actions": [(fmt.ACTION_TEXT[i], fmt.ACTION_HELP[i]) for i in range(9)],
            "modes": [(fmt.MODE_SHORT[k], fmt.MODE_TEXT[k].split(": ", 1)[1]) for k in ("off", "shadow", "act-frozen", "act-learn")],
            "events": sorted(fmt.EVENT_TEXT.values())}


PAGES = (
    Page("overview", "Overview", "/", "overview.html", overview, "overview"),
    Page("sessions", "Sessions", "/sessions", "sessions.html", sessions, "sessions"),
    Page("session", "Session", "/sessions/<sid>", "session.html", session, "sessions"),
    Page("statistics", "Statistics", "/statistics", "statistics.html", statistics, "statistics", refresh=5),
    Page("techniques", "Techniques", "/techniques", "techniques.html", techniques, "techniques", refresh=5),
    Page("agent", "Agent", "/agent", "agent.html", agent, "agent"),
    Page("guide", "How to read this", "/guide", "guide.html", guide, "guide", live=False),
)
NAV = (("overview", "Overview"), ("sessions", "Sessions"), ("statistics", "Statistics"), ("techniques", "Techniques"),
       ("agent", "Agent"), ("guide", "How to read this"), ("admin", "Admin"))
# The ten Phase 16 addresses keep working (bookmarks, owner guides): each redirects to the screen that now holds its content.
OLD = {"platform-health": "overview", "ml-intent-results": "overview", "live-sessions": "sessions", "containment": "sessions",
       "reports": "sessions", "session-detail": "session", "rl-decisions": "session", "rl-agent": "agent",
       "deception-effects": "agent", "experiment-metrics": "agent"}
