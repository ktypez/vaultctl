---
name: vaultctl console
description: A clean, minimal operator console for the vaultctl store and gateway.
colors:
  bg: "#f5f6f8"
  surface: "#ffffff"
  surface-2: "#f2f4f7"
  surface-3: "#e9ecf1"
  border: "#e3e6ec"
  border-strong: "#ccd2db"
  text: "#151820"
  muted: "#5b6472"
  faint: "#647080"
  accent: "#4f46e5"
  accent-hover: "#4338ca"
  accent-weak: "#eeeffe"
  on-accent: "#ffffff"
  ok: "#157347"
  ok-weak: "#e4f5ea"
  warn: "#946200"
  warn-weak: "#fcf3d6"
  danger: "#c0362c"
  danger-weak: "#fbe9e7"
  info: "#0b6bcb"
  info-weak: "#e7f1fd"
typography:
  display:
    fontFamily: "Space Grotesk, Sarabun, system-ui, sans-serif"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.01em"
  body:
    fontFamily: "Sarabun, system-ui, -apple-system, 'Segoe UI', sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "Sarabun, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 600
  mono:
    fontFamily: "DM Mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "13.5px"
    fontWeight: 500
rounded:
  sm: "7px"
  md: "10px"
  lg: "14px"
  pill: "999px"
spacing:
  xs: "6px"
  sm: "10px"
  md: "18px"
  lg: "28px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.md}"
    padding: "8px 13px"
  button-primary-hover:
    backgroundColor: "{colors.accent-hover}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.md}"
    padding: "8px 13px"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.md}"
    padding: "8px 13px"
  button-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.muted}"
    rounded: "{rounded.md}"
    padding: "8px 13px"
  card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.lg}"
    padding: "18px"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.md}"
    padding: "9px 11px"
  badge:
    backgroundColor: "{colors.surface-3}"
    textColor: "{colors.muted}"
    rounded: "{rounded.pill}"
    padding: "4px 8px"
  nav-item-active:
    backgroundColor: "{colors.accent-weak}"
    textColor: "{colors.accent}"
    rounded: "{rounded.md}"
    padding: "9px 10px"
---

# Design System: vaultctl console

## Overview

**Creative North Star: "The Night Desk"**

A calm operator's desk in a dim room. The console is a working surface, not a
showcase: the chrome recedes into neutral greys so the credentials, decisions and
timestamps are the only things that carry colour. Every element sits flat on a
hairline grid; the one violet accent appears where action or attention is
required and nowhere else. Nothing is decorative, because on this surface a
decoration is a distraction from a decision.

The system is built for a single operator who already knows the tool — the same
person who uses the `vaultctl` CLI. That sets the density: compact tables, plain
labels, no onboarding gloss, no empty flourish in a card that has something to
say. Confidence comes from consistency and from precise, honest state, not from
volume. Light and dark are peers, not a default and an afterthought: one token
set drives both, so a request held for approval reads the same at noon and at
midnight.

This is an **Operate** surface, where ambition shows up as precision and
restraint. It rejects the incumbents it replaced: a decorative illustrated
backdrop, a third-party UI kit, and heavy resting shadows. There is no scenery
behind the vault.

**Key Characteristics:**
- Neutral grey ground; a single violet accent carrying all emphasis.
- Flat at rest — 1px hairline borders plus a soft ambient shadow, nothing more.
- One token set, two equal themes (light and dark).
- Compact, scannable density for a repeat operator.
- Machine values (entry names, tokens, timestamps) in monospace.
- Self-hosted assets only — the strict same-origin CSP is a hard constraint.

## Colors

A near-neutral grey palette with one violet accent and four semantic signals;
both themes expose the same token roles, so a component never branches on theme.

