# Meridian V2 — Design System

## Design Principles
1. **Enterprise editorial restraint:** High-contrast typography, generous breathing room, flat hairline borders over drop shadows, and zero decorative clutter.
2. **Precision analytics:** Every metric declares its unit, currency, tax mode, and verification state (`Ready`, `Action Needed`, `Needs Data`, `No Data`). Numbers use `font-variant-numeric: tabular-nums`.
3. **Calm governance:** Ambiguity, schema drift, and quarantined rows are surfaced with clear amber/red semantic cues and require explicit human action rather than silent overrides.

## Color Tokens
| Token | Value | Usage |
|-------|-------|-------|
| `--bg` | `#fafafa` | App canvas background |
| `--surface` | `#ffffff` | Cards, topbar, modals |
| `--surface-subtle` | `#f4f4f5` | Hover rows, neutral tags, track bars |
| `--sidebar-bg` | `#09090b` | Primary navigation rail |
| `--border` | `#e4e4e7` | Default hairline card/table divider |
| `--border-strong` | `#d4d4d8` | Inputs, secondary buttons, dashed dropzone |
| `--text` | `#09090b` | Primary headings and KPI values |
| `--text-secondary` | `#3f3f46` | Body copy, form labels |
| `--text-muted` | `#71717a` | Metadata, subtitles, table headers |
| `--cobalt` | `#1d4ed8` | Charts, focus rings, active links |
| `--ok-bg` / `--ok-text` / `--ok-border` | `#ecfdf5` / `#047857` / `#a7f3d0` | Verified / Ready / Loaded |
| `--warn-bg` / `--warn-text` / `--warn-border` | `#fffbeb` / `#b45309` / `#fde68a` | Review / Drift / Refused / Needs Data |
| `--err-bg` / `--err-text` / `--err-border` | `#fef2f2` / `#b91c1c` / `#fecaca` | Blocked / Negative net / Errors |

## Typography & Spacing
- **Primary font:** `"Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif` (14px base).
- **Monospace font:** `ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace` (tenant IDs, record IDs, source paths).
- **KPI scale:** `1.7rem` bold, `-0.035em` tracking, tabular numerals.
- **Border radii:** `--radius: 10px` (cards), `--radius-sm: 7px` (buttons/inputs), `999px` (pills/badges).
- **Breakpoints:**
  - `> 1100px`: 4-column KPI grid, 2-column split layouts (`1.6fr 1fr`).
  - `781px–1100px`: 2-column KPI grid, stacked content grids.
  - `<= 780px`: Slide-over drawer sidebar with backdrop, 1-column KPI/form grids, compact padding.

## Accessibility Baseline
- Active nav item carries `aria-current="page"`.
- Tab strips use `role="tablist"`, `role="tab"`, `aria-selected`, `aria-controls`, and `role="tabpanel"`.
- Mobile drawer trigger tracks `aria-expanded` and `aria-controls="sidebar"`.
- Visible `2px solid var(--cobalt)` `:focus-visible` outline on all interactive elements.
- Replace native `window.prompt()` dialogs with accessible inline modals in V2.
