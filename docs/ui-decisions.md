# LexGraph — UI Decisions

Status: Phase 0 decision record. This resolves conflicts in `design.md` before
any UI code is written.

`design.md` is a brutalist **landing-page** template. LexGraph is a research
application. The visual language is retained, but landing-page patterns are not
copied blindly.

## Resolved visual tokens

| Token | Value | Use |
|---|---|---|
| `--ink` | `#111111` | Body text, headings, borders |
| `--paper` | `#FFFFFF` | Page background |
| `--surface` | `#F4F4F4` | Result rows, metadata panels |
| `--muted` | `#5A5A5A` | Secondary text; meets contrast better than `#808080` |
| `--line` | `#111111` | 2px borders |
| `--link` | `#0000CC` | Links and focus rings |
| `--error` | `#CC0000` | Error states |
| `--highlight` | `#E6E600` | Search-term and passage highlight |
| `--white` | `#FFFFFF` | Text on dark buttons |

Do not use pure black `#000000` for large surfaces. Do not use fully saturated
red, blue, or yellow across large areas.

## Typography

- Family: `"Courier New", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`.
- Body: 1rem / 1.6, maximum 72ch per line.
- H1: 2.25rem, weight 700.
- H2: 1.5rem, weight 700.
- UI labels: 0.875rem, weight 500, slight letter-spacing.
- Metadata, citations, and code: monospace.

## Layout

- Maximum width: 1280px, centred, 1.5rem side padding.
- Spacing base: 0.5rem (8px).
- App shell, not a marketing landing page.
- Search page: query form above a single-column result list.
- Document viewer: two columns on desktop — metadata rail (about 280px) and
  document text. Stack below 768px.
- Use `min-height: 100dvh`; never `height: 100vh`.
- No three-column equal-width feature layouts.

## Borders, shape, and depth

- Corner radius: 0px everywhere.
- Borders: 2px solid `var(--ink)` on cards, inputs, buttons, and result rows.
- No box shadows. Use hard borders instead.
- No gradients, glass effects, or floating panels.

## Motion

- No entry animations, fades, staggered lists, or page transitions.
- Hover and focus may change colour or border in 120ms.
- Respect `prefers-reduced-motion: reduce`; disable non-essential transitions.
- No shimmer skeletons in the first app milestone. Use a plain text loading
  state such as `Searching…`.

## Components

### Buttons

- Sharp edges, 2px border.
- Primary: `--ink` background, `--white` text. (Do not use blue text on black;
  contrast is too low.)
- Secondary: `--paper` background, `--ink` text, 2px border.
- Hover: colour shift only. No lift, glow, or shadow.
- Active: no translate effect in the first milestone.

### Inputs

- Label above the input, never floating.
- 2px border.
- Focus ring: 2px solid `--link`, offset 2px.
- Error text below the input in `--error`.

### Links

- Underlined by default.
- Colour `--link`.
- Visible focus ring.

### Search results

Each result shows:

1. Case title.
2. Citation, decision date, and court in monospace metadata.
3. Matched passage with the query terms highlighted in `--highlight`.
4. A clear `Open source passage` link.
5. Synthetic notice, or future source attribution.

### Document viewer

- Metadata rail: title, court, citation, date, bench, source, permission status.
- Main column: full document text with the matched passage highlighted.
- Persistent source link and attribution.
- Persistent disclaimer: `Research aid. Verify against the official record.`
- Synthetic documents show `SYNTHETIC — NOT A REAL JUDGMENT` at the top and in
  the metadata rail.

### Empty and error states

- No icon dependency in the first milestone.
- Empty search: explain that the corpus is synthetic and suggest an example query.
- No results: say no passage matched and show the query.
- Error: plain text, red border, and a retry action.

## Accessibility

- Body text contrast at least 4.5:1.
- Yellow highlight always uses black text.
- Visible keyboard focus on every interactive element.
- Semantic headings and landmarks.
- Skip link to main content.
- No horizontal overflow at 375px.

## Conflicts in `design.md` and resolutions

| Conflict | `design.md` reference | Resolution |
|---|---|---|
| Pure black is the primary colour, but the Don'ts prohibit pure black | lines 6 and 113 | Use `#111111` for text and borders |
| Palette uses fully saturated colours, but saturation is capped at 80% | lines 9–11 and 114 | Use `#0000CC`, `#CC0000`, and `#E6E600` for large areas |
| Cards use subtle shadows, but the Don'ts prohibit subtle shadows | lines 101 and 112 | Use 2px hard borders; no shadows |
| “No smooth transitions”, but motion rules specify 200–300ms and 420ms entry animations | lines 32 and 85–88 | No entry animations; only 120ms colour/border changes |
| Hero is split-screen with a visual, but hero images are prohibited | lines 75 and 32 | No marketing hero; use a search/results split |
| Courier New is specified, but system fonts are also endorsed | lines 14 and 32 | Courier New with a monospace fallback stack |
| Primary button uses blue text on black | lines 22–24 | Use white text on black for contrast |
| “Neutral” token is actually blue | line 9 | Use semantic token names |
| Use case is landing pages and SaaS | line 131 | Treat as a visual constraint set for an application |

## Deliberately deferred

- Graph visualisation.
- Generated answers and chat UI.
- Icons and illustration system.
- Dark mode.
- Skeleton shimmer.
- Marketing or landing-page sections.
