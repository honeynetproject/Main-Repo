---
name: Autonomous Cyber Deception Dashboard
description: The read-only lab view of the platform, drawn as one signed line from honeypot to controller.
colors:
  blood-red: "#8C0B0B"
  on-blood-red: "#FFFFFF"
  blood-mark: "#8C0B0B"
  on-blood-mark: "#FFFFFF"
  warm-paper: "#F3EEEE"
  paper-surface: "#FFFAFA"
  ink: "#1C1211"
  chart-ink: "#3B2E2C"
  chart-umber: "#6C5F5C"
  chart-ash: "#918480"
  shell: "#1C1211"
  on-shell: "#F3EBE8"
  shell-mark: "#EB4545"
  alert-tint: "#F7E7E4"
  blood-red-dark: "#EB4545"
  on-blood-red-dark: "#120C0B"
  blood-mark-dark: "#CC1F1F"
  on-blood-mark-dark: "#FFFFFF"
  night-ground: "#120C0B"
  night-surface: "#1B1312"
  night-text: "#F2EAE7"
  chart-ink-dark: "#D2C6C3"
  chart-umber-dark: "#998C89"
  chart-ash-dark: "#706461"
  shell-dark: "#0A0605"
  alert-tint-dark: "#241210"
typography:
  display:
    fontFamily: "Salt Black Combat, Georgia, serif"
    fontSize: "3rem"
    fontWeight: 400
    lineHeight: 1
    letterSpacing: "0"
  headline:
    fontFamily: "Salt Black Combat, Georgia, serif"
    fontSize: "1.65rem"
    fontWeight: 400
    lineHeight: 1.1
    letterSpacing: "0"
  title:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "1.02rem"
    fontWeight: 700
    lineHeight: 1.3
  state:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "1.15rem"
    fontWeight: 700
    lineHeight: 1.25
  figure:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "1.65rem"
    fontWeight: 700
    lineHeight: 1
    fontFeature: "tnum"
  body:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.55
    fontFeature: "tnum"
  label:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "0.84rem"
    fontWeight: 700
    lineHeight: 1.3
  mono:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "0.83rem"
    fontWeight: 400
    letterSpacing: "0"
rounded:
  tag: "4px"
  inner: "7px"
  control: "8px"
  segmented: "10px"
  panel: "12px"
  pill: "999px"
spacing:
  gap: "1.5rem"
  edge: "clamp(1rem, 4vw, 3rem)"
  measure: "84rem"
  panel-pad: "1.35rem 1.5rem 1.4rem"
  target: "2.75rem"
components:
  button-primary:
    backgroundColor: "{colors.blood-red}"
    textColor: "{colors.on-blood-red}"
    rounded: "{rounded.control}"
    padding: "0 1.15rem"
    height: "2.75rem"
  button-secondary:
    backgroundColor: "transparent"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 1.15rem"
    height: "2.75rem"
  button-secondary-hover:
    backgroundColor: "{colors.warm-paper}"
    textColor: "{colors.ink}"
  topbar:
    backgroundColor: "{colors.shell}"
    textColor: "{colors.on-shell}"
    height: "4.25rem"
  nav-link:
    backgroundColor: "transparent"
    textColor: "{colors.on-shell}"
    rounded: "{rounded.control}"
    padding: "0 0.85rem"
    height: "2.75rem"
  panel:
    backgroundColor: "{colors.paper-surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
    padding: "{spacing.panel-pad}"
  notice-alert:
    backgroundColor: "{colors.alert-tint}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
    padding: "0.85rem 1.1rem"
  filter-segment:
    backgroundColor: "transparent"
    textColor: "{colors.ink}"
    rounded: "{rounded.inner}"
    padding: "0 1rem"
    height: "2.5rem"
  filter-segment-active:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.warm-paper}"
  label-pill:
    backgroundColor: "transparent"
    textColor: "{colors.ink}"
    rounded: "{rounded.pill}"
    padding: "0.15rem 0.65rem"
  table-header:
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    padding: "0.65rem 0.75rem"
---

# Design System: Autonomous Cyber Deception Dashboard

## Overview

**Creative North Star: "The Signal Line"**

