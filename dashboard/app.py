"""CDP dashboard (playbook Phase 16, D-008, D-181): ``streamlit run dashboard/app.py``.

Read-only: every value comes from the AI Core read API (``AI_CORE_API_URL``). Bound to the management NIC only
(compose ``DASHBOARD_BIND_IP``). No control here can request an action, a block or a disconnect.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dashboard.api_client import AiCoreClient, ApiError, decision_rows  # noqa: E402

REFRESH_S = max(2, int(os.environ.get("DASHBOARD_REFRESH_S", "10")))
st.set_page_config(page_title="CDP dashboard", layout="wide")
client = AiCoreClient()

st.title("Autonomous Cyber Deception Platform")
st.caption("Isolated research lab. Read-only view of AI Core; actions and containment are never started from here.")


@st.fragment(run_every=f"{REFRESH_S}s")
def overview():
    try:
        status = client.status()
    except ApiError as e:
        st.error(f"AI Core API unavailable: {e}")
        return
    cols = st.columns(5)
    cols[0].metric("Active sessions", status.get("active_sessions", 0))
    cols[1].metric("Contained", status.get("contained_sessions", 0))
    cols[2].metric("Classifier", status.get("classifier_mode", "unknown"))
    cols[3].metric("Pipeline mode", status.get("orchestrator_mode", "unknown"))
    cols[4].metric("Controller", status.get("controller_status", "unknown"))
    if status.get("classifier_mode") == "rule_fallback":
        st.warning("The classifier runs on the 23-rule fallback: it never produces Impact, Other or Harmless, its "
                   "scores are rule hits (1/0), not probabilities, and model confidence is always LOW.")


overview()
st.info("Labels are project labels (D-010). 'Harmless' often appears together with attack labels and does not mean "
        "benign. Short sessions are not classified before the checkpoint (15 commands by default).", icon="ℹ️")

tab_sessions, tab_reports, tab_containment = st.tabs(["Sessions", "Reports", "Containment"])

with tab_sessions:
    status_filter = st.selectbox("Status", ["all", "active", "closed", "contained", "timed_out"], index=0)
    try:
        sessions = client.sessions(status_filter)
    except ApiError as e:
        st.error(str(e))
        sessions = []
    st.dataframe(sessions, use_container_width=True, hide_index=True)
    ids = [s["session_id"] for s in sessions]
    if ids:
        sid = st.selectbox("Session detail", ids)
        try:
            d = client.session(sid)
        except ApiError as e:
            st.error(str(e))
            d = None
        if d:
            left, right = st.columns(2)
            left.subheader("Session")
            left.json({k: d.get(k) for k in ("session_id", "source_ip", "status", "closure_reason", "started_at",
                                             "ended_at", "command_count", "download_count")})
            right.subheader("Classification")
            right.dataframe(d.get("predictions") or [], use_container_width=True, hide_index=True)
            st.subheader("RL decisions and controller results")
            st.dataframe(decision_rows(d.get("decisions") or []), use_container_width=True, hide_index=True)
            st.subheader("Containment")
            st.json(d.get("containment") or {"status": "none"})
            st.subheader("Commands (attacker input, emulated shell)")
            st.code("\n".join(d.get("commands") or []) or "(none)", language="bash")
            rep = d.get("report")
            if rep:
                c1, c2 = st.columns(2)
                c1.download_button("STIX 2.1 bundle", client.report_file(rep["report_id"], "stix"),
                                   file_name=f"{rep['report_id']}.stix.json", mime="application/json")
                c2.download_button("PDF report", client.report_file(rep["report_id"], "pdf"),
                                   file_name=f"{rep['report_id']}.pdf", mime="application/pdf")

with tab_reports:
    try:
        st.dataframe(client.reports(), use_container_width=True, hide_index=True)
    except ApiError as e:
        st.error(str(e))

with tab_containment:
    try:
        st.dataframe(client.containments(), use_container_width=True, hide_index=True)
    except ApiError as e:
        st.error(str(e))
