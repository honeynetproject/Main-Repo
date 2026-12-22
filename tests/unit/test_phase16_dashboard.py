"""Phase 16: the dashboard's Streamlit-free logic and its design guards. Runs in both project venvs (no Streamlit needed)."""
import json
import re
import socket
from pathlib import Path

import pytest

from ai_core.adaptive import actions as v2_actions, state as v2_state
from dashboard import format as fmt, tokens
from dashboard.api_client import AiCoreClient, ApiError
from dashboard.tools import compare_session as compare
from tests import phase16_helpers as helpers

ROOT = Path(__file__).resolve().parents[2]
DASH = ROOT / "dashboard"
TEXT_SUFFIXES = {".py", ".toml", ".css", ".js", ".md", ".txt", ".html", ".svg", ".yaml", ".yml", ".json"}


def dashboard_files(*, skip=()):
    return [p for p in sorted(DASH.rglob("*")) if p.is_file() and p.suffix in TEXT_SUFFIXES and "__pycache__" not in p.parts
            and p.relative_to(DASH).as_posix() not in skip]


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    ctx = helpers.seed(tmp_path_factory.mktemp("p16"))
    with helpers.serve(ctx) as url:
        yield url, ctx.database_path


@pytest.fixture(scope="module")
def api(lab):
    return lab[0]


# ---- design tokens ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_token_pairs_meet_wcag_aa(mode):
    t = tokens.MODES[mode]
    for ground in ("bg", "surface"):
        assert tokens.contrast(t["text"], t[ground]) >= 7                    # body text, well above AA
        assert tokens.contrast(t["accent"], t[ground]) >= 4.5                # key number and selection mark as text
    assert tokens.contrast(t["on_accent"], t["accent"]) >= 4.5               # primary button label
    assert tokens.contrast(t["on_blood"], t["blood"]) >= 4.5                 # D-407: text on red fills (buttons, bands, badges)
    assert tokens.contrast(t["muted"], t["surface"]) >= 4.5 and tokens.contrast(t["text"], t["sidebar"]) >= 7
    for word, ground in (("accent", "tint"), ("ok", "ok_tint"), ("warn", "warn_tint")):
        assert tokens.contrast(t[word], t[ground]) >= 4.5                    # D-407: status badge words on their tints
    for series in ("chart_1", "chart_2", "chart_3"):
        assert tokens.contrast(t[series], t["surface"]) >= 3                 # graphical objects
    assert tokens.contrast(t["chart_1"], t["chart_2"]) >= 1.3 and tokens.contrast(t["chart_2"], t["chart_3"]) >= 1.3


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_depth_is_one_surface_step_and_a_hairline(mode):
    t = tokens.MODES[mode]
    assert 0.06 <= tokens.BORDER_ALPHA <= 0.10
    assert 1.0 < tokens.contrast(t["surface"], t["bg"]) < 1.3                # one step apart, not a box on a ground
    assert tokens.contrast(tokens.border(mode), t["surface"]) < 1.3          # a hairline, not a rule
    assert (tokens.LIGHT["surface"] > tokens.LIGHT["bg"]) and (tokens.DARK["surface"] > tokens.DARK["bg"])   # lighter step


def test_the_two_modes_are_designs_of_their_own():
    assert tokens.LIGHT["bg"] != tokens.DARK["bg"] and tokens.LIGHT["accent"] != tokens.DARK["accent"]
    assert tokens.contrast(tokens.LIGHT["bg"], tokens.DARK["bg"]) > 10
    assert set(tokens.LIGHT) == set(tokens.DARK)


def test_no_streamlit_remains_in_the_dashboard_directory():
    assert not [p.relative_to(ROOT) for p in dashboard_files(skip=("mock/fixtures.json",)) if "streamlit" in p.read_text("utf-8").lower()]
    assert not (DASH / ".streamlit").exists() and not (DASH / "ui.py").exists() and not (DASH / "views").exists()


def test_the_theme_stylesheet_carries_both_modes_and_follows_the_system():
    css = tokens.css()
    assert ':root[data-theme="dark"]' in css and ':root[data-theme="light"]' in css and "prefers-color-scheme:dark" in css
    assert all(v in css for v in list(tokens.LIGHT.values()) + list(tokens.DARK.values()))
    assert f"{round(tokens.BORDER_ALPHA * 100)}%" in css                       # the hairline is the text colour at 6-10 %


COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|rgba|hsl|hsla|hwb|lab|lch|oklab|oklch)\(|"
                    r"\b(?:color|background(?:-color)?|border(?:-[a-z]+)*|fill|stroke|outline(?:-color)?)\s*:\s*"
                    r"(?!var\(|none|transparent|inherit|currentColor|unset|initial|solid|dashed|dotted|double|hidden|collapse|separate|0\b|\d)[a-zA-Z]+\s*[;}\"']")


def test_no_colour_literal_outside_the_token_block():
    hits = []
    for p in dashboard_files(skip=("tokens.py", ".streamlit/config.toml", "mock/fixtures.json")):
        for n, text in enumerate(p.read_text("utf-8").splitlines(), 1):
            if COLOUR.search(text):
                hits.append(f"{p.relative_to(ROOT)}:{n}: {text.strip()[:90]}")
    assert not hits, "\n".join(hits)


EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿⌀-⏿ℹ‼⁉‍️⃣]")


def test_no_emoji_codepoint_in_the_dashboard_directory():
    hits = [f"{p.relative_to(ROOT)}:{n}" for p in dashboard_files() for n, text in enumerate(p.read_text("utf-8").splitlines(), 1)
            if EMOJI.search(text)]
    assert not hits, hits


# ---- read-only, no inference -----------------------------------------------------------------------------------
def test_dashboard_code_is_read_only_and_runs_no_model():
    for p in dashboard_files(skip=("mock/fixtures.json",)):
        if p.suffix != ".py":
            continue
        src = p.read_text("utf-8")
        assert not re.search(r"""method\s*=\s*["'](?:POST|PUT|PATCH|DELETE)""", src), p
        assert not re.search(r"^\s*(?:import|from)\s+(?:torch|transformers|numpy|sklearn|ai_core|controller|safety_guard)\b", src, re.M), p
        assert not re.search(r"\b(?:subprocess|os\.system|docker|iptables|socket)\b", re.sub(r"#.*|\"\"\"[\s\S]*?\"\"\"", "", src)), p


def test_client_has_only_get_calls():
    src = (DASH / "api_client.py").read_text("utf-8")
    assert src.count("urllib.request.Request(") == 1 and 'method="GET"' in src


# ---- the tables that must agree with the code they mirror -----------------------------------------------------
def test_action_names_and_components_match_the_agents_registry():
    assert fmt.ACTION_CODES == {a.action_id: a.code for a in v2_actions.ACTIONS}
    from ai_core.adaptive.reward import COMPONENTS
    assert fmt.COMPONENTS == tuple(COMPONENTS)
    assert fmt.FEATURES == tuple(name for name, _ in v2_state.FEATURES)


# ---- formatting rules ----------------------------------------------------------------------------------------------
def test_accepted_is_never_shown_as_applied():
    rows = fmt.decision_rows([{"selected_action": 3, "status": "accepted", "executed_action": None, "submitted": 1, "mode": "act-learn"},
                              {"selected_action": 3, "status": "applied", "executed_action": 3, "mode": "act-learn", "reward": 1.5},
                              {"selected_action": 3, "status": "not_submitted", "executed_action": 0, "mode": "shadow"}])
    assert [r["Controller"] for r in rows] == ["Accepted, not yet confirmed applied", "Applied (read-back confirmed)",
                                               "Not submitted: " + fmt.SHADOW_NOT_SENT]
    assert rows[0]["Executed"] == "pending (no final result yet)" and rows[2]["Executed"] == "0 NO_OP (shadow: not sent)"
    assert "applied" not in rows[0]["Controller"].replace("not yet confirmed applied", "").lower()