The dashboard reads like Swiss transit information signage set in the owner's faces. The platform is one signed line, honeypot to classifier to agent to controller, every station showing its recorded state, with the Safety Guard as a separate watch station on the same sign. The visitor reads the line first and knows whether the agent acts or only observes and whether anything was contained; the rest of each screen is a disciplined 12-column board of tables, figures and short facts. It deliberately refuses the category's grid of equal status cards.

The material is warm paper (or warm night) with a red-brown undertone, an ink top bar as the shell, strong 2px ink rules under page heads and table heads, and panels that sit one tonal step above the ground on a hairline and a soft shadow. Colour is nearly absent: text is one solid ink in each mode and hierarchy comes from size, weight and the display face. One blood red carries all the meaning colour has, and only for the platform's live path and what the platform did.

Density is monitoring-grade but projector-legible: tabular figures, right-aligned numbers, plain words first with the codes folded under "Technical details". Light, dark and system modes are all first-class.

**Key Characteristics:**
- One blood-red accent, reserved for the live path and the platform's own actions; the attacker's record stays in ink.
- An ink top bar shell with a brighter blood-red mark for the current tab and focus.
- The Signal Line: station rings on a thick track, dashed where nothing flows, vertical on phones.
- One 12-column grid; panels on a hairline border with a soft offset shadow, 12px corners.
- Display face (Salt Black Combat) for page and section titles only; Source Serif 4 for everything else; tabular figures throughout.
- Motion is short (120-200 ms) and eases out; everything rests under reduced motion.

## Colors

A warm near-monochrome of ink on red-brown paper, with one blood red that means "the platform is doing this". Every colour is written once in `dashboard/tokens.py` (LIGHT and DARK sets) and reaches CSS only as custom properties (`--bg`, `--surface`, `--text`, `--accent`, `--on-accent`, `--blood`, `--on-blood`, `--chart-1..3`, `--shell`, `--on-shell`, `--shell-mark`, `--tint`, plus the derived `--border`).

### Primary
Blood red has two jobs, split into two tokens so dark mode can stay blood red in graphics while its text red stays legible. In light mode both are the same deep arterial red.
- **Blood Red, text** (`--accent`; light: blood-red; dark: blood-red-dark): red that must be read as text or carries a label: the alert state word, "contained" status words, failure chips and icons, the platform key number, the primary button fill, focus outlines, selection and caret. Dark mode lifts it to a brighter red so it holds 4.5:1 on night surfaces.
- **On Blood Red** (`--on-accent`; on-blood-red / on-blood-red-dark): the primary button label.
- **Blood Mark, graphics** (`--blood`; light: blood-mark; dark: blood-mark-dark): the deeper red of marks that need only 3:1: the Signal Line's rings and live track, the contained status dot, the key chart series, deception bands and applied-decision marks on the session timeline, platform bar fills.
- **On Blood Mark** (`--on-blood`; on-blood-mark / on-blood-mark-dark): text on a blood-mark fill (deception band labels) and the alert ring's centre pip.

### Secondary
- **Shell Mark** (shell-mark): the brighter red used only inside the ink top bar: the current tab's underline and icon, the pressed theme button, focus outlines in the bar. Same value in both modes (4.7:1 or better on the shell); it equals dark mode's text red.

### Neutral
- **Warm Paper** / **Night Ground** (warm-paper / night-ground): the page ground. Also the hover fill of a secondary button and a filter segment.
- **Paper Surface** / **Night Surface** (paper-surface / night-surface): panels, the Signal Line card, notices, folded technical details. One step from the ground (contrast between 1.0 and 1.3, tested), never a box on a contrasting ground.
- **Ink** / **Night Text** (ink / night-text): all text, the 2px head and table rules, secondary button borders, label pills, the active filter segment fill, the "active" status dot. One solid colour per mode.
- **Hairline** (derived, not a primitive): the text colour at 8% (`BORDER_ALPHA = 0.08`) over the surface (`color-mix(in srgb, var(--text) 8%, transparent)`). Panel borders, table row dividers, list dividers, bar tracks.
- **Chart Ink / Umber / Ash** (chart-ink, chart-umber, chart-ash and their -dark pairs): the attacker's record in charts (columns, command ticks, bar fills), the neutral comparison series (umber, dashed), axes, idle/off rings and the dashed no-flow segment (ash). Each holds 3:1 on the surface.
- **Shell** / **On Shell** (shell, shell-dark, on-shell): the ink top bar and its text; inactive tabs and meta at `on-shell` 74%.
- **Alert Tint** (alert-tint / alert-tint-dark): the fill of a failure notice and the stale-connection banner, bordered with blood red at 45%.

