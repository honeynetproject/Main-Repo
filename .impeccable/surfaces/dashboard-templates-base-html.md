---
version: 1
slug: "dashboard-templates-base-html"
primary_target: "dashboard/templates/base.html"
related_targets: ["dashboard/templates/overview.html","dashboard/templates/sessions.html","dashboard/templates/session.html","dashboard/templates/agent.html","dashboard/templates/guide.html","dashboard/static/dashboard.css"]
---

Scope: the whole read-only lab dashboard (Overview, Sessions, Session, Agent, How to read this). Mode: Operate.
Audience and job: the owner monitoring the lab daily on a laptop; supervisors and examiners at demos on a projector. Task: see the platform's state, find a session, read what happened in it.
Constraints: functionality, routes, wording rules and tests unchanged; CSP (no inline script or style); owner-pinned faces (Source Serif 4 text, Salt Black Combat page titles), light and dark modes, light red #8C0B0B, dark red #B02727 for fills with #E05252 for red text; creative buttons and theme switch (owner).

## Direction contract

THESIS: The category standard, played straight at Stripe and Sentry craft: a left navigation, a header, a row of status cards, two charts and the sessions table, every control familiar and finished. The owner chose this standing exit over the Signal Line.

OWN-WORLD: Stripe-grade neutrals: a white or near-black content surface on a slightly tinted page, hairline borders, soft offset shadows, 10px corners. A tinted sidebar holds the navigation and the theme switch. Red is the brand and the critical state; green and amber are reserved for healthy and degraded status, always with a word. Source Serif 4 everywhere, Salt Black Combat only for page titles and the wordmark. Tabular figures, right-aligned numbers.

STORY: The visitor reads the status cards and knows what runs, what only observes and what failed, scans the charts and the newest sessions, opens one and reads its timeline and its event list (Sentry's breadcrumbs), with the facts in a side panel.

FIRST VIEWPORT: Sidebar left: wordmark, four screens with icons, evidence tag and the theme switch at the foot. Main: page title and update time; attention notices; five status cards (sessions in 24 hours, classifier, agent, controller, Safety Guard) with status badges; then Latest sessions (eight columns) beside Activity and What attackers were after stacked (four columns). Primary action: a session row link; the status cards link to their screens.

FORM: The category standard (the round's standing exit); seed: none (pinned) "i want to change the dashboard design to The category standard". Signature interaction: the owner's creative controls: a three-way theme switch whose thumb slides between system, light and dark while the sun turns and the moon tilts; buttons that lift and press, with icons that move (a download arrow drops, an arrow slides); linked status cards lift 2 px. Motion 150 to 700 ms on ease-out curves without overshoot; all rest under reduced motion.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
