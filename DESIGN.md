---
name: tracemelt
description: "A blue, Mulish observability console with liquid-glass navigation."
colors:
  bg: "#061426"
  panel: "#0b213a"
  raise: "#153552"
  ink: "#edf5ff"
  ink-2: "#b3cbe3"
  ink-3: "#98b3ce"
  focus: "#a4d4ff"
  edge: "#234561"
  err: "#ff8d94"
  warn: "#e7c283"
  ok: "#9fcebd"
  s1: "#9dcefa"
  s2: "#88d3cf"
  s3: "#e6c393"
  s4: "#b6cfa0"
  s5: "#d9b7cc"
  s6: "#b9c6ec"
  chart-grid: "#213b54"
  table-head: "#102b47"
  table-stripe: "#0d2641"
  table-hover: "#153451"
  range-selected: "#315a7d"
typography:
  display:
    fontFamily: "Mulish, system-ui, sans-serif"
    fontSize: "clamp(26px, 2.7vw, 38px)"
    fontWeight: 750
    lineHeight: 1.22
    letterSpacing: "-0.025em"
  headline:
    fontFamily: "Mulish, system-ui, sans-serif"
    fontSize: "21px"
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: "-0.015em"
  body:
    fontFamily: "Mulish, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 500
    lineHeight: 1.5
  nav:
    fontFamily: "Mulish, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 600
    lineHeight: 1.5
  label:
    fontFamily: "Mulish, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 650
    lineHeight: 1.5
  code:
    fontFamily: "ui-monospace, 'SF Mono', Menlo, Consolas, monospace"
    fontSize: "12.5px"
    lineHeight: 1.6
rounded:
  sm: "6px"
  md: "8px"
  lg: "12px"
  xl: "16px"
  data-surface: "14px"
  selection: "9px"
spacing:
  control-gap: "6px"
  field-gap: "8px"
  tool-gap: "10px"
  compact: "12px"
  regular: "16px"
  cell-inline: "20px"
  panel: "22px"
  metrics-gap: "28px"
  gutter: "clamp(20px, 3.2vw, 48px)"
components:
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.bg}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
  button-secondary:
    backgroundColor: "{colors.raise}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
  button-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "8px 12px"
  input:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "9px 12px"
  navigation:
    backgroundColor: "rgb(19 47 75 / .84)"
    textColor: "{colors.ink-2}"
    rounded: "{rounded.xl}"
    padding: "10px 18px"
  metric-panel:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.ink}"
    rounded: "{rounded.data-surface}"
    padding: "22px"
  data-table:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.ink}"
    rounded: "{rounded.data-surface}"
  failure:
    textColor: "{colors.err}"
---
# Design System: tracemelt

## Overview

**Creative North Star: "Blue telemetry, glass navigation"**

tracemelt is an operational observability console. The user explicitly selected blue surfaces, Mulish typography and liquid-glass navigation. “Blue telemetry, glass navigation” is an inferred descriptive name for that implemented system, not a metaphor chosen by the user.

The navigation is the translucent foreground layer; telemetry sits on near-opaque blue surfaces with pale text. Density supports scanning real service names, aligned numbers and correlated records. Failure colors remain semantic, while service colors keep identities consistent across tables, charts and waterfalls.

**Key Characteristics:**
- Self-hosted Mulish for headings, controls and prose.
- Glossy navigation above readable, near-opaque telemetry.
- Tonal tables, tabular numbers and explicit error marks.
- Responsive overflow and solid, reduced-motion fallbacks.

The normative tokens above describe the current React implementation in `api/ui/src/styles.css`, with actual shadcn primitive variants in `api/ui/src/components/ui/`. The descriptive names and named rules are documentation inferences from those artifacts. `PRODUCT.md` supplies product constraints; `.impeccable/surfaces/react-ui.md` records the approved direction. Unused library defaults are not house patterns.

## Colors

The client-requested blue palette moves from midnight ground through ocean-blue panels to pale blue ink. Token values in the frontmatter are normative.

### Primary

- **Midnight ground** (`bg`): page background, JSON wells and chart tooltip ground.
- **Ocean panel** (`panel`): table, field and metric-container surface.
- **Raised blue** (`raise`): selected metric, secondary action and expanded-span interaction surface.
- **Navigation blue** (`navigation.backgroundColor`): translucent navigation material; its solid fallback uses `table-head`.
- **Steel selection** (`range-selected`): active time range.
- **Ice focus** (`focus`): keyboard focus, trace jumps and selected sorting marks.

### Secondary

- **Coral failure** (`err`), **sand warning** (`warn`) and **sea-glass healthy** (`ok`): semantic status vocabulary. Healthy is available in the runtime tokens; ordinary successful trace rows currently say `ok` in muted ink.
- **Service series** (`s1` through `s6`): consistent service identity marks and chart lines. These are data colors rather than additional brand accents.

### Neutral