### Named Rules
**The Who-Did-It Rule.** Blood red (text or mark) marks only what the platform did or its live path: a deception applied, a block, a containment, a failure to notice. What the attacker did (sessions, commands, intent labels, activity columns) stays in ink and the chart greys. If a red mark describes the attacker, it is wrong.

**The One Ink Rule.** Text is one solid colour in each mode. Hierarchy comes from size, weight and the display face, never from grey text.

**The Single Source Rule.** `dashboard/tokens.py` is the only file that writes a colour; stylesheets, templates and SVG charts read `var(--…)` only.

**The Tested Contrast Rule.** Body text holds 7:1 on ground and surface, accent text and the primary button label 4.5:1, chart marks 3:1 on the surface (asserted in `tests/unit/test_phase16_dashboard.py`). The blood mark is held to the graphics floor (3:1 on the surface; dark measures 3.29:1). A new colour lands only with its contrast test.

**The Text-Red, Mark-Red Rule.** Red that is read (words, icons, button fills with labels) uses `--accent`; red that is drawn (rings, tracks, bands, series, dots) uses `--blood`. Never set text in `--blood`.

## Typography

**Display Font:** Salt Black Combat (with Georgia, serif)
**Body Font:** Source Serif 4, variable 200-900, roman and italic (with Georgia, serif)
**Label/Mono Font:** system monospace stack (ui-monospace, SFMono-Regular, Menlo, Consolas) for IDs, hashes, IPs and commands only

**Character:** A blackletter display voice over a sober, highly legible text serif. Both faces are the owner's binding choice and are served as local files. The display face is loud enough to carry a page title on a projector; everything that must be read carefully sits in Source Serif with tabular figures.

### Hierarchy
- **Display** (400, 3rem, line-height 1; 2rem under 40rem): page titles (`h1`) only, balanced wrap, above a 2px ink rule.
- **Headline** (400, 1.65rem, 1.1): panel and section headings (`h2`) in the display face.
- **Title** (700, 1.02rem, 1.3): sub-section headings (`h3`) in Source Serif.
- **State** (700, 1.15rem, 1.25; 1.05rem on narrow screens): a station's state word on the Signal Line and sign-row values.
- **Figure** (700, 1.65rem, line-height 1, tabular): key numbers, label beneath in 0.85rem 600.
- **Body** (400, 1rem, 1.55, tabular figures on): running text; summaries at 1.2rem capped at 68ch, fine print 0.92rem capped at 72ch, station facts capped at 28ch.
- **Label** (700, 0.84rem): table headers, definition terms, guide words (600, 0.88rem). Sentence case, no tracking.
- **Mono** (400, 0.83rem): technical identifiers; never wraps inside tables, wraps anywhere elsewhere.

### Named Rules
**The Display-For-Titles Rule.** Salt Black Combat sets `h1`, `h2` and the brand name only. Figures, states, labels and tables are Source Serif.

**The Tabular Figures Rule.** `font-variant-numeric: tabular-nums` is on for the whole body; numeric columns align right.

## Layout

One centred measure (84rem) with a fluid side edge (`clamp(1rem, 4vw, 3rem)`) and a single 24px gap (1.5rem) between every panel, row and column. Every screen sits on one 12-column grid: Overview pairs Latest sessions (8 columns) with a 4-column stack (Activity, What attackers were after); the guide uses 4/8 legend rows; Agent and Session use 7/5 and 6/6 splits. The session story uses a fluid column beside a 20rem sticky side panel (sticky at 5.5rem under the bar).

Page heads end on a 2px ink rule with 1.5rem below it; the Signal Line card runs full width directly under the title and any attention notices. Interactive targets are at least 2.75rem tall throughout.

