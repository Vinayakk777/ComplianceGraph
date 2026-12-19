---
version: alpha
name: Claude
description: "A warm-canvas editorial interface for Anthropic's Claude product. The system anchors on a tinted cream canvas with serif display headlines, warm coral CTAs, and dark navy product surfaces (code editor mockups, model showcase cards). Brand voltage comes from the cream/coral pairing — deliberately warm and humanist where most AI brands use cool blue + slate. Type voice runs a slab-serif display (\"Copernicus\" / Tiempos Headline) for h1/h2 and a humanist sans for body. The signature Anthropic black-radial-spike mark anchors the wordmark."
sourceUrl: "https://claude.com"

colors:
  primary: "#2c84db"
  on-primary: "#ffffff"
  background: "#faf9f5"
  surface: "#ffffff"
  border: "#d1cfc5"
  text: "#141413"
  text-muted: "#faf9f5"

typography:
  display:
    fontFamily: "anthropicSerif, anthropicSerif Fallback, Georgia, serif"
    fontSize: 49px
    fontWeight: 500
    lineHeight: 1.2
  heading:
    fontFamily: "anthropicSans, anthropicSans Fallback, system-ui, sans-serif"
    fontSize: 24px
    fontWeight: 600
    lineHeight: 1.33
  body:
    fontFamily: "anthropicSans, anthropicSans Fallback, system-ui, sans-serif"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.6
    letterSpacing: 0.12px

spacing:
  base: 8px
  scale: [8, 16, 24, 32, 48, 64, 96, 104, 128]

radius:
  sm: 4px
  md: 8px
  lg: 10px
  xl: 12px

shadows:
  card: "rgba(0, 0, 0, 0.1) 0px 4px 16px 0px"
  elevated: "rgb(250, 249, 245) 0px 0px 0px 0px, rgb(209, 207, 197) 0px 0px 0px 1px"

motion:
  duration-fast: 100ms
  duration-base: 300ms
  duration-slow: 1000ms
  easing: "ease-in-out"

breakpoints: [567px, 768px, 834px, 1000px, 1200px]
---

## Rationale

Claude.com presents itself as a professional, trustworthy AI assistant platform built for serious knowledge work. The design system reflects this positioning through restraint and clarity: a warm, off-white background (`#faf9f5`) reduces visual fatigue during extended use, while a cool primary blue (`#2c84db`) establishes confidence and tech credibility without aggression. The palette is deliberately minimal—five core colors—because the product itself is the focus, not decorative flourishes. Typography pairs a custom serif for headlines (suggesting authority and stability) with a sans-serif body font (modern, scannable), creating a visual hierarchy that feels both approachable and sophisticated. Spacing follows an 8px base unit scaled predictably up to 128px, enabling responsive layouts that feel intentional at every breakpoint. Overall, the system prioritizes legibility and purpose: this is a working tool, not a lifestyle brand.

The measured tokens reveal a system optimized for clarity over visual drama. Shadows are subtle (card shadows at 0.1 opacity, 4px blur) and the elevated state uses a hairline border rather than depth, keeping the interface flat and focused. Motion is conservative—base transitions at 300ms—which suits a product where users need to focus on content and AI responses rather than being entertained by interactions. The five breakpoints (567px through 1200px) show deliberate mobile-first thinking, with particular attention to tablet and desktop working environments where Claude's users likely spend hours per day.

## 1. Visual Theme & Atmosphere

The aesthetic is corporate-friendly minimalism with warmth. The background color `#faf9f5` is not pure white but a soft beige, reducing contrast strain while maintaining high legibility. This choice signals that the interface is approachable and refined, not sterile. The primary blue `#2c84db` is saturated enough to command attention in CTAs and interactive elements but not so vibrant that it feels playful or casual. The border color (`#d1cfc5`) is muted and warm-toned, sitting between the background and surface, creating visual separation without harshness. Overall tone: professional, calm, trustworthy, built for extended use.

## 2. Color System

The palette is rigorously limited:

- **Primary (`#2c84db`)**: Used for interactive elements, links, and key CTAs. Bright enough to be accessible, cool enough to feel technological.
- **On-primary (`#ffffff`)**: Text and icons on blue backgrounds, providing strong contrast.
- **Background (`#faf9f5`)**: The page base, a warm off-white that reduces eye strain.
- **Surface (`#ffffff`)**: Cards, panels, and contained content areas. Distinct from background, creating layering without visual noise.
- **Border (`#d1cfc5`)**: Subtle dividers and input states. Warm gray, not cold, maintaining cohesion.
- **Text (`#141413`)**: Nearly black, high contrast against both background and surface.
- **Text-muted (`#faf9f5`)**: Appears to match background—likely used for disabled states or very de-emphasized content.

