# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- **The project owner**, a researcher who runs the isolated lab, uses the dashboard daily to watch attacker sessions on the honeypot, what the RL agent decided, what the controller applied, and whether the Safety Guard contained anything.
- **Supervisors, examiners and visitors** see the same dashboard at demos, the thesis defence and a code handover, where the owner walks them through a real session.

(Confirmed by the owner, 2026-12-11: "both: me daily, others at demos".)

## Product Purpose

The read-only web view of the Autonomous Cyber Deception Platform, a research-only, isolated-lab honeypot. A Cowrie SSH honeypot records what an attacker types; AI Core turns that into sessions, labels each session's intent (DistilBERT, or a deterministic rule fallback), and a reinforcement-learning agent picks a deception profile for the session, which the controller applies to Cowrie. A Safety Guard can block and disconnect a session. The dashboard explains what happened in plain words, per session and overall, and hands out the PDF and STIX 2.1 incident reports. Success: someone who did not build the system can read a session and understand what the attacker did, what the platform did about it, and how it ended.

## Positioning

An adaptive honeypot whose deception decisions come from an RL agent trained in a simulator and confirmed live while frozen (D-380, D-382). The dashboard shows only what the lab recorded: every number traces to the lab database, every chart and table carries its evidence label ([LAB] for live lab data, [SIM] for mock or simulator data), and it never claims more than the record holds (an accepted action is never shown as applied; a shadow-mode choice says it was not sent).

## Operating Context

- Runs on the lab VM in a Docker container (Flask behind waitress, read-only root file system), served only on the management network at `http://10.77.20.10:8501`.
- Reads the AI Core API server-side with a token the browser never sees; live sections refresh every 2 to 5 seconds.
- Four screens plus a guide: Overview, Sessions, Session, Agent, and How to read this (D-400 to D-402). Old page URLs redirect.
- Light, Dark and System themes. A mock mode (`DASHBOARD_MOCK=1`) serves recorded data for tests and demos without the lab.
- Used on a laptop day to day; at demos often on a projector or shared screen.

## Capabilities and Constraints

- Read-only: GET routes only; downloads stream through the API.
- Content-Security-Policy forbids inline script and inline style; no external CDN, fonts are local files.
- Charts are inline SVG built with the Python standard library (`dashboard/charts.py`); colours come only from `dashboard/tokens.py` through CSS custom properties.
- Tests pin wording, evidence labels, contrast ratios and some CSS class names (`tests/unit/test_phase16_*.py`, `test_remediation_dashboard.py`); functionality must not change.
- Wording rules: plain words first, internal codes only under "Technical details" (D-400); `Harmless` is a label, not "benign"; rule-fallback scores are rule hits, not probabilities.

## Brand Commitments

- Faces (owner, 2026-12-11, binding): **Source Serif 4** for body text and **Salt Black Combat** for headings (`dashboard/static/fonts/`).
- Colour (owner, 2026-12-11, binding): a light and a dark mode, both kept; the accent family moves from a pink-undertone burgundy to a **blood-red** undertone.
- The menu and the theme buttons may be redesigned (owner, 2026-12-11).
- Standing preference (owner, 2026-12-11, later the same day): the dashboard follows **the category standard**, "a clean monitoring dashboard, the way the best in the category ship it", with **Stripe and Sentry** as the craft bar. It replaces the earlier "Signal Line" look (D-406).
- Dark-mode red (owner, 2026-12-11): **#B02727** for red fills (buttons, badges, bands, the theme switch's thumb); red text uses a lighter shade, #E05252, so it stays readable. Light mode keeps #8C0B0B.
- Buttons, including the light and dark mode switch, should be creative, not stock (owner, 2026-12-11).

## Evidence on Hand

- Real lab data: sessions, commands, classifications, agent decisions, controller results, containment records and reports in the lab database; recorded mock fixtures in `dashboard/mock/fixtures.json`.
- No logo, no photographs, no customer material. Nothing of that kind may be invented.

## Product Principles

1. The record decides: show what was recorded, label it, and never imply an action happened when it did not.
2. Plain words first; the codes stay one click away for the expert.
3. One screen answers one question: what is happening now, which sessions, what happened in this one, how the agent behaves.
4. Daily use and demo use are the same screen: readable at a glance on a projector, dense enough for monitoring.

## Accessibility & Inclusion

Text contrast is held at 7:1 for body text and 4.5:1 for accent text and the primary button label, 3:1 for chart marks (tested in `tests/unit/test_phase16_dashboard.py`). Keyboard use, visible focus and reduced motion are expected.
