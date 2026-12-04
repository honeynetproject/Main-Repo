"""The ten pages: each handler reads the AI Core API through the client and returns the context of its template.

Standard library only (Flask is imported in ``dashboard/app.py``), so the page logic is testable without a web framework.
Handlers raise ``ApiError`` when AI Core cannot answer; the app turns that into a visible failure notice, never into an
empty result.
"""
from __future__ import annotations

import collections
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable

from dashboard import format as fmt
from dashboard.api_client import AiCoreClient

SID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")   # the API's own session id rule
RID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
STATUSES = ("all", "active", "closed", "contained", "timed_out")
LIMITS = {"sessions": 200, "reports": 200, "predictions": 500, "transitions": 1000, "recent_transitions": 100}
SAMPLE = 20           # sessions whose cdp.deception events are counted (the API has no cross-session aggregate; D-354)
SAMPLE_TTL_S = 30


class Ctx:
    """The client plus the one cache (the sampled deception events: up to 20 event requests, so at most one per 30 s)."""

    def __init__(self, client: AiCoreClient):
        self.client = client
        self._lock, self._sample = threading.Lock(), (0.0, None)

    def sampled_events(self) -> list:
        with self._lock:
            at, events = self._sample
            if events is None or time.monotonic() - at > SAMPLE_TTL_S:
                c = self.client
                events = [e for s in c.sessions("all", SAMPLE) for e in c.events(s["session_id"], 1000)]
                self._sample = (time.monotonic(), events)
            return events


@dataclass(frozen=True)
class Page:
    slug: str
    title: str
    section: str
    template: str
    handler: Callable
    intro: str = ""


def pick_session(q, sessions: list):
    """(ids to offer, the selected id). A session named in the link stays selectable even when it is not among the newest."""
    ids = [s["session_id"] for s in sessions]
    want = q.get("session", "")
    if SID_RE.match(want) and want not in ids:
        ids.insert(0, want)
    return ids, (want if want in ids else ids[0] if ids else None)


def health(x, q):
    status = x.client.status()
    return {"status": status, "agent": status.get("agent") or {}, "pipeline": status.get("pipeline") or {}}


def sessions(x, q):
    want = q.get("status") if q.get("status") in STATUSES else "all"
    items, predictions = x.client.sessions(want, LIMITS["sessions"]), x.client.predictions(1000)
    total = x.client.status().get("sessions_total") if want == "all" and len(items) >= LIMITS["sessions"] else None
    return {"statuses": STATUSES, "status_filter": want, "count": len(items), "rows": fmt.session_rows(items, predictions),
            "note": fmt.cap_note(len(items), LIMITS["sessions"], "sessions", total)}


def session_detail(x, q):
    ids, sid = pick_session(q, x.client.sessions("all", 200))
    if sid is None:
        return {"ids": ids, "sid": None}
    d = x.client.session(sid)
    decisions = d.get("decisions") or []
    return {"ids": ids, "sid": sid, "d": d, "keynum_value": d.get("command_count", 0),
            "facts_list": [("Session", sid, True), ("Source", d.get("source_ip") or "n/a", True),
                      ("Status", fmt.SESSION_TEXT.get(d["status"], d["status"]), False), ("Closure", d.get("closure_reason") or "open", False),
                      ("Started", fmt.clock(d.get("started_at")), False), ("Last event", fmt.clock(d.get("last_activity_at")), False),
                      ("Events", d.get("event_count", 0), False)],
            "containment": fmt.containment_rows([d["containment"]] if d.get("containment") else []),
            "predictions": fmt.prediction_rows([{**p, "session_id": sid} for p in d.get("predictions") or []]),
            "decisions": fmt.decision_rows(decisions),
            "components": fmt.component_rows([x_ for x_ in decisions if x_.get("reward_components")]),
            "report": d.get("report"), "commands": "\n".join(d.get("commands") or []) or "(none)"}


def ml_results(x, q):
    status, predictions = x.client.status(), x.client.predictions(LIMITS["predictions"])
    latest = fmt.latest_predictions(predictions)
    by_method = collections.Counter(p.get("method") for p in latest.values())
    return {"status": status, "classified": len(latest),
            "methods": [(fmt.METHOD_TEXT[m], by_method.get(m, 0)) for m in ("distilbert", "distilbert_with_rule_evidence", "rule_fallback", "none")],
            "labels": fmt.label_counts(predictions), "recent": fmt.prediction_rows(predictions[:100]),
            "note": fmt.cap_note(len(predictions), LIMITS["predictions"], "classifications")}


def rl_decisions(x, q):
    ids, sid = pick_session(q, x.client.sessions("all", 100))
    decisions = x.client.decisions(sid) if sid else []
    recent = x.client.agent_transitions(None, LIMITS["recent_transitions"])
    return {"ids": ids, "sid": sid, "count": len(decisions), "decisions": fmt.decision_rows(decisions),
            "latency": [{"Time": fmt.clock(d.get("decided_at")), **fmt.latency_texts(d)} for d in decisions],
            "transitions": fmt.component_rows(recent), "note": fmt.cap_note(len(recent), LIMITS["recent_transitions"], "closed transitions")}