def test_only_a_shadow_choice_of_a_real_action_says_it_was_never_sent():
    """2026-12-11: the owner read a shadow row as 'the controller ignored the agent'. No-op is never sent in any mode,
    and an act-mode decision is never labelled shadow."""
    rows = fmt.decision_rows([{"selected_action": 0, "status": "not_submitted", "executed_action": 0, "mode": "shadow"},
                              {"selected_action": 0, "status": "not_submitted", "executed_action": 0, "mode": "act-frozen"},
                              {"selected_action": 5, "status": "applied", "executed_action": 5, "mode": "act-frozen"},
                              {"selected_action": 5, "status": "not_submitted", "executed_action": 0, "mode": "shadow"}])
    assert [r["Controller"] for r in rows[:3]] == ["Not submitted", "Not submitted", "Applied (read-back confirmed)"]
    assert [r["Executed"] for r in rows[:3]] == ["0 NO_OP", "0 NO_OP", "5 PROFILE_D_DECOY_RICH"]
    assert "never sends it" in rows[3]["Controller"] and rows[3]["Controller"].startswith("Not submitted")
    assert "shadow" not in rows[2]["Controller"]


def test_reward_text_per_mode():
    assert fmt.reward_text({"mode": "shadow"}) == "no reward: shadow"
    assert fmt.reward_text({"mode": "act-frozen", "reward": None}).startswith("no reward")
    assert fmt.reward_text({"mode": "act-learn", "reward": None}) == "pending (transition open)"
    assert fmt.reward_text({"mode": "act-learn", "reward": -0.25}) == "-0.25"


def test_block_and_disconnect_are_independent_and_a_failed_block_is_a_failure():
    rows = fmt.containment_rows([{"session_id": "s", "block_status": "failed", "disconnect_status": "verified", "verified": 0,
                                  "detail_json": {"block": {"code": "executor_unreachable", "detail": "no answer"}}}])
    assert rows[0]["Block"] == "Block failed" and rows[0]["Disconnect"] == "Disconnect verified" and rows[0]["Verified"] == "no"
    assert rows[0]["Detail"] == "executor_unreachable no answer"
    assert fmt.is_failure("failed") and not fmt.is_failure("verified")


def test_harmless_is_explained_as_a_label_not_as_benign():
    assert "does not mean benign" in fmt.HARMLESS_NOTE and "often appears together with attack labels" in fmt.HARMLESS_NOTE


def test_session_rows_join_the_latest_prediction():
    rows = fmt.session_rows([{"session_id": "s1", "status": "active", "source_ip": "10.0.0.1", "started_at": "2026-12-01T10:00:00.000000Z",
                              "last_activity_at": "2026-12-01T10:01:30.000000Z", "command_count": 3},
                             {"session_id": "s2", "status": "closed", "command_count": 0}],
                            [{"session_id": "s1", "method": "rule_fallback", "predicted_labels": ["Discovery"]},
                             {"session_id": "s1", "method": "distilbert", "predicted_labels": ["Harmless"]}])
    assert rows[0]["Classifier"] == "Rule fallback" and rows[0]["Labels"] == "Discovery" and rows[0]["Duration"] == "90.0 s"
    assert rows[1]["Labels"] == "not classified"


def test_profile_effects_count_windows_not_events():
    ts = [{"executed_action": 3, "result": "applied", "reward": 2.0, "components_json": {"engagement": 2.0}},
          {"executed_action": 3, "result": "applied", "reward": -1.0, "components_json": {"inconsistency": -1.0}},
          {"executed_action": 0, "result": "failed", "reward": -1.0, "components_json": {"action_failure": -1.0}}]
    rows = {r["Executed action"]: r for r in fmt.profile_effects(ts)}
    assert rows["3 PROFILE_B_HIGH_ENGAGEMENT"]["Windows with engagement"] == 1 and rows["3 PROFILE_B_HIGH_ENGAGEMENT"]["Engagement share"] == "50 %"
    assert rows["3 PROFILE_B_HIGH_ENGAGEMENT"]["Windows with inconsistency"] == 1 and rows["0 NO_OP"]["Failed requests"] == 1


def test_deception_event_counts_and_learning_series():
    ev = [{"source_event_type": "cdp.deception.decoy_access", "raw_event": {"profile": "PROFILE_D"}},
          {"source_event_type": "cdp.deception.decoy_access", "raw_event": {"profile": "PROFILE_D"}},
          {"source_event_type": "cowrie.command.input", "raw_event": {}}]
    assert fmt.deception_event_rows(ev) == [{"Profile": "PROFILE_D", "Event": "decoy_access", "Count": 2}]
    series = fmt.learning_series({"episodes": [{"session_id": "b", "reward_total": 4.0}, {"session_id": "a", "reward_total": 2.0}]}, window=2)
    assert [s["session_id"] for s in series] == ["a", "b"] and series[1]["rolling"] == 3.0