Responsive behaviour:
- **Below 72rem:** all spans collapse to 12 columns; the side stack becomes two columns; the Safety Guard station drops to its own full-width row under a dashed rule; the story side panel stops being sticky.
- **Below 60rem:** the top bar wraps; the tabs take a full row and scroll horizontally.
- **Below 40rem (phones):** the top bar is static and compact (tab icons hidden, update time hidden, tab row masked with a right-edge fade); the Signal Line turns vertical (rings in a column, the track drawn downward between stations, dashed where nothing flows); tables stack into labelled rows (the sessions table into a four-area card: when/status, source/duration/commands, intent); wide charts scroll inside a container with a 2rem right-edge fade (line chart min 32rem, timeline min 57.5rem); panels pad 1.1rem 1rem; definition lists go single-column.

### Named Rules
**The One Grid Rule.** Every block spans columns of the same 12-column grid with the same 1.5rem gap. No ad-hoc widths, no second gutter.

## Elevation & Depth

A hybrid of tonal layering and one soft shadow. Surfaces sit one tonal step above the ground, outlined by a hairline (text at 8%), with a soft offset shadow tinted from the text colour so it works in both modes. There is one resting level and one lifted level; nothing floats higher. The top bar separates from the page by its ink fill and a 1px on-shell line, not a shadow. Print drops all shadows.

### Shadow Vocabulary
- **Rest** (`box-shadow: 0 1px 2px color-mix(in srgb, var(--text) 7%, transparent), 0 14px 32px -22px color-mix(in srgb, var(--text) 30%, transparent)`): panels, the Signal Line card, the filter control, folded technical details.
- **Lift** (`box-shadow: 0 2px 4px color-mix(in srgb, var(--text) 8%, transparent), 0 18px 36px -20px color-mix(in srgb, var(--text) 36%, transparent)`): a hovered button only.

### Named Rules
**The One Step Rule.** Depth is one surface step lighter than the page, a hairline and the rest shadow. No nested cards, no hard offset shadows, no glows.

## Shapes

Gently rounded, rectilinear signage. Panels, notices and the details fold use 12px corners; buttons, tabs and focus targets 8px; the segmented filter and theme switch an outer 10px with 7px inner segments; the evidence tag and focus ring 4px. Intent labels are full pills (999px) with a 1px ink outline. Station rings are perfect circles on a straight 6px track. Rules are structural: 2px ink under page heads, table heads, sign rows and the story list; 1px hairlines between rows. Chevrons are drawn from two 2px borders rotated 45 degrees, not glyphs; all icons are inline stroke SVG (1.5-1.7 stroke, round caps).

## Components

### Buttons
Two only, solid and confident.
- **Shape:** gently rounded (8px), at least 2.75rem tall, padding 0 1.15rem, 0.95rem bold.
- **Primary:** blood-red (text red) fill and border, on-blood-red label. Reserved for the one platform action on a screen (download the PDF report).
- **Secondary:** transparent with a 1px ink border and ink label.
- **Hover / Focus:** lifts 1px with the lift shadow; secondary fills with the ground, primary darkens toward ink (88% accent); press returns to 0 and scales to 0.98. Focus is a 2px blood-red outline offset 3px. 150 ms ease-out.

### Chips (status and labels)
- **Status dot:** an inline 0.55rem dot before a bold status word. Closed: ash dot. Active: ink dot with a 3px ink halo at 16%. Contained: blood-mark dot and text-red word (the platform acted). Timed out: hollow ash ring.
- **Failure chip:** blood-red bold word with a stroke icon, e.g. a block that failed.
- **Intent labels:** ink-outlined pills, 0.9rem 600, sentence case; never coloured, because they describe the attacker.

### Cards / Containers
- **Corner Style:** 12px.
- **Background:** paper surface (night surface in dark).
- **Shadow Strategy:** the rest shadow (see Elevation & Depth).
- **Border:** 1px hairline.
- **Internal Padding:** 1.35rem 1.5rem 1.4rem (1.1rem 1rem on phones). The head row carries the display-face heading left and bold guide words (the time span) right, baseline-aligned.

### Notices
- **Default:** surface, hairline, 12px, stroke icon, 0.98rem.
- **Alert:** alert-tint fill, blood-red border at 45%, bold text, blood-red icon. The stale-connection banner uses the same treatment and keeps the last data visible.