def rl_agent(x, q):
    agent, learning = x.client.agent_status(), x.client.agent_learning(500)
    v, ck = agent.get("versions") or {}, agent.get("last_checkpoint")
    series = fmt.learning_series(learning)
    return {"updates": agent.get("updates", 0),
            "facts_list": [("Mode", agent.get("mode", "n/a"), False), ("Policy", agent.get("policy", "n/a"), False),
                      ("Learning", "yes" if agent.get("learning") else "no", False), ("Epsilon", f"{agent.get('epsilon', 0):.2f}", False),
                      ("States reached", agent.get("states_reached", 0), False), ("Active episodes", agent.get("active_episodes", 0), False),
                      ("Submission queue depth", agent.get("queue_depth", 0), False),
                      ("Controller health", "ok" if agent.get("controller_health_ok") else "unreachable", False),
                      ("Controller policy", fmt.policy_text(agent.get("controller_policy")), True),
                      ("State, reward, actions", " / ".join(str(v.get(k, "?")) for k in ("state", "reward", "actions")), True),
                      ("Q-table loaded SHA-256", agent.get("qtable_loaded_sha256") or "n/a", True),
                      ("Q-table payload SHA-256", agent.get("qtable_payload_sha256") or "n/a", True),
                      ("Reward config SHA-256", agent.get("config_sha256") or "n/a", True),
                      ("Agent config SHA-256", agent.get("agent_config_sha256") or "n/a", True)],
            "counters": [{"Counter": k, "Value": n} for k, n in sorted((agent.get("counters") or {}).items())],
            "checkpoint": [{"Reason": ck["reason"], "Updates": ck["updates"], "States": ck["states"], "Episodes": ck["episodes"],
                            "Written": fmt.clock(ck["created_at"]), "Payload SHA-256": ck["payload_sha256"][:16] + "..."}] if ck else [],
            "series": [{"name": "Per episode", "values": [s["reward"] for s in series]},
                       {"name": "Rolling mean (20)", "values": [s["rolling"] for s in series], "key": True}] if series else [],
            "actions": fmt.executed_action_rows(learning)}


def deception(x, q):
    ids, sid = pick_session(q, x.client.sessions("all", 100))
    transitions = x.client.agent_transitions(None, LIMITS["transitions"])
    effects = fmt.profile_effects(transitions)
    return {"ids": ids, "sid": sid, "effects": effects, "note": fmt.cap_note(len(transitions), LIMITS["transitions"], "closed transitions"), "applied": sum(r["Applied"] for r in effects), "sample": SAMPLE,
            "session_events": fmt.deception_event_rows(x.client.events(sid, 1000) if sid else []),
            "sample_events": fmt.deception_event_rows(x.sampled_events())}


def containment(x, q):
    items = x.client.containments()
    return {"enforced": sum(1 for i in items if i.get("mode") == "enforce"), "rows": fmt.containment_rows(items)}


def reports(x, q):
    items = x.client.reports(LIMITS["reports"])
    want = q.get("report", "")
    row = next((r for r in items if r["report_id"] == want), items[0] if items else None)
    return {"count": len(items), "rows": fmt.report_rows(items), "ids": [r["report_id"] for r in items], "report": row,
            "note": fmt.cap_note(len(items), LIMITS["reports"], "reports")}


def experiments(x, q):
    learning = x.client.agent_learning(500)
    totals = learning.get("totals") or {}
    return {"episodes": totals.get("episodes", 0), "transitions": totals.get("transitions", 0),
            "reward_total": f"{totals.get('reward_total', 0):.2f}", "actions": fmt.executed_action_rows(learning)}


PAGES = (
    Page("platform-health", "Platform Health", "Observe", "health.html", health),
    Page("live-sessions", "Live Sessions", "Observe", "sessions.html", sessions,
         "Newest activity first. Open a session for its classification, decisions and commands."),
    Page("session-detail", "Session Detail", "Observe", "session_detail.html", session_detail),
    Page("ml-intent-results", "ML Intent Results", "Observe", "ml_results.html", ml_results),
    Page("rl-decisions", "RL Decisions", "Agent", "rl_decisions.html", rl_decisions,
         "State features are cdp-adaptive-state-v1: stage / tempo / last reaction / engaged / profile family / risk."),
    Page("rl-agent", "RL Agent", "Agent", "rl_agent.html", rl_agent,
         "A learning curve is a measurement of this lab run only. It says nothing about real attackers."),
    Page("deception-effects", "Deception Effects", "Agent", "deception.html", deception,
         "Per-profile figures count reward windows, not events. Event counts need the events themselves (below)."),
    Page("containment", "Containment", "Response", "containment.html", containment,
         "The block and the disconnect are separate results. A failed block is a failure even when the disconnect worked."),
    Page("reports", "Reports", "Response", "reports.html", reports),
    Page("experiment-metrics", "Experiment Metrics", "Experiments", "experiments.html", experiments),
)
SECTIONS = tuple(dict.fromkeys(p.section for p in PAGES))