- **Pale ink**, **supporting ink** and **muted ink** (`ink`, `ink-2`, `ink-3`): primary content, secondary content and tertiary metadata respectively.
- **Blue edge** (`edge`): shadcn semantic border/input alias, not a border to apply to every table cell.
- **Chart grid** (`chart-grid`): real chart reference lines.
- **Table head**, **alternate row** and **interactive row** (`table-head`, `table-stripe`, `table-hover`): table structure through tone.

**The Semantic Color Rule.** Use coral for failures and warning/healthy colors for their actual states. Service-series colors identify services, not severity.

## Typography

**Display Font:** Mulish, with system-ui and sans-serif fallbacks.  
**Body Font:** Mulish, with the same fallback stack.  
**Label/Mono Font:** Mulish for labels; the system monospace stack only for code and attributes.

The self-hosted variable font supports weights from 200 to 1000. It is served from `api/ui/public/fonts/Mulish-VF.woff2` with `font-display: swap`; the adjacent OFL file carries its license. No font CDN is required.

### Hierarchy

- **Display:** the frontmatter display role is the operational page heading, not a marketing hero. Mobile headings resolve to (27px) below the narrow breakpoint.
- **Headline:** section headings use the headline role; narrow screens reduce them to (19px). Chart-panel titles use (17px), weight (700).
- **Body:** the body role carries prose. Tables and route links use (14px); table content retains the body weight unless a link or label increases it.
- **Label:** table headers use the label role; field labels use (12px) or (13px). Freshness and chart help use (12px). Sentence case predominates; severity is uppercase because it is a log value.
- **Code:** attributes use the code role. JSON editors use (13px/1.6). Counts, duration, timestamps and chart values use tabular figures without becoming monospace.
- **Wordmark:** Mulish at (25px), weight (850), line-height (1.2), tracking (-0.035em); narrow navigation uses (23px). This is an identity exception within the same family.

**The Single Type Voice Rule.** Use Mulish throughout the interface. Reserve the system monospace stack for identifiers, attributes and editable JSON.

## Layout

The main content is centered at a maximum width of (1600px), with fluid horizontal gutters defined by the gutter token and desktop top/bottom padding of (38px/80px). Navigation has its own maximum width of (1504px). This is an application workspace; its first viewport can carry multiple working sections.

The spacing vocabulary above records reused gaps and insets rather than a fabricated uniform scale. Tables use (20px) horizontal cell insets, (14px) vertical body insets and a (49px) header row. Narrow screens reduce cell horizontal insets to (16px). Wide content scrolls in its own table container.

Metrics use a (180px–260px) selector column and a flexible data panel, with the metrics-gap token between them. The desktop selector has a viewport-relative maximum height (`calc(100dvh - 250px)`) and its own vertical scroll, so a long metric list does not stretch the page. At (900px) and below, the sidebar is hidden and a labeled native Metric select appears above the panel; stored counters remain visible as disabled options in their own group. Chart height is (330px), reduced to (280px) below (600px). Management forms use three columns, two below (900px), then one below (600px).

At (1300px) and below, navigation routes occupy their own second row and can scroll horizontally if needed. At (600px) and below, the wordmark, utilities and routes occupy three rows; routes wrap into a four-column grid so every available destination stays visible. Outer navigation gutters become (12px). Buttons, range controls, route links and selects have a (44px) minimum height at this size. Inputs retain their implemented (40px) minimum height.

The waterfall retains a (560px) minimum width and scrolls horizontally. It aligns names, durations and span lanes on one grid; the name column scales from (210px) to (380px), then becomes (190px) below (900px).

## Elevation & Depth

Depth comes primarily from tonal surfaces. Navigation is the single glass layer, using blur (20px), saturation (1.18), a translucent blue fill and a directional top sheen over actual scrolling content. It has a small cast shadow; telemetry panels and buttons remain without box shadows.

### Shadow Vocabulary

- **Navigation material:** `inset 0 1px 0 rgb(207 231 255 / .54), inset 1px 0 0 rgb(150 193 233 / .14), inset -1px 0 0 rgb(150 193 233 / .14), 0 3px 5px rgb(2 11 24 / .16)`.
- **Route selection sheen:** `inset 0 1px 0 rgb(201 227 255 / .23)`.
- **Time selection sheen:** `inset 0 1px 0 rgb(210 235 255 / .24)`.
- **Tooltip separation:** `0 2px 6px rgb(0 8 17 / .35)`.

The page has one seamless vertical blue fade over its top (460px), resolving from table-head blue through a deeper blue into the page ground. It does not restart as a separate atmosphere band for every route. Reduced transparency and missing backdrop-filter support use the opaque table-head surface. Forced colors restore explicit navigation and selection outlines.

**The Material Boundary Rule.** Glass belongs to navigation. Keep telemetry tables, charts and editors on near-opaque surfaces.

## Shapes

Corners are gently curved, with the exact primitive scale and named exceptions in the frontmatter. Controls use the medium radius; data surfaces use the data-surface radius; desktop navigation uses the extra-large radius. Mobile navigation becomes (13px). Route selection and tooltips share the selection radius.

