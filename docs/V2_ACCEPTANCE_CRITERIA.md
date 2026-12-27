# Meridian V2 — Acceptance Criteria

## 1. Navigation & Shell
- [ ] Sidebar displays active indicator and sets `aria-current="page"` on the current view button.
- [ ] Mobile drawer toggle updates `aria-expanded` (`true`/`false`) and closes cleanly on backdrop click or view switch.
- [ ] Workspace footer displays both the role label and user ID (`<Role> · <user_id>`) alongside the active tenant ID.
- [ ] Switching workspace clears pending upload state, mapping badge, upload result banner, Q&A thread, replenishment result, and cached benchmarks, then reloads KPIs and quarantine state for the new tenant.

## 2. Role Gating
- [ ] When `role === "viewer"`, `#btn-quick-upload`, `#btn-load-demo-csv`, `#btn-approve-load`, and all quarantine `.q-act` buttons are disabled with a read-only tooltip.
- [ ] Switching back to `analyst` or `admin` re-enables all mutating controls immediately.

## 3. Data Sources & Governance
- [ ] `POST /ingest/approve-and-load` sends `allow_drift_override: false` by default.
- [ ] When schema drift is detected (`drift.has_drift === true`), a confirmation checkbox (`#chk-drift-override`) appears unchecked; `allow_drift_override: true` is sent only if the user explicitly checks it.
- [ ] On successful load (`status === "loaded"`), the sidebar mapping badge (`#nav-mapping-badge`) is hidden and reset to `0`.
- [ ] Inventory uploads show snapshot timing, location level, and granularity controls and send `tax_mode: "not_applicable"`.

## 4. Data Quality & Audit
- [ ] Quarantine table displays row number, file name, rule label, reason, review status pill, amount, and action buttons (`Review`, `Ignore`, `Resolve`).
- [ ] Action audit log renders every persisted decision with record ID, decision, status transition, reason, actor, and timestamp.
- [ ] History tab bar exposes `role="tablist"`, `role="tab"`, `aria-selected`, and `role="tabpanel"` semantics synced on every tab click.

## 5. V2 Target Additions (Phase 3 React+TS)
- [ ] Unified **Action Centre** aggregates pending mappings, drift holds, identical-line receipt reviews, and unresolved quarantine items.
- [ ] **Settings** page replaces the `#auth-dialog` modal with tenant/role switcher, default store/source, currency, and tax-mode defaults.
- [ ] Interactive charts replace static SVG `title` tooltips with keyboard- and touch-accessible hover/focus readouts.
- [ ] Every async mutation displays a loading state and disables duplicate submission.
- [ ] Full CSV export includes `quarantine_id`, `file_name`, `review_status`, and revokes blob object URLs.