# ---- the client against the fake API and in mock mode ---------------------------------------------------------------
def test_client_reads_the_agent_endpoints(api):
    c = AiCoreClient(api, token="", mock=False)
    st = c.agent_status()
    assert st["mode"] == "act-learn" and st["qtable_loaded_sha256"] == helpers.SHA["table"] and st["last_checkpoint"]["updates"] == 27
    assert len(c.agent_transitions(helpers.A)) == 3 and c.agent_learning()["totals"]["transitions"] == 27
    decisions = c.decisions(helpers.A)
    assert [d["status"] for d in decisions] == ["applied", "failed", "applied", "accepted"] and decisions[3]["executed_action"] is None
    assert decisions[0]["features"]["stage"] == "RECON" and decisions[1]["permitted"] == [0] and decisions[0]["reward_components"]["engagement"] == 2.0
    assert {c_["block_status"] for c_ in c.containments()} == {"failed", "verified"}
    assert c.report_file(c.reports()[0]["report_id"], "pdf").startswith(b"%PDF")
    with pytest.raises(ApiError, match="404"):
        c.session("no-such-session")


def test_mock_mode_never_touches_the_network_and_matches_the_real_api(api, monkeypatch):
    real = AiCoreClient(api, token="", mock=False)
    asked = [lambda c: c.status(), lambda c: c.health(), lambda c: c.agent_status(), lambda c: c.agent_learning(), lambda c: c.sessions("all"),
             lambda c: c.sessions("closed"), lambda c: c.sessions("contained"), lambda c: c.sessions("active", limit=2),
             lambda c: c.predictions(), lambda c: c.detections(), lambda c: c.detections(limit=1), lambda c: c.agent_transitions(), lambda c: c.agent_transitions(helpers.A, 2),
             lambda c: c.containments(), lambda c: c.reports(), lambda c: c.session(helpers.A), lambda c: c.decisions(helpers.A),
             lambda c: c.events(helpers.A), lambda c: c.report_file(c.reports()[0]["report_id"], "stix")]
    expected = [ask(real) for ask in asked]
    monkeypatch.setattr(socket, "socket", lambda *a, **k: pytest.fail("mock mode opened a socket"))
    mock = AiCoreClient("http://127.0.0.1:1", mock=True)
    assert [ask(mock) for ask in asked] == expected
    with pytest.raises(ApiError, match="404"):
        mock.session("no-such-session")


def test_committed_mock_fixtures_are_current():
    assert (DASH / "mock" / "fixtures.json").read_text("utf-8") == helpers.fixtures_text()
    assert json.loads(helpers.fixtures_text()) == json.loads(helpers.fixtures_text())     # deterministic


# ---- the owner's AC16-2 helper ---------------------------------------------------------------------------------------
def test_compare_session_passes_on_the_fake_api_and_fails_on_a_wrong_claim(lab, tmp_path, capsys):
    url, db = lab
    exported = compare.export(AiCoreClient(url, token="", mock=False), helpers.A)
    assert all(ok for ok, _, _ in compare.check(str(db), exported))
    path = tmp_path / "export.json"
    path.write_text(json.dumps(exported))
    assert compare.main(["check", "--session", helpers.A, "--export", str(path), "--db", str(db)]) == 0
    assert "RESULT: PASS" in capsys.readouterr().out
    exported["decisions"][0]["controller"] = "accepted"          # the dashboard claims what the database does not hold
    path.write_text(json.dumps(exported))
    assert compare.main(["check", "--session", helpers.A, "--export", str(path), "--db", str(db)]) == 1
    assert "FAIL decisions" in capsys.readouterr().out
    assert compare.main(["check", "--session", helpers.B, "--export", str(path), "--db", str(db)]) == 1   # another session's export