This is a restrained palette suited to a productivity tool. No accent colors, no gradients. The system relies on opacity, weight, and spacing for hierarchy rather than color multiplication.

## 3. Typography

Two font families create a clear division of labor:

**Display (49px, 500 weight, serif):** Anthropic's custom serif is used for hero headlines and major section breaks. At 49px with 1.2 line-height, it commands attention without being ornate. The 500 weight—medium, not bold—keeps it refined and readable. Serif choice signals authority and longevity, common in financial, legal, and academic contexts; here it reassures that Claude is serious.

**Heading (24px, 600 weight, sans-serif):** Section and card titles. The sans-serif is Anthropic's proprietary font (fallback to system-ui), modern and clean. 600 weight provides emphasis; 1.33 line-height ensures comfortable reading at this size.

**Body (12px, 400 weight, sans-serif):** Core reading text. 12px is compact but paired with 1.6 line-height for breathing room. 0.12px letter-spacing tightens the text slightly, a subtle refinement common in premium products. This size assumes users are on desktop or large tablets; breakpoints will adapt for mobile.

The serif–sans combination is a classic pairing that signals both innovation and established trust.

## 4. Components & Patterns

Shadows are minimal but precise:
- **Card shadow:** `rgba(0, 0, 0, 0.1) 0px 4px 16px 0px`—a soft, diffuse shadow with 4px blur and 16px spread, creating subtle depth without drama.
- **Elevated state:** `rgb(250, 249, 245) 0px 0px 0px 0px, rgb(209, 207, 197) 0px 0px 0px 1px`—this is a dual-layer effect combining the background color (inset glow) with a hairline border in the border color, creating a tactile but flat appearance. This keeps elevated elements readable and restrained.

Corners are soft but not rounded: 4px (sm) to 12px (xl) in radius. The lg and xl values (10px, 12px) are used sparingly, likely for modals or prominent cards; smaller values (4px, 8px) for inputs, buttons, and minor UI.

## 5. Spacing & Layout

The 8px base unit scales predictably: 8, 16, 24, 32, 48, 64, 96, 104, 128px. This allows:
- Tight grouping (8–16px between related elements)
- Standard section padding (24–32px)
- Major section breaks (64–128px)
- The unusual 104px value suggests a specific layout requirement (perhaps a hero section or asymmetric grid).

Five responsive breakpoints (567, 768, 834, 1000, 1200px) indicate:
- **567px:** Small phones in landscape or older devices.
- **768px:** Tablets in portrait (iPad).
- **834px:** Tablets in landscape (iPad).
- **1000px & 1200px:** Desktop and wide desktop, likely optimized for side-by-side panels (chat interface + sidebar).

The generous upper breakpoints reflect that Claude's primary use case is desktop/tablet productivity, not mobile-first consumption.

## 6. Motion & Interaction

Motion is conservative:
- **Fast:** 100ms (micro-interactions: hover states, icon transitions)
- **Base:** 300ms (standard transitions: menu open, panel slide, fade-in)
- **Slow:** 1000ms (dramatic reveals: hero animations, full-page transitions)

All use `ease-in-out`, which feels natural and not robotic. The overall effect is smooth but not distracting—appropriate for a tool where the AI's responses are the main event. Users should not feel they're waiting for the UI; transitions should feel responsive and supportive.

---

## Accessibility

### Contrast Ratios

**Text (`#141413`) on Background (`#faf9f5`):**
- Luminance difference: ~14:1 (well above WCAG AAA 7:1)
- Readability: Excellent for body text and all hierarchy levels.

**Primary (`#2c84db`) on Surface (`#ffffff`):**
- Approximate contrast: ~4.8:1 (meets WCAG AA 4.5:1 for large text, exceeds it for 18px+)
- Readability: Adequate for CTAs and interactive text, though body copy links in this color on white should be tested in context.

**Text on Primary (`#ffffff` on `#2c84db`):**
- Contrast: ~9:1 (exceeds AA and approaches AAA)
- Readability: Strong, appropriate for buttons and highlighted content.

### Minimum Requirements

- **Touch target:** 44×44px minimum. Buttons and interactive elements must respect this, especially on mobile (567px and 768px breakpoints). Likely applies to CTAs ("Try Claude," "Contact sales," etc.).
- **Focus indicator:** 2px outline (likely `#2c84db` or `#141413`), 2px offset, visible on all interactive elements. Critical for keyboard navigation on a productivity tool where users may be hands-on-keyboard most of the time.
- **Color dependency:** Avoid conveying error/success/warning solely through color; pair with icons or text. Given the minimal palette, this is a natural constraint.
- **Serif font fallback:** The custom serif (Anthropic Serif) must have working fallbacks (Georgia, serif) to avoid layout shifts or unreadable text if font fails to load.
