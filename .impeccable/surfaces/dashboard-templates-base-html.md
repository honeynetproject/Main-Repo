---
version: 1
slug: "dashboard-templates-base-html"
primary_target: "dashboard/templates/base.html"
related_targets: ["dashboard/templates/overview.html","dashboard/templates/sessions.html","dashboard/templates/session.html","dashboard/templates/agent.html","dashboard/templates/guide.html","dashboard/static/dashboard.css"]
---

Scope: the whole read-only lab dashboard (Overview, Sessions, Session, Agent, How to read this). Mode: Operate.
Audience and job: the owner monitoring the lab daily on a laptop; supervisors and examiners at demos on a projector. Task: see whether the platform is acting or only observing, find a session, read what happened in it.
Constraints: functionality, routes, wording rules and tests unchanged; CSP (no inline script or style); owner-pinned faces (Source Serif 4 body, Salt Black Combat headings) and light plus dark modes with a blood-red accent.

## Direction contract

THESIS: The platform is one signed line, honeypot to classifier to agent to controller, every station showing its recorded state, with the Safety Guard as a separate watch station on the same sign (it watches the honeypot; nothing flows to it from the controller). It refuses the category's grid of equal status cards.

OWN-WORLD: Swiss transit signage discipline on the owner's faces. An ink top bar is the shell; warm near-white or near-black grounds with a red-brown undertone; blood red only for the live path and for what the platform did (a deception applied, a block, a failure to notice); the attacker's record stays in ink. Station rings on a thick line, one 12-column grid, tabular figures right-aligned.

STORY: The visitor reads the line first and knows whether the agent acts or only observes and whether anything was contained, then scans the newest sessions, opens one, and reads its timeline and story. At a demo the line explains the architecture without a slide.

FIRST VIEWPORT: Ink top bar: name left, the four screens as tabs, LAB tag, update time and theme switch right. Overview title, attention notices if any, then the full-width Signal Line card: four connected stations and the separate Safety Guard station, state words and one fact each. Below on the grid: Latest sessions (eight columns, guide words naming the time span) beside Activity and What attackers were after (four columns). Primary action: a session row link.

FORM: Signal Line, Swiss transit information signage; candidate 4 of my grounded list; seed:1732bd1291ed4309. Signature move: the station line, live-refreshed in place; a broken, dashed segment shows where nothing flows (agent to controller in shadow mode). Motion: 120 to 200 ms state changes; table rows tint and their link underlines on hover, buttons lift 1 px and press (the dashboard has no linked cards); all rest under reduced motion.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