### Primary
- **Signal Violet** (#4f46e5 light / #8b87f5 dark): the accent for the primary
  action, the active nav item, links and focus rings. It appears in the brand
  mark, and — every eight seconds — on the pending-approval count. It is the only
  colour used for emphasis; state changes that are not the operator's to act on
  use semantic colours instead.

### Neutral
- **Desk Grey** (#f5f6f8 light / #0d1016 dark): the page ground, `--bg`. In dark
  it is near-black, so the room falls away and only surfaces glow.
- **Panel** (#ffffff light / #151a22 dark): the resting surface for cards, the
  sidebar, the topbar, inputs — `--surface`.
- **Panel Low / Panel High** (#f2f4f7 / #e9ecf1 light, #1b212a / #232b36 dark):
  the two recessed tones, `--surface-2` for hovers and segmented tracks,
  `--surface-3` for counts and neutral pills.
- **Hairline** (#e3e6ec light / #262e39 dark): the 1px divider that separates
  every surface; `--border`.
- **Hairline Strong** (#ccd2db light / #38424f dark): the visible edge on inputs
  and secondary buttons; also the scrollbar thumb; `--border-strong`.
- **Ink** (#151820 light / #e7ebf1 dark): primary text, `--text`.
- **Muted Ink** (#5b6472 light / #9aa4b3 dark): labels, secondary copy, `--muted`.
- **Faint Ink** (#647080 light / #828d9c dark): hints, table headers, timestamps,
  `--faint`.

### Semantic (each with a `-weak` wash for badges and callouts)
- **Verified Green** (`--ok` #157347, wash `--ok-weak` #e4f5ea): active
  principals, successful decisions, "unlocked".
- **Caution Amber** (`--warn` #946200, wash `--warn-weak` #fcf3d6): held
  requests, "needs approval", anything waiting on the operator.
- **Halt Red** (`--danger` #c0362c, wash `--danger-weak` #fbe9e7): denial,
  revoke, destructive confirm, error toasts.
- **Info Blue** (`--info` #0b6bcb, wash `--info-weak` #e7f1fd): neutral system
  notices — the connect card, "gateway not connected".

### Named Rules
**The One Voice Rule.** The accent is the only colour used for emphasis, and it
covers roughly ≤10% of any given screen. Its rarity is what makes it read as
"act here" rather than "here is a colour".

**The Theme Parity Rule.** Every colour is a token with a light and a dark value.
Components consume `var(--…)` and never test the theme. A raw hex outside this
list is a bug.

## Typography

**Display Font:** Space Grotesk (with Sarabun, system-ui, sans-serif)
**Body Font:** Sarabun (with system-ui, -apple-system, Segoe UI, sans-serif)
**Label/Mono Font:** DM Mono (with ui-monospace, SFMono-Regular, Menlo, Consolas)

**Character:** Space Grotesk gives headings an engineered, slightly technical
edge; Sarabun carries both Thai and Latin body copy cleanly at small sizes; DM
Mono sets every machine-produced value apart from human text — entry names,
tokens, signatures, timestamps. All three are self-hosted under `public/fonts`
because the CSP forbids webfont CDNs.

### Hierarchy
- **Display** (Space Grotesk 700, 22px page titles / 20px auth title, line-height
  1.2, letter-spacing -0.01em, `text-wrap: balance`): one per view, the page
  title only.
- **Headline** (Space Grotesk 700, 16px, line-height 1.2): topbar title, modal
  titles, the brand name.
- **Title** (Space Grotesk 700, 15px, line-height 1.2): card headers.
- **Body** (Sarabun 400, 15px base, line-height 1.5, `text-wrap: pretty`): all
  prose and table cells; secondary copy drops to 13–14px in `--muted`.
- **Label** (Sarabun 600, 13px): field labels and form legends.
- **Mono** (DM Mono 500, 13–13.5px): entry names, capability placeholders,
  counts, key/value data.
- **Micro-label** (Sarabun 600, 11px, uppercase, letter-spacing 0.06–0.08em,
  `--faint`): table headers and nav group labels.

### Named Rules
**The Monospace-For-Machines Rule.** Anything the machine produced or will parse
— an entry name, a `vct_…`/`vlt_…` token, an id, a timestamp, a count — is set
in DM Mono. Human-authored prose is never monospaced.

**The Two-Weight Rule.** Text is regular or 600/700. There is no 500 body text;
weight, not colour alone, separates the primary line from its subtitle.

## Layout

A two-column shell: a fixed **240px sidebar** (`--sidebar-w`) holding the brand,
grouped navigation and footer actions, beside a fluid main column. The main
column is a sticky **topbar** over a **content** region capped at **1080px**
(`--content-max`) and padded `26px 28px` (bottom `64px`). The cap keeps tables
scannable on a wide monitor instead of stretching a decision across the screen.

Vertical rhythm is a small, reused set — **6 / 10 / 18 / 28px** (`--xs … --lg`)
— for gaps, card padding and section spacing. Views stack as `.stack`
(18px gap) of `.card`s. Page scaffolding is a `.page-head` (title + one-line
description, actions pushed right) above the cards.

Responsive behaviour is a single breakpoint at **860px**. Below it the sidebar
becomes an off-canvas drawer (fixed, `translateX(-100%)`, opened with the topbar
hamburger, dismissed by a scrim), content padding drops to `20px 16px`, key/value
grids collapse to one column, and tables tighten to `12px` side padding. Mobile
is for deciding approvals away from the desk, not for bulk editing.

## Elevation & Depth

Flat and hairline-led, with a soft ambient shadow as the only depth cue.
Surfaces rest at the same plane and are separated by 1px `--border` lines, not by
shadows; the ambient shadow (`--shadow-sm`) exists to lift a card a hair off the
ground, not to make it float. Depth becomes real only for the two things that sit
above the page: the modal and the toasts, which take `--shadow-lg` over a
`rgba(10,14,22,.5)` scrim. The topbar is the one translucent surface, using
`color-mix` to 78% surface plus an 8px backdrop blur, so scrolled content blurs
behind it.

### Shadow Vocabulary
- **Ambient** (`box-shadow: 0 1px 2px rgba(16,24,40,.06)`): resting cards and
  the selected segment. Dark theme swaps the ink to black at higher opacity.
- **Ambient+** (`0 1px 2px rgba(16,24,40,.06), 0 2px 8px rgba(16,24,40,.06)`):
  hover-raised surfaces.
- **Floating** (`0 18px 48px rgba(16,24,40,.18)`): modals, toasts, the open
  mobile drawer.

### Named Rules
**The Flat-By-Default Rule.** Surfaces are flat at rest; a shadow never signals
"this is a card". Only modal, toast and the off-canvas drawer may use
`--shadow-lg`. If you are reaching for a shadow to group content, use a border.

## Shapes

Soft-but-restrained corners on a four-step scale: **7px** (`--r-sm`) for small
buttons and inner pieces, **10px** (`--r`) as the default for buttons, inputs,
nav items and callouts, **14px** (`--r-lg`) for cards and modals, and a
**999px pill** (`--r-pill`) for badges and counts. Nothing is square and nothing
is a capsule except a badge. Borders are uniformly 1px hairline; there is no
clipping, no notch, no cut-corner, and no decorative silhouette. The only
non-rectangular geometry is circular — dots, spinners and the icon stroke caps.

## Components

A quiet, consistent set: bordered surfaces with a defined hover and a real focus
ring. Character is **precise and unhurried** — state is always visible, nothing
moves without reason.

### Buttons
- **Shape:** 10px radius (`--r`); small variant 7px (`--r-sm`).
- **Primary:** Signal Violet fill, `--on-accent` text, `8px 13px` padding; the
  single most important action in a view.
- **Secondary:** surface fill, hairline-strong border, ink text — the default.
- **Ghost:** no border or fill, `--muted` text; for low-weight actions (copy,
  hide, close-cancel).
- **Danger:** outlined red text with a red-mixed border; fills `--danger-weak`
  on hover. Used for delete/revoke, never as a filled red button.
- **Hover / Focus / Active:** `background` and `border-color` shift over 0.12s;
  active nudges down 1px; `:focus-visible` draws a 2px accent ring at 2px offset.
  Disabled drops to 50% opacity.
- **Sizes:** regular and `.sm` (`5px 9px`, 13px); icon-only pads to `7px`.

### Badges / Pills
- **Style:** pill radius, 11.5px/600 text, `4px 8px`; neutral uses `--surface-3`
  on `--muted`. A leading `.dot` uses `currentColor`.
- **Variants:** `.ok`, `.warn`, `.danger`, `.info` pair a semantic ink with its
  `-weak` wash; `.accent` marks the active/positive item; `.mono` renders codes.
  These carry tier, status and metadata in tables and entry rows.

### Cards / Containers
- **Corner Style:** 14px (`--r-lg`).
- **Background:** `--surface`, on the `--bg` ground.
- **Shadow Strategy:** ambient only at rest (see Elevation).
- **Border:** 1px `--border`; the header and footer each add a hairline divider.
- **Internal Padding:** 18px body, `16px 18px` header; `.tight` removes body
  padding so a table reaches the edges (and scrolls horizontally when narrow).

### Inputs / Fields
- **Style:** surface background, 1px `--border-strong`, 10px radius, `9px 11px`;
  select gets a space and a hairline chevron; `.field` stacks label / hint / error.
- **Focus:** border shifts to the accent plus a 3px accent glow
  (`color-mix` accent 22%); the caret is accent-tinted.
- **States:** placeholder in `--faint`; error copy in `--danger` under the field.
  Labels are `--muted` at 600 weight; hints are `--faint` at 12px.

### Navigation
- **Style:** a 240px sidebar; a `.nav-group` micro-label sits above each group
  (Vault / Gateway). Each `.nav-item` is a 10px-radius row, 14px/500 `--muted`
  text with an 18px stroke icon.
- **States:** hover fills `--surface-2` and darkens text; **active** fills
  `--accent-weak` with accent text at 600 weight. A `.count` pill (monospace)
  marks pending items — inbox-zero is the calm default.
- **Mobile:** below 860px the whole sidebar slides off-canvas; the topbar
  hamburger (row 1 of the layout) reveals it over a scrim.

### Tables
- **Style:** full-width, `border-collapse`; header cells are 11px uppercase
  micro-labels in `--faint`; body rows are 14px with `tabular-nums`; the last
  row drops its divider.
- **States:** row hover fills `--surface-2`; the trailing `.actions` cell
  right-aligns its buttons. On narrow screens a `.tight` card scrolls, and side
  padding tightens to 12px.

### Callouts and Toasts
- **Callout:** a 10px-radius inline banner with an 18px icon; `.info` / `.warn` /
  `.danger` / `.ok` pair a semantic `-weak` wash with a mixed border. Used for
  the gateway connect card and inline notices.
- **Toast:** bottom-right stack; surface fill, `--shadow-lg`, slide-in over
  0.18s; `.ok` and `.err` colour only the icon and a mixed border — never the
  whole surface.

## Do's and Don'ts

### Do:
- **Do** carry every colour through a `var(--…)` token with both a light and a
  dark value (The Theme Parity Rule).
- **Do** set machine-produced values (entry names, tokens, ids, timestamps,
  counts) in DM Mono (The Monospace-For-Machines Rule).
- **Do** keep the accent for the primary action and the active nav item, on
  roughly ≤10% of a screen (The One Voice Rule).
- **Do** separate surfaces with a 1px hairline; treat shadows as ambient, not
  structural (The Flat-By-Default Rule).
- **Do** give every interactive element a `:focus-visible` ring and a defined
  `:hover`, and keep destructive actions outlined in `--danger`.
- **Do** style the browser chrome — scrollbars, selection, caret — from the
  palette so light and dark feel finished.

### Don't:
- **Don't** add a decorative backdrop, illustration or mascot; there is no
  scenery behind the vault (a confirmed reversal of the prior design).
- **Don't** reintroduce a third-party UI kit; the design system is owned and
  self-contained.
- **Don't** use the accent semantically — pending/held is amber, denial and
  revoke are red, success is green; the accent is never a status.
- **Don't** put a resting `--shadow-lg` on a card, or a filled red primary
  button.
- **Don't** add a second breakpoint or a new radius/spacing value without a
  reason the existing scale can't cover.
- **Don't** load any font, icon or sprite from a CDN — the strict same-origin CSP
  is a brand commitment; assets are self-hosted or inline.
