---
name: Autonomous Cyber Deception Dashboard
description: The read-only lab view of the platform, drawn as the category standard at Stripe and Sentry craft.
colors:
  page-tint: "#F3EEEE"
  surface-white: "#FFFFFF"
  sidebar-white: "#FFFFFF"
  ink: "#1C1211"
  muted-umber: "#554A47"
  accent-red: "#8C0B0B"
  on-accent: "#FFFFFF"
  blood-red: "#8C0B0B"
  on-blood: "#FFFFFF"
  alert-tint: "#F7E7E4"
  ok-green: "#1E7A4C"
  ok-tint: "#E5F3EB"
  warn-amber: "#8A5300"
  warn-tint: "#FBEFD8"
  chart-ink: "#3B2E2C"
  chart-umber: "#6C5F5C"
  chart-ash: "#918480"
  dark-page: "#120C0B"
  dark-surface: "#1B1312"
  dark-sidebar: "#150F0E"
  dark-ink: "#F2EAE7"
  dark-muted: "#B5A9A5"
  dark-accent-red: "#E05252"
  dark-on-accent: "#120C0B"
  dark-blood-red: "#B02727"
  dark-on-blood: "#FFFFFF"
  dark-alert-tint: "#241210"
  dark-ok-green: "#5DC48D"
  dark-ok-tint: "#132A1E"
  dark-warn-amber: "#E3B04B"
  dark-warn-tint: "#2D2210"
  dark-chart-ink: "#D2C6C3"
  dark-chart-umber: "#998C89"
  dark-chart-ash: "#706461"
typography:
  display:
    fontFamily: "Salt Black Combat, Georgia, serif"
    fontSize: "2.6rem"
    fontWeight: 400
    lineHeight: 1.05
  wordmark:
    fontFamily: "Salt Black Combat, Georgia, serif"
    fontSize: "1.45rem"
    fontWeight: 400
    lineHeight: 1.05
  headline:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "1.25rem"
    fontWeight: 700
    lineHeight: 1.3
  title:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "0.98rem"
    fontWeight: 700
    lineHeight: 1.3
  lead:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "1.15rem"
    fontWeight: 400
    lineHeight: 1.5
  body:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.55
    fontFeature: "tnum"
  table:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "0.93rem"
    fontWeight: 400
    lineHeight: 1.55
    fontFeature: "tnum"
  label:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "0.8rem"
    fontWeight: 700
    lineHeight: 1.3
  badge:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "0.75rem"
    fontWeight: 700
    lineHeight: 1
  mono:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "0.83rem"
    fontWeight: 400
    letterSpacing: "0"
rounded:
  tag: "5px"
  control: "8px"
  card: "10px"
  pill: "999px"
spacing:
  hair: "1px"
  tight: "0.35rem"
  row: "0.7rem"
  card-x: "1.3rem"
  card-y: "1.15rem"
  gap: "1.25rem"
  edge: "clamp(1rem, 3.5vw, 2.5rem)"
  touch: "2.75rem"
  sidebar: "15.5rem"
  measure: "82rem"
components:
  button-primary:
    backgroundColor: "{colors.blood-red}"
    textColor: "{colors.on-blood}"
    typography: "{typography.title}"
    rounded: "{rounded.control}"
    padding: "0 1.1rem"
    height: "2.75rem"
  button-secondary:
    backgroundColor: "{colors.surface-white}"
    textColor: "{colors.ink}"
    typography: "{typography.title}"
    rounded: "{rounded.control}"
    padding: "0 1.1rem"
    height: "2.75rem"
  button-ghost:
    textColor: "{colors.muted-umber}"
    rounded: "{rounded.control}"
    padding: "0 0.85rem 0 0.65rem"
    height: "2.75rem"
  card:
    backgroundColor: "{colors.surface-white}"
    textColor: "{colors.ink}"
    rounded: "{rounded.card}"
    padding: "1.15rem 1.3rem 1.25rem"
  stat-card:
    backgroundColor: "{colors.surface-white}"
    textColor: "{colors.ink}"
    rounded: "{rounded.card}"
    padding: "1rem 1.1rem 1.05rem"
  badge-ok:
    backgroundColor: "{colors.ok-tint}"
    textColor: "{colors.ok-green}"
    typography: "{typography.badge}"
    rounded: "{rounded.pill}"
    padding: "0 0.55rem"
    height: "1.45rem"
  badge-warn:
    backgroundColor: "{colors.warn-tint}"
    textColor: "{colors.warn-amber}"
    typography: "{typography.badge}"
    rounded: "{rounded.pill}"
    padding: "0 0.55rem"
    height: "1.45rem"
  badge-crit:
    backgroundColor: "{colors.blood-red}"
    textColor: "{colors.on-blood}"
    typography: "{typography.badge}"
    rounded: "{rounded.pill}"
    padding: "0 0.55rem"
    height: "1.45rem"
  badge-neutral:
    textColor: "{colors.muted-umber}"
    typography: "{typography.badge}"
    rounded: "{rounded.pill}"
    padding: "0 0.55rem"
    height: "1.45rem"
  nav-link:
    textColor: "{colors.muted-umber}"
    rounded: "{rounded.control}"
    padding: "0 0.7rem"
    height: "2.6rem"
  nav-link-current:
    textColor: "{colors.accent-red}"
    rounded: "{rounded.control}"
    padding: "0 0.7rem"
    height: "2.6rem"
  filter-current:
    backgroundColor: "{colors.surface-white}"
    textColor: "{colors.ink}"
    rounded: "7px"
    padding: "0 0.95rem"
    height: "2.4rem"
  evidence-tag:
    backgroundColor: "{colors.surface-white}"
    textColor: "{colors.ink}"
    rounded: "{rounded.tag}"
    padding: "0 0.45rem"
    height: "1.35rem"
