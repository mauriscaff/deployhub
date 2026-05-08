---
name: Operations Console
colors:
  surface: '#10131a'
  surface-dim: '#10131a'
  surface-bright: '#363941'
  surface-container-lowest: '#0b0e15'
  surface-container-low: '#191b23'
  surface-container: '#1d2027'
  surface-container-high: '#272a31'
  surface-container-highest: '#32353c'
  on-surface: '#e1e2ec'
  on-surface-variant: '#c2c6d6'
  inverse-surface: '#e1e2ec'
  inverse-on-surface: '#2e3038'
  outline: '#8c909f'
  outline-variant: '#424754'
  surface-tint: '#adc6ff'
  primary: '#adc6ff'
  on-primary: '#002e6a'
  primary-container: '#4d8eff'
  on-primary-container: '#00285d'
  inverse-primary: '#005ac2'
  secondary: '#b9c8de'
  on-secondary: '#233143'
  secondary-container: '#39485a'
  on-secondary-container: '#a7b6cc'
  tertiary: '#ffb786'
  on-tertiary: '#502400'
  tertiary-container: '#df7412'
  on-tertiary-container: '#461f00'
  error: '#ffb4ab'
  on-error: '#690005'
  error-container: '#93000a'
  on-error-container: '#ffdad6'
  primary-fixed: '#d8e2ff'
  primary-fixed-dim: '#adc6ff'
  on-primary-fixed: '#001a42'
  on-primary-fixed-variant: '#004395'
  secondary-fixed: '#d4e4fa'
  secondary-fixed-dim: '#b9c8de'
  on-secondary-fixed: '#0d1c2d'
  on-secondary-fixed-variant: '#39485a'
  tertiary-fixed: '#ffdcc6'
  tertiary-fixed-dim: '#ffb786'
  on-tertiary-fixed: '#311400'
  on-tertiary-fixed-variant: '#723600'
  background: '#10131a'
  on-background: '#e1e2ec'
  surface-variant: '#32353c'
typography:
  h1:
    fontFamily: Inter
    fontSize: 18px
    fontWeight: '600'
    lineHeight: 24px
    letterSpacing: -0.01em
  h2:
    fontFamily: Inter
    fontSize: 14px
    fontWeight: '600'
    lineHeight: 20px
  body:
    fontFamily: Inter
    fontSize: 13px
    fontWeight: '400'
    lineHeight: 18px
  label:
    fontFamily: Inter
    fontSize: 11px
    fontWeight: '500'
    lineHeight: 16px
    letterSpacing: 0.05em
  code-sm:
    fontFamily: JetBrains Mono
    fontSize: 12px
    fontWeight: '400'
    lineHeight: 16px
  code-md:
    fontFamily: JetBrains Mono
    fontSize: 13px
    fontWeight: '400'
    lineHeight: 20px
  status-pill:
    fontFamily: Inter
    fontSize: 11px
    fontWeight: '700'
    lineHeight: 12px
spacing:
  base: 4px
  xs: 2px
  sm: 4px
  md: 8px
  lg: 12px
  xl: 16px
  gutter: 12px
  panel-padding: 12px
---

## Brand & Style

This design system is engineered for high-density information environments where cognitive load must be managed through structural clarity rather than visual flourish. The aesthetic is **Technical Minimalism**, prioritizing data throughput and system state over decorative elements. 

The target audience consists of Site Reliability Engineers (SREs) and DevOps professionals who require a "cockpit" experience. The UI evokes a sense of "mission control"—stable, predictable, and hyper-functional. By eliminating shadows and gradients, the system reduces visual noise, allowing critical status changes (alerts/errors) to command immediate attention.

## Colors

The palette is anchored in the Slate spectrum to provide a low-fatigue environment for long-duration monitoring. 

- **Core Foundation:** Slate-900 is the absolute background for the application shell. Slate-800 is used for nested surfaces, cards, and sidebars.
- **Accents:** Blue-500 serves as the primary action color. It is used sparingly for buttons and active states to ensure it remains a clear signal.
- **Semantic Signals:** Status colors utilize the 500-level vibrance for high contrast against the dark background. The "Running" state uses Blue-400 to differentiate operational activity from static primary actions.
- **Borders:** All UI segmentation is handled by 1px borders in Slate-700. This replaces the need for elevation or depth.

## Typography

The typographic system uses a dual-font approach to separate the interface from the infrastructure data.

- **Inter:** Used for all navigation, labels, and UI controls. It is optimized for legibility at small sizes.
- **JetBrains Mono:** Reserved for log streams, YAML manifests, terminal outputs, and resource names (e.g., Pod IDs, Git hashes). This provides a clear visual distinction between "the app" and "the data."

Font sizes are intentionally compact (primarily 11px to 14px) to maximize the amount of information visible on a single screen without scrolling.

## Layout & Spacing

This design system utilizes a **Fluid Grid** model with a strictly defined 4px baseline. 

Layouts are constructed using a series of collapsible panels and tiled dashboards. Gaps between panels are kept to a minimum (8px to 12px) to maintain high data density. Alignment is key; every element must snap to the 4px grid to maintain a disciplined, "engineered" look. 

Content should stretch to fill the viewport, prioritizing horizontal space for log timelines and resource trees. Use "Compact" density as the default state for all data tables.

## Elevation & Depth

This system avoids the use of shadows, blurs, or gradients. Depth is conveyed exclusively through **Tonal Layering** and **Low-Contrast Outlines**.

1. **Level 0 (Background):** Slate-900.
2. **Level 1 (Panels/Cards):** Slate-800 with a 1px Slate-700 border.
3. **Level 2 (Active/Hover/Modals):** Slate-700 or Slate-800 with a Blue-500 border.

By using borders instead of shadows, the UI remains crisp on high-resolution monitors and avoids the "fuzzy" feel common in consumer applications. Modals should be treated as high-priority overlays with a solid 1px border and no backdrop blur—only a 40% Slate-950 dimming layer.

## Shapes

The design system employs **Sharp** corners (0px) for all primary layout containers, sidebars, and panels. This reinforces the brutalist, technical nature of the platform.

A subtle **Soft** (2px) radius may be applied to small interactive elements like buttons, input fields, and status badges to provide a slight visual affordance for "interactable" versus "structural" elements. However, larger containers must remain strictly rectangular to facilitate seamless tiling in dashboards.

## Components

- **Buttons:** Solid backgrounds (Blue-500) for primary actions. Ghost buttons with Slate-700 borders for secondary actions. Always use `padding: 4px 12px` for a compact height.
- **Status Chips:** Small, rectangular badges. Use a 2px border-radius. Success (Green-500 text on Green-500/10% opacity background). Error uses Red-500.
- **Data Tables:** No vertical lines. Horizontal lines in Slate-800/700. Header row uses Slate-800 background and uppercase labels.
- **Resource Cards:** Used for K8s pods or services. 1px Slate-700 border. A vertical color-strip on the left edge indicates health status.
- **Input Fields:** Darker than the surface (Slate-950). 1px Slate-700 border that turns Blue-500 on focus. Text is Inter 13px.
- **Log Viewer:** Slate-950 background. No borders between log lines. Line numbers in Slate-500. Uses JetBrains Mono.
- **Diff Viewers:** Red/Green backgrounds at 15% opacity for GitOps sync comparisons.