def test_the_controller_policy_document_is_shown_by_identity_not_as_a_raw_dict():
    live = helpers.POLICY            # the shape AI Core publishes: a whole document (found on the deployed dashboard, OT-21)
    assert fmt.policy_text(live) == "cdp-permitted-actions-v1, valid, sha256 dfa410c52593..."
    assert fmt.policy_text({**live, "valid": False}).startswith("cdp-permitted-actions-v1, NOT VALID")
    assert fmt.policy_text("cdp-permitted-actions-v1") == "cdp-permitted-actions-v1" and fmt.policy_text(None) == "n/a"
    assert "{" not in fmt.policy_text(live)


def test_a_list_that_hit_its_request_limit_says_so():
    assert fmt.cap_note(199, 200, "sessions") == ""
    assert fmt.cap_note(200, 200, "sessions", 3376) == "Counts and rows cover the newest 200 sessions of 3,376; older ones are not included."
    assert "newest 1,000 closed transitions" in fmt.cap_note(1000, 1000, "closed transitions") and "No classifier" == fmt.METHOD_TEXT["none"]


# ---- the plain-language layer of the redesign (D-400) ----------------------------------------------------------------------
def test_durations_and_dates_read_as_words():
    assert fmt.duration_text(202.4) == "3 min 22 s" and fmt.duration_text(9) == "9 s" and fmt.duration_text(3725) == "1 h 2 min"
    assert fmt.duration_text(None) == "n/a" and fmt.when_text("2026-12-10T21:11:34.862009Z") == "Dec 10, 21:11"
    assert fmt.mode_help("act-frozen") == "decisions go to the honeypot, nothing is learned" and fmt.plain(fmt.MODE_SHORT, "nope") == "nope"


def test_identical_decisions_in_a_row_collapse_into_one_line():
    d = [{"selected_action": 0, "status": "not_submitted", "decided_at": f"2026-12-10T21:11:{i:02d}.000000Z"} for i in range(13)]
    d.append({"selected_action": 5, "status": "applied", "decided_at": "2026-12-10T21:12:00.000000Z"})
    runs = fmt.decision_runs(d)
    assert [r["text"] for r in runs] == ["Decisions 1 to 13: No change, not sent", "Decision 14: Decoy files, applied"]
    assert runs[1]["applied"] and not runs[0]["failed"]


def test_the_session_timeline_names_the_profile_has_a_time_axis_and_three_kinds_of_decision_mark():
    """2026-12-11: the owner could not read the old timeline ('unchanged', unlabelled dots, no time scale)."""
    from dashboard import charts
    dec = [{"t": 0.0, "kind": "off", "label": "Decoy files", "tip": "Decision 1: Decoy files, not sent"},
           {"t": 9.0, "kind": "off", "label": "Decoy files", "tip": "Decision 2: Decoy files, not sent"},
           {"t": 90.0, "kind": "noop", "label": "No change", "tip": "Decision 3: No change, not sent"},
           {"t": 553.0, "kind": "on", "label": "Controlled friction", "tip": "Decision 4: Controlled friction, applied"}]
    svg = charts.session_timeline(560.0, [(5.0, "uname -a <x>")], dec, [], None, "LAB", "Dec 11, 6:13 UTC", observing=True)
    assert "Session timeline [LAB]" in svg and "Default Cowrie the whole time (no profile change recorded)" in svg
    assert svg.count('class="dec-off"') == 3 and 'class="dec-noop"' in svg and svg.count('class="dec-on"') == 2  # + legend
    assert "Decoy files ×2" in svg and 'text-anchor="end"' in svg            # one label per run; flipped at the right edge
    assert "uname -a &lt;x&gt;" in svg and "<x>" not in svg                  # attacker text only escaped, in a tooltip
    assert ">0<" in svg and ">2 min<" in svg and ">8 min<" in svg and "(started Dec 11, 6:13 UTC)" in svg
    assert "Chose a change, not sent (observing only)" in svg
    acting = charts.session_timeline(60.0, [], dec[:1], [(0.0, "Default Cowrie", False), (20.0, "Decoy files", True)],
                                     None, "LAB")
    assert "Chose a change that was not applied" in acting and 'class="band deception"' in acting and "no profile change" not in acting