---

# Design System: Autonomous Cyber Deception Dashboard

## Overview

**Creative North Star: "The Category Standard, Played Straight"**

A clean monitoring dashboard the way the best in the category ship it, held to Stripe and Sentry craft. A sidebar on the left, a header with the page title and the update time, a row of linked status cards, charts and a sessions table on a twelve-column grid. Every control is familiar; the finish is in the details: hairline borders, soft offset shadows, tabular figures, right-aligned numbers, status pills that always say a word, and controls that move with intent.

The page is a slightly warm tinted ground; content sits on white (or near-black) cards one tonal step above it. Red is the brand and the critical state and nothing else. Green and amber exist only for healthy and degraded status. The owner-pinned faces give the standard its one voice of its own: Source Serif 4 carries everything, and Salt Black Combat, a blackletter, crowns only the page title and the wordmark.

Density is set for daily monitoring on a laptop and for reading at a glance on a projector: one screen answers one question. This system replaced the earlier "Signal Line" world (kept in git history at a5eb4e1); none of its devices carry over.

**Key Characteristics:**
- Sidebar shell (15.5rem) with wordmark, icon navigation, evidence tag and a three-way theme switch; a top bar below 56rem.
- White or near-black cards on a tinted page, 1px hairlines at 10% of the text colour, soft offset shadows, 10px corners.
- Red split into two roles: accent for text and marks, blood for fills that carry text.
- Status is a pill with a dot and a word; colour is never the only signal.
- Stripe-style tables and Sentry-style event rows.
- Creative but calm motion: lift, press, sweep and icon movement on ease-out curves without overshoot; all of it rests under reduced motion.

## Colors

Warm neutrals with a single blood-red voice, plus green and amber held back for status words. Only `dashboard/tokens.py` writes a colour; every other file reads custom properties.

### Primary
- **Accent Red** (light `accent-red`, dark `dark-accent-red`): red that is read as text or seen as a mark: the current nav item, "All sessions" links, row-link hover, failed events, the key chart series and activity columns, focus rings, the alert notice icon. Held at 4.5:1 on surface and page in both modes.
- **Blood Red** (light `blood-red`, dark `dark-blood-red`): red as a filled ground that carries `on-blood` text: the primary button, the "Needs attention" badge, the "Contained" status pill, the theme switch thumb, deception bands in the session timeline, text selection. In light mode accent and blood are the same hex; in dark mode they split so fills stay deep and red text stays readable.

### Secondary (status only)
- **Healthy Green** (`ok-green` on `ok-tint`): "Running" and "Active" pills and the live update pulse.
- **Degraded Amber** (`warn-amber` on `warn-tint`): "Degraded" and "Timed out" pills; the decision icon chip in the event list.