### Navigation
- **Top bar:** ink shell, 4.25rem, sticky (static on phones). Brand name left in the display face; the four screens as tabs; the evidence tag (LAB or SIM, outlined 4px), update time and a three-way theme switch (System, Light, Dark) right.
- **Tabs:** stroke icon plus word, on-shell at 74% at rest; hover fills on-shell at 9%; the current tab is full on-shell, bold, with a 2px shell-mark underline offset 0.55em and a shell-mark icon.
- **Filters:** one segmented control on the surface (10px outer, 7px segments, 2.5rem tall); the current segment is filled ink with paper text.
- **Links:** the "more" link is bold with a drawn chevron that moves 3px on hover; session rows are whole-row links (row-link with a stretched hit area) whose underline appears on row hover.

### Tables
- **Header:** 0.84rem bold, a 2px ink rule beneath; no fills, no zebra.
- **Rows:** 0.65rem 0.75rem cells, hairline dividers, first and last columns flush to the panel edge; hover tints the row with ink at 4%.
- **Figures:** numeric columns right-aligned, tabular; IPs and IDs in mono, never wrapped.
- **Phone:** headers move off-screen and each cell shows its `data-label`; the sessions table becomes a four-area card.

### Charts
Inline SVG from `dashboard/charts.py` in Source Serif 11px. The attacker's record draws in chart ink (columns, command ticks, bar fills); comparisons in umber dashed (1.5px, 4 3); axes in ash. The platform's series draws in the blood mark (2.75px line), as do deception bands and applied decisions on the session timeline, and the bar fills in a "platform" chart. Hovering a timeline step strokes it in text red. Every chart carries its evidence label ([LAB] or [SIM]) in its caption.

### The Signal Line (signature)
The full-width card that opens the Overview: four connected stations (Honeypot, Classifier, Agent, Controller) and the Safety Guard as a separate station behind a 1px dashed divider. Each station is a 1.75rem ring with a 6px border on a 6px track, then the station name (0.95rem 600), its state word (state type) and one fact (0.94rem, max 28ch), optionally an italic flow note.
- **Ring kinds:** live (blood-mark ring, surface centre); degraded (half blood mark, half ash, rotated 45 degrees); idle (ash ring); off (ash ring, ash fill); alert (blood-mark ring with a filled blood-mark centre and an on-blood pip, state word in text red).
- **Flow:** a solid blood-mark segment where the platform's line carries data; a thinner (4px) dashed ash segment where nothing flows (for example agent to controller in shadow mode). The Safety Guard has no incoming segment: it watches the honeypot on its own.
- **Live refresh:** the card updates in place; ring colour changes ease over 200 ms.
- **Phone:** vertical, with the track drawn downward from each ring to the next.

### Motion
State changes run 120-200 ms on `cubic-bezier(0.16, 1, 0.3, 1)` (ease-out): colour and background 180 ms, buttons 150 ms, theme press 120 ms, rings and folds 200 ms. Buttons lift 1px and press to 0.98. Under `prefers-reduced-motion: reduce` every transition collapses to 0.01 ms and button lift is removed.

## Do's and Don'ts

### Do:
- **Do** keep blood red for the live path and for what the platform did (deception applied, block, containment, failed block); draw the attacker's record in ink and the chart greys.
- **Do** write every colour in `dashboard/tokens.py` for both LIGHT and DARK and read it through `var(--…)`; add its contrast assertion (text 7:1, accent and button label 4.5:1, chart marks 3:1).
- **Do** place every block on the one 12-column grid with the 1.5rem gap.
- **Do** put a 2px ink rule under page heads and table heads, and right-align tabular figures.
- **Do** use the hairline border plus the rest shadow for every panel, at 12px corners.
- **Do** keep transitions within 120-200 ms ease-out, and let everything rest under reduced motion.
- **Do** give phones the vertical line, stacked labelled tables, and scrolling charts with an edge fade.

### Don't:
- **Don't** colour intent labels, attacker commands or session activity in blood red.
- **Don't** use grey text for hierarchy; text is one solid colour per mode.
- **Don't** lay status out as a grid of equal status cards; the platform's state belongs on the Signal Line.
- **Don't** set figures, states, labels or tables in Salt Black Combat.
- **Don't** use hard offset shadows, nested cards or glows.
- **Don't** add a second accent hue, or use the shell mark outside the ink top bar.