Service identifiers are bare narrow marks (7px × 14px, radius 3px); chart legend marks are (16px × 3px). Failure marks are bare custom SVGs alongside readable text. Span bars have a square start and softly curved finish (`0 4px 4px 0`); a coral stripe adds error meaning without replacing service identity. These marks encode real data and are not decorative accent bars on cards.

## Components

### Buttons

Direct, steady shadcn primitives. Default save/create actions use pale ink as their fill with midnight text. Secondary search/retry/copy actions use raised blue and pale text. Ghost actions use a transparent ground and tonal hover fill. Actual default and secondary buttons use (8px 16px) padding; small ghost actions use (12px) horizontal padding. All use weight (700), a desktop minimum height of (38px), and no resting or hover shadow. Default hover reduces fill opacity to (90%); secondary hover to (80%). Ghost hover uses raised blue at (50%) in the app’s dark theme. Disabled variants reduce opacity to (50%) and suppress pointer actions.

Hover transitions change fill and text over (150ms). Keyboard focus is a (2px) ice outline offset by (3px), without the library’s default ring shadow. Buttons do not lift or scale.

### Cards / Containers

The actual metric panel is the canonical container, rather than the unused generic Card library export. Its frontmatter token provides surface, radius and desktop padding; below (600px), padding becomes (18px 12px). Tables and waterfalls use the same data-surface curvature. Expanded span details use midnight ground with (18px) padding and (10px) corners. Management editor panels use the large radius and (16px 20px) padding. No blanket panel border or elevation is applied.

### Inputs / Fields

Fields use the input token, no border or shadow, a (40px) minimum height and opaque muted-ink placeholders. Filter search width is capped at (360px), then becomes full-width below (600px). Focus uses the shared ice outline. Native selects preserve native selection behavior, dark color scheme, at least (160px) width and extra right inset. JSON editors remain resizable, use midnight ground and a (240px) minimum height. Invalid and disabled behavior comes from the underlying shadcn primitive; do not invent an additional error palette.

### Navigation

A sticky, contained glass surface carries the wordmark, real route anchors and range controls. Links are supporting ink, becoming pale ink on hover and on the current route. A rounded, translucent selection surface slides behind the current link over (260ms) with `cubic-bezier(.22, 1, .36, 1)`; link color transitions take (140ms). Time ranges use solid steel-blue selection, readable labels and `aria-pressed`. From (601px) through (1300px), routes occupy a horizontally scrollable second row. At (600px) and below, they wrap into four columns; the moving selection surface is hidden and the current link receives the same tonal blue fill directly. Reduced motion removes transitions without hiding controls.

### Tables

shadcn semantic table elements supply structure and horizontal overflow; TanStack Table supplies actual sorting. Headers are supporting ink on table-head blue, alternate rows use the stripe tone, and hover/focus-within use the interactive row tone. Numeric columns align right. Header buttons have real sort behavior, `aria-sort` and a small directional mark. Long message content wraps; identity and duration cells retain their readable intrinsic widths. Empty rows contain explicit text. A ResizeObserver checks both the table and its container: only actual overflow makes the container a focusable, labeled region and shows “Scroll horizontally to see all columns.” The hint is absent when all columns fit.

### Status and Service Identity

Status is text plus semantic color, with a bare custom failure/warning mark when appropriate. It is not enclosed in a pill. A service’s color is consistent across its name, legend, line and span bar. These are categorical data encodings; always retain the service name.

### Charts and Waterfalls

Recharts renders linear service lines at (2px), with a table alternative and keyboard-accessible value inspection. Chart reference lines use the dedicated chart-grid token. Tooltip styling uses midnight ground, the selection radius, (12px 14px) padding and the tooltip shadow. Tooltip series labels and values have an explicit (16px) gap so long labels do not meet their numbers. Line animations are disabled so data is available immediately; absent samples are not joined across gaps. Span rows are real expandable buttons, with tonal hover/expanded states, nested detail attributes and a shared pointer cursor across lanes.

## Do's and Don'ts

### Do:
- **Do** use the current CSS custom properties as the runtime source of truth.
- **Do** keep numeric columns aligned and use tabular figures for durations, counts and times.
- **Do** pair failure color with a mark or explicit text.
- **Do** keep the selected route and time range readable without motion or transparency.
- **Do** preserve horizontal scrolling for tables and waterfalls when their data cannot fit; show the table hint and focusable region only on overflow.
- **Do** keep content visible by default and provide the chart’s table alternative.

### Don't:
- **Don't** add glass to telemetry containers or use shadows to elevate every panel.
- **Don't** replace the approved Mulish and blue identity with a marketing-page font or palette.
- **Don't** treat the service-series palette as a set of decorative brand accents.
- **Don't** infer customer evidence or product capabilities from component preview data.
- **Don't** turn this operational layout into a landing-page hero, pricing or testimonial template.