def test_axis_labels_are_round_and_never_longer_than_two_digits_per_unit():
    from dashboard import charts
    assert charts.time_ticks(559) == [0, 120, 240, 360, 480] and charts.time_ticks(173) == [0, 30, 60, 90, 120, 150]
    assert [charts.elapsed_text(t) for t in (0, 30, 90, 120, 5400, 86400)] == ["0", "30 s", "1 min 30 s", "2 min",
                                                                               "1 h 30 min", "1 d"]
    for span in (7, 59, 61, 600, 3599, 7300, 90000, 400000):
        assert all(len(n) <= 2 for t in charts.time_ticks(span) for n in re.findall(r"\d+", charts.elapsed_text(t)))


def test_the_timeline_says_why_a_shadow_choice_was_not_sent():
    """2026-12-11: 'Decoy files, not sent' read as a controller that ignored the agent. Only a shadow choice of a real
    action gets the reason; No-op and act-mode lines keep their text."""
    d = [{"selected_action": 5, "status": "not_submitted", "mode": "shadow", "decided_at": "2026-12-11T06:13:08.000000Z"},
         {"selected_action": 5, "status": "not_submitted", "mode": "shadow", "decided_at": "2026-12-11T06:13:17.000000Z"},
         {"selected_action": 0, "status": "not_submitted", "mode": "shadow", "decided_at": "2026-12-11T06:14:51.000000Z"},
         {"selected_action": 0, "status": "not_submitted", "mode": "act-frozen", "decided_at": "2026-12-11T06:15:00.000000Z"},
         {"selected_action": 5, "status": "applied", "mode": "act-frozen", "decided_at": "2026-12-11T06:16:00.000000Z"}]
    assert [r["text"] for r in fmt.decision_runs(d)] == [
        "Decisions 1 to 2: Decoy files, not sent (the agent is only observing)",
        "Decisions 3 to 4: No change, not sent", "Decision 5: Decoy files, applied"]


def test_the_session_summary_covers_attacker_platform_and_outcome():
    base = {"command_count": 13, "started_at": "2026-12-10T21:11:34Z", "ended_at": "2026-12-10T21:14:56Z", "containment": None}
    shadow = {**base, "decisions": [{"mode": "shadow", "status": "not_submitted", "selected_action": 0}] * 13}
    assert fmt.session_summary(shadow, ["Discovery", "Persistence"], "rule_fallback") == (
        "13 commands typed over 3 min 22 s. The fallback rules (model unavailable) label it Discovery, Persistence; the "
        "technique rules found nothing. The agent was observing only: 13 decisions, nothing sent. Not contained.")
    # D-428: both sides of the hybrid classification, and the rules alone before the first classification
    assert ("The DistilBERT model labels it Discovery, Impact; the technique rules found Discovery, Other (both: Discovery)."
            in fmt.session_summary(shadow, ["Discovery", "Impact"], "distilbert", ["Discovery", "Other"]))
    assert "Not classified yet; the technique rules found Discovery." in fmt.session_summary(shadow, [], None, ["Discovery"])
    frozen = {**base, "decisions": [{"mode": "act-frozen", "status": "not_submitted", "selected_action": 0}],
              "containment": {"block_status": "failed", "disconnect_status": "verified"}}
    assert fmt.session_summary(frozen, [], None).endswith("all of them no change, so the deception stayed as it was. Contained: block failed, disconnect verified.")


def test_the_last_24_hours_are_counted_per_hour():
    from datetime import datetime, timezone
    rows = fmt.hourly_counts([{"started_at": "2026-12-10T21:11:00Z"}, {"started_at": "2026-12-10T21:59:59Z"},
                              {"started_at": "2026-12-09T20:00:00Z"}], datetime(2026, 12, 10, 21, 30, tzinfo=timezone.utc))
    assert len(rows) == 24 and rows[-1] == ("21:00", 2) and sum(n for _, n in rows) == 2


def test_the_dashboard_and_the_pdf_report_use_the_same_words():
    from ai_core.reports import report_doc
    assert report_doc.ACTION_WORDS == fmt.ACTION_TEXT and report_doc.PROFILE_WORDS == fmt.PROFILE_TEXT
    assert set(report_doc.EVENT_WORDS) == set(fmt.EVENT_TEXT)