### Neutral
- **Page Tint** (`page-tint` / `dark-page`): the page ground behind the cards; one tonal step (under 1.3:1) from the surface.
- **Surface** (`surface-white` / `dark-surface`): cards, panels, tables, notices, the selected filter.
- **Sidebar** (`sidebar-white` / `dark-sidebar`): the navigation column; white in light mode, one step darker than the surface in dark mode, separated from the page by a hairline.
- **Ink** (`ink` / `dark-ink`): body text and headings, 7:1 or more on page, surface and sidebar.
- **Muted Umber** (`muted-umber` / `dark-muted`): secondary text, table headers, nav at rest, chart labels; 4.5:1 or more on surface.
- **Alert Tint** (`alert-tint` / `dark-alert-tint`): the ground of failure notices, the stale-data banner and the deception icon chip.
- **Chart Inks** (`chart-ink`, `chart-umber`, `chart-ash` and dark twins): non-key chart series, bar fills, neutral dashed lines and no-op decision marks; each 3:1 or more on surface, each step at least 1.3:1 from the next.

### Named Rules
**The Two Reds Rule.** Red text and red marks use accent; red grounds that carry text use blood with on-blood. Never put red text in the dark-mode blood (#B02727); never fill a button with the dark-mode accent.

**The Red Means Something Rule.** Red is the brand, the current place, the key datum or the critical state. It never decorates a neutral surface, and other series in a chart stay in chart inks.

**The Status Has a Word Rule.** Green, amber, red and grey status always appear as a pill with a dot and a word (Running, Degraded, Needs attention, Idle, Off, Active, Contained, Timed out). Colour alone never carries meaning.

**The Hairline Rule.** Borders are the text colour mixed at 10% over whatever is beneath; header rows tint at 3%, hovers at 5%, quiet grounds (pills, tracks, filters) at 7%. No border is written as a fixed grey.

## Typography

**Display Font:** Salt Black Combat (with Georgia, serif)
**Body Font:** Source Serif 4, variable 200 to 900, roman and italic (with Georgia, serif)
**Label/Mono Font:** ui-monospace, SFMono-Regular, Menlo, Consolas, monospace

**Character:** A sturdy, readable text serif does all the work of a monitoring tool, with tabular figures everywhere; a blackletter display face appears only at the very top, giving each screen a signature without touching the data.

### Hierarchy
- **Display** (400, 2.6rem, 1.05; 2rem under 40rem): page titles (h1) only, balanced wrap.
- **Wordmark** (400, 1.45rem, 1.05; 1.15rem in the top bar, 1.05rem on phones): "Autonomous Cyber Deception" in the sidebar.
- **Headline** (700, 1.25rem, 1.3): card and panel headings (h2).
- **Title** (700, 0.98rem, 1.3): sub-sections (h3); button labels share the 700 weight at 0.94rem.
- **Lead** (400, 1.15rem, 1.5, max 70ch): the one-paragraph session summary.
- **Body** (400, 1rem, 1.55): everything else; prose blocks capped at 70 to 72ch, pretty wrap.
- **Table** (400, 0.93rem): table cells and fact lists.
- **Label** (700, 0.8rem, muted): table header cells; card sub-lines and fine print are 0.86 to 0.88rem in muted at regular weight.
- **Badge** (700, 0.75rem; status pills 0.78rem): status words.
- **Mono** (0.83rem in tables, 0.88rem in the event list): IPs, session IDs, hashes, commands.

### Named Rules
**The Blackletter Stays on Top Rule.** Salt Black Combat sets the page title and the wordmark and nothing else: never a card heading, a number, a button or a label.

**The Tabular Rule.** `font-variant-numeric: tabular-nums` is on for the whole page; numeric table columns are right-aligned, headers included.

## Layout

A two-column shell: a sticky full-height sidebar (15.5rem) and a main column capped at 82rem, centred, with a fluid edge of clamp(1rem, 3.5vw, 2.5rem) and 1.75rem top padding. The page header is a wrapping flex row: title and subtitle left, controls (filters, back button) and the "Updated" time with a green pulse right.

Content sits on a 12-column grid with a 1.25rem gap. Overview: attention notices, then five status cards in one row (auto-fit at 12.5rem minimum under 80rem), then Latest sessions spanning 8 columns beside Activity and What attackers were after stacked in 4. Session: a summary lead, a row of signed facts, a full-width timeline panel, then the event list beside a 20rem sticky "At a glance" side panel, then folded technical details. Guide: one sheet of ruled rows, heading in 4 columns and body in 8.

Responsive steps: under 88rem the 8/4 split stacks and the 4-column stack lays its two cards side by side; under 64rem every span is full width and the side panel stops being sticky; under 56rem the sidebar becomes a top bar (wordmark and theme switch in one row, the nav as a horizontally scrolling tab row without icons); under 40rem cards pad 1rem, fact grids and stacks go single column, wide charts scroll horizontally behind a fade mask, and tables turn into labelled row cards (the sessions table into a three-line grid with the status at the top right). Touch targets are 2.75rem minimum.

## Elevation & Depth

A lifted system with a soft hand: every container sits one step above the tinted page with a hairline and a soft offset shadow built from the text colour, so it works in both modes. Depth grows only in response to interaction on things that link or act.

### Shadow Vocabulary
- **Rest small** (`0 1px 2px` text at 6%): buttons, notices, the selected filter, pressed states.
- **Rest** (`0 1px 2px` text at 6%, plus `0 6px 16px -10px` text at 22%): cards, panels, status cards, signed fact rows, technical details.
- **Lift** (`0 2px 4px` text at 7%, plus `0 16px 32px -16px` text at 32%): hovered status cards and buttons.
- **Blood glow** (`0 10px 24px -10px` blood at 70% with a 1px inner highlight of on-blood at 18%): the hovered primary button; the theme thumb carries a smaller version.
- **Inset track** (`inset 0 1px 2px` text at 10%): the theme switch track.

### Named Rules
**The Soft Lift Rule.** Shadows are soft, offset downward and tinted from the text colour. A linked card lifts 2px and a button 1px on hover; pressing returns them to rest. No hard offset shadows, no glows on neutral elements. Print drops every shadow.

## Shapes

Gently rounded rectangles throughout: cards, panels and notices at 10px, controls (buttons, nav items) at 8px, the filter track at 10px, the selected filter segment at 7px, the evidence tag at 5px, icon chips at 6px. Status badges, label chips, the theme track and its thumb are full pills (999px). Borders are always 1px hairlines. Tables are flush to their card edges (negative margins) so header tint and row rules run edge to edge. On the top-bar nav the items round only their top corners (8px 8px 0 0), reading as tabs.

## Components

### Buttons
Tactile and confident; they lift, press and shine.
- **Shape:** 8px corners, 2.75rem minimum height, 0 1.1rem padding, 0.94rem bold label, an optional 1rem stroke icon.
- **Primary:** blood fill, on-blood label, blood border, a 1px inner highlight. On hover a diagonal light sweep crosses the face (700ms) and a blood glow appears beneath.
- **Secondary:** surface fill with a border of text at 18% and the small rest shadow. On hover a muted disc grows from the centre to fill the face, the border darkens to 32% and the shadow lifts.
- **Ghost:** transparent, muted text; on hover it gains the surface, a hairline and ink text. Used for "All sessions" back links.
- **Hover / Active:** hover lifts 1px; active returns to 0 and scales to 0.97 in 80ms. Icons move: a download arrow drops 2px, a back chevron slides 3px left.
- **Focus:** 2px accent outline, 2px offset, on every focusable element.

### Status badges and pills
- **Style:** pill, 1.45rem tall, 0 0.55rem padding, 0.75rem bold word preceded by a 0.4rem dot in the current colour.
- **Variants:** Running and Active in green on green tint; Degraded and Timed out in amber on amber tint; Needs attention and Contained as solid blood with on-blood; Idle, Off, Closed and unknown in muted on text-at-7%.
- **Label chips** (session classification): pill, 1.6rem, 0.85rem bold ink on text-at-7%.

### Cards / Containers
- **Corner Style:** 10px.
- **Background:** surface.
- **Shadow Strategy:** Rest; Lift for linked status cards on hover (see Elevation & Depth).
- **Border:** 1px hairline; an alert status card borders in accent at 45%.
- **Internal Padding:** 1.15rem 1.3rem 1.25rem (1rem on phones). A card head is a baseline-aligned wrapping row: headline, a muted sub-line, and a right-aligned "more" link in accent whose chevron slides 4px on hover.

### Status cards
Five linked cards (sessions in 24 hours, classifier, agent, controller, Safety Guard). Label in muted semibold with a status badge beside it (stacked above 80rem), then a bold value or key number and a muted fact line. A muted arrow fades and slides in at the top right on hover or focus; the card lifts 2px.

### Tables
Stripe-style. 0.93rem cells with 0.7rem 0.75rem padding and 1.3rem at the outer edges; a header row tinted at 3% with hairlines above and below and 0.8rem bold muted labels; row rules in hairline; numbers right-aligned; row hover at 5%. In the sessions table the whole row is the link (an overlay on the first cell's link), which turns accent and underlines on row hover. The status column carries a status pill.

### Event rows
Sentry-style breadcrumbs. Each row is a three-column grid: a muted time (5.4rem), a 22px icon chip with 6px corners, then the event. Commands sit in mono; the agent's decisions and deceptions are italic. Chips are neutral for commands, amber on amber tint for decisions, accent on alert tint for deceptions; a failed event is bold accent. Rows are ruled with hairlines and highlight at 5% on hover.

### Navigation
- **Sidebar:** wordmark, then a vertical list of four screens, each a 2.6rem row with an 18px stroke icon and a 500-weight muted label. Hover: 5% ground, ink text, the icon nudges 2px right. Current: accent text at 700 on accent at 10%.
- **Foot:** the evidence tag (LAB or SIM, a 5px-cornered outlined tag) with its plain-words label, then the theme switch.
- **Mobile:** below 56rem a top bar with the nav as a scrolling tab row, icons hidden, 2.75rem targets.

### Theme switch (signature)
A three-way pill track (system, light, dark) on text-at-7% with an inset shadow; a blood thumb with a soft blood glow slides between the three positions in 380ms. The pressed icon turns on-blood. Each icon has its own gesture on hover or when pressed: the screen's line draws itself in, the sun's rays rotate 45 degrees, the moon tilts 18 degrees and a small star scales in. Pressing scales a button to 0.9.

### Filters
A segmented control: a text-at-7% track with 3px padding; 2.4rem segments in muted semibold; the current segment is a surface chip with the small shadow; segments press to 0.96.

### Notices
Surface row with a 16px stroke icon and the small shadow. A failure notice uses the alert tint, an accent border at 40%, an accent icon and semibold text. A failed refresh prepends the same treatment as a banner and keeps the last data.

### Charts
Inline SVG reading the same tokens: axes in hairline, labels in muted 11 to 13px Source Serif, activity columns and the key series in accent, other series in chart inks, neutral references dashed in chart ash. In the session timeline, deception bands fill with blood and carry on-blood labels; decision dots are accent with a surface ring; hovering a mark turns it accent.

### Forms and the sign-in (D-430, D-431)
Inputs are 2.75rem tall, surface-filled, with the button's border (text at 18 %) and an accent focus ring; labels are small bold muted text above the field. The sign-in is one card with the lifted shadow on the tinted ground, the wordmark in the display face and red, and a full-width primary button. The session filters are one row above the list (never inside it, so a live refresh never redraws what is being typed); active filters are red-tinted pills with a remove mark.

### 3D views (D-432 to D-434)
three.js draws only where two categories meet a count (hours by days; tactics by techniques). Bars take their colour from the tokens: amounts in one red ramp from `tint` to `accent`, severity in the badge colours (`blood`, `warn`, `chart-2`) with a legend; the top face shows the token exactly, the sides are darker shades of it, no lights. Every 3D view has a "3D / Flat" segmented switch, a flat twin, a tooltip with the value first, and a table elsewhere on the page. Tactic cards carry their most severe finding as a 3px top edge; technique rows carry it as a 3px left edge.

## Do's and Don'ts

### Do:
- **Do** write every colour once in `dashboard/tokens.py` (light and dark) and read it through `var(--…)` everywhere else, charts included.
- **Do** use accent for red text and marks and blood with on-blood for red fills; keep the dark pair at #E05252 and #B02727.
- **Do** put every status in a pill with a dot and a word.
- **Do** hold the tested floors: ink 7:1 on page, surface and sidebar; muted 4.5:1 on surface; accent 4.5:1 on surface and page; on-accent and on-blood 4.5:1; badge words 4.5:1 on their tints; chart marks 3:1 on surface.
- **Do** draw borders as 1px hairlines of the text colour at 10% and depth with the soft offset shadows; lift only what links or acts.
- **Do** right-align numeric columns and keep tabular figures.
- **Do** keep motion between 150 and 700ms (an 80ms press is the one shorter step) on the ease-out curves (cubic-bezier(0.16, 1, 0.3, 1) and cubic-bezier(0.2, 0.9, 0.25, 1)), without overshoot, and let everything rest under reduced motion.
- **Do** keep 2.75rem touch targets and a visible 2px accent focus outline.

### Don't:
- **Don't** use Salt Black Combat below the page title and the wordmark.
- **Don't** use green or amber for anything but healthy and degraded status.
- **Don't** set red text in the dark-mode blood, or fill a control with the dark-mode accent.
- **Don't** use hard offset shadows, glows on neutral surfaces, or springy, overshooting easing.
- **Don't** write a hex value or a fixed grey border in the stylesheet, a template or a chart.
- **Don't** bring back the Signal Line devices; this system replaced them.
