/* Meridian — Clean Merchant UI */

const VIEW_SUBTITLES = {
  overview: "Key sales, stock, and data status",
  upload: "Upload CSV or Excel export",
  mappings: "Review & confirm column matches",
  health: "Flagged rows held for review",
  sales: "Verified daily sales & products",
  stock: "Forecast error & reorder check",
  history: "Lineage, accuracy & security checks",
  ask: "Approved metrics only",
};

const TITLES = {
  overview: "Overview",
  upload: "Upload Files",
  mappings: "Match Columns",
  health: "Data Health",
  sales: "Sales & Products",
  stock: "Stock & Forecast",
  history: "History & Audits",
  ask: "Ask Data",
};

const ROLE_LABELS = { analyst: "Editor", admin: "Admin", viewer: "Viewer" };

const STATUS_LABELS = {
  VERIFIED: ["Ready", "pill-ok"],
  EMPTY: ["No Data", "pill-neutral"],
  BLOCKED: ["Action Needed", "pill-err"],
  UNRELIABLE: ["Check Data", "pill-err"],
  blocked: ["Check", "pill-err"],
  review_required: ["Review", "pill-warn"],
  auto_eligible: ["Matched", "pill-ok"],
};

const FLAG_LABELS = {
  tax_mode_unknown: "Tax unclear",
  ambiguous_amount_meaning: "Unclear total",
  competing_date_columns: "Pick business date",
  unit_unconfirmed: "Confirm unit",
  unmapped_column: "Unmatched",
  scale_ambiguity_ratio_vs_amount: "Ratio or ₹?",
  stockout_count_not_on_hand: "Stockout count, not stock on hand",
  verify_stock_count_semantics: "Verify stock quantity",
};

function formatFlag(flag) {
  if (FLAG_LABELS[flag]) return FLAG_LABELS[flag];
  const m = String(flag).match(/^close_candidate_tie \(([^ ]+) vs ([^)]+)\)$/);
  if (m) {
    const a = FIELD_SHORT[m[1]] || m[1].replace(/_/g, " ");
    const b = FIELD_SHORT[m[2]] || m[2].replace(/_/g, " ");
    return `Tie: ${a} vs ${b}`;
  }
  return String(flag).replace(/_/g, " ");
}

const RULE_LABELS = {
  DQ_INVALID_DATE: "Bad date",
  DQ_MISSING_DATE: "No date",
  DQ_MISSING_SKU: "No product",
  DQ_INVALID_QTY: "Bad qty",
  DQ_INVALID_AMOUNT: "Bad amount",
  DQ_INVALID_PRICE: "Bad price",
  DQ_MISSING_AMOUNT: "No amount",
  DQ_UNIT_MISMATCH: "Wrong unit",
  DQ_DUPLICATE_TXN: "Duplicate",
  DQ_DUPLICATE_DAILY: "Duplicate",
  DQ_SUSPECTED_DUPLICATE: "Duplicate?",
  DQ_MISSING_STOCK: "No stock",
  DQ_INVALID_STOCK: "Bad stock",
  DQ_NEGATIVE_STOCK: "Neg stock",
  DQ_DUPLICATE_INVENTORY: "Dup snapshot",
};

const FIELD_SHORT = {
  unmapped_ignore: "Skip",
  product_id: "Product Code",
  product_name: "Product Name",
  category: "Category",
  store_id: "Store",
  source_txn_id: "Receipt No",
  business_date: "Date",
  units_sold: "Qty Sold",
  units_returned: "Qty Returned",
  unit_price: "Unit Price",
  gross_sales_amt: "Gross Sales",
  net_sales_amt: "Net Sales",
  discount_amt: "Discount",
  tax_amt: "Tax",
  unit_of_measure: "Unit",
  stock_on_hand: "On Hand",
  inbound_qty: "On Order",
  is_stockout: "Out of Stock",
  customer_id: "Customer",
  country: "Country",
};

const SHORT_LABELS = {
  rule_fuzzy: "Rule/Fuzzy",
  embedding_rf: "Embed+RF",
  llm_offline_proxy: "Offline Proxy",
  hybrid_uncertainty_aware: "Hybrid",
  naive_last: "Simple",
  seasonal_naive_7d: "Weekly",
  xgboost_observed_censored: "ML",
  stockout_aware_two_stage: "Stock-Aware",
};

const REGIME_LABELS = {
  "Balanced (lost=4, hold=0.5, LT=2d)": "Balanced · 2d",
  "High Shortage Penalty (lost=10, hold=0.25, LT=2d)": "High shortage · 2d",
  "Long Lead Time (lost=8, hold=0.5, LT=4d)": "Slow supply · 4d",
  "High Holding Cost (lost=2, hold=0.8, LT=2d)": "High storage · 2d",
};

const state = {
  token: null,
  tenant: sessionStorage.getItem("meridian_tenant") || "tenant_demo",
  user: sessionStorage.getItem("meridian_user") || "business_owner",
  role: sessionStorage.getItem("meridian_role") || "analyst",
  canonicalFields: [],
  pendingUpload: null,
  quarantineRows: [],
  benchmarks: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function fmtNum(v, decimals = 2) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  return Number(v).toLocaleString(undefined, { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function shortAxisLabel(raw) {
  const s = String(raw ?? "");
  if (SHORT_LABELS[s]) return SHORT_LABELS[s];
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (m) return `${MONTHS[Number(m[2]) - 1]} ${Number(m[3])}`;
  return s.length > 12 ? `${s.slice(0, 11)}…` : s;
}

function fmtChartVal(val, format) {
  if (format === "pct") return `${Math.round(val * 100)}%`;
  if (Math.abs(val) >= 1000) return `${(val / 1000).toFixed(1)}k`;
  if (Math.abs(val) < 10 && Math.abs(val) > 0) return val.toFixed(2);
  return Math.round(val).toLocaleString();
}

function toast(msg, kind = "ok") {
  const el = document.createElement("div");
  el.className = `toast ${kind === "err" ? "toast-err" : "toast-ok"}`;
  el.textContent = msg;
  $("#toast-container").appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

function applyRolePermissions() {
  const isViewer = state.role === "viewer";
  const tip = isViewer ? "Viewer role is read-only" : "";
  ["#btn-quick-upload", "#btn-load-demo-csv", "#btn-approve-load"].forEach((sel) => {
    const el = $(sel);
    if (!el) return;
    el.disabled = isViewer;
    if (tip) el.title = tip;
    else el.removeAttribute("title");
  });
  $$(".q-act").forEach((btn) => {
    btn.disabled = isViewer;
    if (tip) btn.title = tip;
    else btn.removeAttribute("title");
  });
}

async function ensureToken() {
  const resp = await fetch("/auth/token", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tenant_id: state.tenant, user_id: state.user, role: state.role }),
  });
  if (!resp.ok) throw new Error("Sign-in failed");
  const data = await resp.json();
  state.token = data.access_token;
  $("#ws-tenant").textContent = state.tenant;
  $("#ws-role").textContent = `${ROLE_LABELS[state.role] || state.role} · ${state.user}`;
  applyRolePermissions();
}

async function apiFetch(path, opts = {}) {
  if (!state.token) await ensureToken();
  const headers = { ...(opts.headers || {}), Authorization: `Bearer ${state.token}` };
  const resp = await fetch(path, { ...opts, headers });
  if (!resp.ok) {
    const raw = await resp.text();
    let msg = `Error ${resp.status}`;
    try {
      const err = JSON.parse(raw);
      msg = err.detail || msg;
    } catch {
      msg = raw || msg;
    }
    throw new Error(msg);
  }
  return resp.json();
}

function switchView(viewId) {
  $$(".nav-item").forEach((b) => {
    const isActive = b.dataset.view === viewId;
    b.classList.toggle("active", isActive);
    if (isActive) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${viewId}`));
  $("#topbar-title").textContent = TITLES[viewId] || "Overview";
  const sub = $("#topbar-subtitle");
  if (sub) sub.textContent = VIEW_SUBTITLES[viewId] || "";
  $("#sidebar").classList.remove("open");
  $("#sidebar-backdrop").hidden = true;
  const menuBtn = $("#btn-menu");
  if (menuBtn) menuBtn.setAttribute("aria-expanded", "false");
  if (viewId === "overview" || viewId === "sales") loadKPIs();
  if (viewId === "health") loadQuarantine();
  if (viewId === "history") { loadLineage(); loadBenchmarks(); }
  if (viewId === "stock") loadBenchmarks();
}

function renderSVGBarChart(container, points, labelKey, valueKey, color = "#4f46e5", height = 215, opts = {}) {
  const { format = "num", hint = "" } = opts;
  if (!points || points.length === 0) {
    container.innerHTML = `<div class="chart-empty">No data yet</div>`;
    return;
  }
  const w = 680;
  const padL = 56, padR = 20, padT = 28, padB = 34;
  const vals = points.map((p) => Number(p[valueKey] || 0));
  const minV = Math.min(0, ...vals);
  const maxV = format === "pct" ? Math.max(1, ...vals) : Math.max(1, ...vals) * 1.12;
  const span = Math.max(1e-6, maxV - minV);
  const innerW = w - padL - padR;
  const innerH = height - padT - padB;
  const zeroY = padT + (maxV / span) * innerH;
  const barW = Math.max(14, Math.min(58, (innerW / points.length) * 0.54));

  let bars = "";
  let labels = "";
  let valueLabels = "";
  points.forEach((p, i) => {
    const val = Number(p[valueKey] || 0);
    const xCenter = padL + (innerW / points.length) * (i + 0.5);
    const yVal = padT + ((maxV - val) / span) * innerH;
    const topY = Math.min(yVal, zeroY);
    const h = Math.max(3, Math.abs(zeroY - yVal));
    const fill = val < 0 ? "#ef4444" : color;
    const labelStr = shortAxisLabel(p[labelKey]);
    const valStr = fmtChartVal(val, format);
    bars += `<rect class="chart-bar" x="${(xCenter - barW / 2).toFixed(1)}" y="${topY.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="6" fill="${fill}"><title>${esc(labelStr)}: ${esc(valStr)}</title></rect>`;
    if (points.length <= 12) {
      const textY = val < 0 ? Math.min(height - 22, zeroY + h + 13) : Math.max(14, topY - 7);
      valueLabels += `<text x="${xCenter.toFixed(1)}" y="${textY.toFixed(1)}" text-anchor="middle" font-size="11.5" font-weight="600" fill="${val < 0 ? "#b91c1c" : "#1e293b"}">${esc(valStr)}</text>`;
    }
    if (points.length <= 12 || i % Math.ceil(points.length / 8) === 0) {
      labels += `<text x="${xCenter.toFixed(1)}" y="${height - 10}" text-anchor="middle" font-size="11.5" fill="#475569">${esc(labelStr)}</text>`;
    }
  });

  let grid = "";
  for (let g = 0; g <= 3; g++) {
    const y = padT + (innerH / 3) * g;
    const gv = maxV - span * (g / 3);
    grid += `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${w - padR}" y2="${y.toFixed(1)}" stroke="#e5e7eb" stroke-dasharray="3 3"/>`;
    grid += `<text x="${padL - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" font-size="11" fill="#94a3b8">${esc(fmtChartVal(gv, format))}</text>`;
  }
  if (minV < 0) {
    grid += `<line x1="${padL}" y1="${zeroY.toFixed(1)}" x2="${w - padR}" y2="${zeroY.toFixed(1)}" stroke="#94a3b8" stroke-width="1"/>`;
  }
  const hintHtml = hint ? `<div class="chart-hint">${esc(hint)}</div>` : "";
  container.innerHTML = `<div class="chart-wrap">${hintHtml}<svg viewBox="0 0 ${w} ${height}" width="100%" height="${height}" role="img" aria-label="Chart">${grid}${bars}${valueLabels}${labels}</svg></div>`;
}

async function loadCanonicalFields() {
  const data = await fetch("/canonical-fields").then((r) => r.json());
  state.canonicalFields = [{ name: "unmapped_ignore", label: "Skip" }, ...data.fields];
}

async function loadKPIs() {
  try {
    const data = await apiFetch("/analytics/kpis");
    const s = data.summary;
    const [pillText, pillCls] = STATUS_LABELS[s.status] || [s.status, "pill-neutral"];
    const pill = $("#global-trust-pill");
    pill.textContent = pillText;
    pill.className = `pill ${pillCls}`;

    const taxTag = $("#kpi-tax-tag");
    if (s.tax_mode) { taxTag.hidden = false; taxTag.textContent = s.tax_mode === "exclusive" ? "Ex-Tax" : s.tax_mode === "inclusive" ? "Incl. Tax" : s.tax_mode; }
    else { taxTag.hidden = true; }

    const uomTag = $("#kpi-uom-tag");
    if (s.unit_of_measure) { uomTag.hidden = false; uomTag.textContent = s.unit_of_measure; }
    else { uomTag.hidden = true; }

    $("#kpi-net-sales").textContent = s.net_sales_amt !== null ? fmtNum(s.net_sales_amt) : "—";
    $("#kpi-net-units").textContent = s.net_units !== null ? fmtNum(s.net_units, 1) : "—";
    $("#kpi-units-breakdown").textContent = s.gross_units_sold !== null ? `${fmtNum(s.gross_units_sold, 0)} sold · ${fmtNum(s.units_returned, 0)} returned` : "";
    $("#kpi-asp").textContent = s.avg_selling_price !== null ? fmtNum(s.avg_selling_price) : "—";
    $("#kpi-stock-avail").textContent = s.stock_availability_pct !== null ? `${fmtNum(s.stock_availability_pct, 1)}%` : "N/A";
    $("#kpi-inv-note").textContent = s.stock_availability_pct === null ? "No stock file" : "";

    $("#overview-warnings").innerHTML = (s.status === "BLOCKED")
      ? `<div class="alert alert-warn">Check columns before totals can show.</div>`
      : "";

    renderSVGBarChart($("#overview-chart"), data.daily_trend, "business_date", "net_sales_amt", "#1d4ed8", 215, { hint: "Red bar = returns exceeded sales that day" });
    renderSVGBarChart($("#sales-chart"), data.daily_trend, "business_date", "net_sales_amt", "#1d4ed8", 250, { hint: "Red bar = returns exceeded sales that day" });

    const prods = data.top_products || [];
    const totalSales = Math.max(1, prods.reduce((acc, p) => acc + Math.max(0, Number(p.net_sales_amt || 0)), 0));
    $("#products-tbody").innerHTML = prods.length
      ? prods
          .map((p) => {
            const share = Math.max(0, (Number(p.net_sales_amt || 0) / totalSales) * 100);
            return `<tr>
              <td><strong>${esc(p.product_name)}</strong></td>
              <td>${esc(p.category === "Uncategorized" ? "—" : p.category)}</td>
              <td class="num">${fmtNum(p.gross_units_sold, 0)}</td>
              <td class="num">${fmtNum(p.units_returned, 0)}</td>
              <td class="num">${fmtNum(p.net_units, 0)}</td>
              <td class="num"><strong>${fmtNum(p.net_sales_amt)}</strong></td>
              <td class="num">${p.asp !== null ? fmtNum(p.asp) : "—"}</td>
              <td><div class="share-bar"><div class="share-fill" style="width:${share.toFixed(1)}%"></div></div></td>
            </tr>`;
          })
          .join("")
      : `<tr><td colspan="8" class="chart-empty">No products yet</td></tr>`;
  } catch (err) {
    toast(err.message, "err");
  }
}

async function handleFileUpload(file) {
  const retailer = $("#inp-retailer").value.trim() || "ret_01";
  const source = $("#inp-source").value.trim() || "pos_csv";
  const grain = $("#inp-grain").value;
  try {
    await apiFetch("/sources/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ retailer_id: retailer, retailer_name: retailer, source_id: source, source_name: source, grain_type: grain }),
    });
    const fd = new FormData();
    fd.append("source_id", source);
    fd.append("file", file);
    const res = await apiFetch("/ingest/profile-and-propose", { method: "POST", body: fd });
    state.pendingUpload = { ...res, fileName: file.name, retailer, source, grain };

    const blockedCount = res.proposals.filter((p) => p.status === "blocked").length;
    $("#nav-mapping-badge").hidden = false;
    $("#nav-mapping-badge").textContent = String(res.proposals.length);

    let html = `<div class="alert alert-ok"><strong>${esc(file.name)}</strong> · ${res.profile.row_count.toLocaleString()} rows · ${res.profile.column_count} columns</div>`;
    if (res.drift.has_drift) {
      html += `<div class="alert alert-err">Columns changed — review matches</div>`;
    }
    if (blockedCount > 0) {
      html += `<div class="alert alert-warn">${blockedCount} column(s) need confirmation</div>`;
    }
    html += `<button class="btn btn-primary" type="button" id="btn-go-review">Match Columns →</button>`;
    const box = $("#upload-result-box");
    box.hidden = false;
    box.innerHTML = html;
    $("#btn-go-review").addEventListener("click", () => switchView("mappings"));
    renderMappingsWorkbench();
    toast(`${file.name} ready`);
  } catch (err) {
    const box = $("#upload-result-box");
    box.hidden = false;
    box.innerHTML = `<div class="alert alert-err">${esc(err.message)}</div>`;
    toast(err.message, "err");
  }
}

function renderMappingsWorkbench() {
  const up = state.pendingUpload;
  if (!up) {
    $("#mappings-empty").hidden = false;
    $("#mappings-workbench").hidden = true;
    $("#mapping-file-pill").hidden = true;
    return;
  }
  $("#mappings-empty").hidden = true;
  $("#mappings-workbench").hidden = false;
  $("#mapping-file-pill").hidden = false;
  $("#mapping-file-pill").textContent = `${up.fileName} · ${up.profile.row_count} rows`;
  $("#reconciliation-banner").hidden = true;
  const isInv = up.grain === "inventory";
  if ($("#wrap-tax-mode")) $("#wrap-tax-mode").hidden = isInv;
  if ($("#wrap-inv-timing")) $("#wrap-inv-timing").hidden = !isInv;
  if ($("#wrap-inv-location")) $("#wrap-inv-location").hidden = !isInv;
  if ($("#wrap-inv-granularity")) $("#wrap-inv-granularity").hidden = !isInv;
  const hasDrift = Boolean(up.drift && up.drift.has_drift);
  if ($("#wrap-drift-override")) $("#wrap-drift-override").hidden = !hasDrift;
  if ($("#chk-drift-override")) $("#chk-drift-override").checked = false;
  applyRolePermissions();

  const sampleByCol = {};
  (up.profile.columns || []).forEach((c) => {
    sampleByCol[c.name] = (c.sample_values || []).slice(0, 3).join(", ");
  });

  $("#mappings-tbody").innerHTML = up.proposals
    .map((p) => {
      const [stText, pillClass] = STATUS_LABELS[p.status] || [p.status, "pill-neutral"];
      const pct = Math.round((p.confidence || 0) * 100);
      const samples = sampleByCol[p.source_column] || "";
      const semFlags = p.semantic_flags || [];
      const isStockoutCount = semFlags.includes("stockout_count_not_on_hand");
      const defaultTarget = isStockoutCount ? "unmapped_ignore" : (p.suggested_field || "unmapped_ignore");
      const flags = semFlags
        .map((f) => `<span class="pill ${f === "stockout_count_not_on_hand" ? "pill-err" : "pill-warn"}" style="margin-right:4px">${esc(formatFlag(f))}</span>`)
        .join("");
      const hintLine = isStockoutCount
        ? `<div class="step-desc">Defaulted to Skip: appears to be a stockout count, not stock on hand.</div>`
        : "";
      const opts = state.canonicalFields
        .map((cf) => `<option value="${esc(cf.name)}" ${cf.name === defaultTarget ? "selected" : ""}>${esc(FIELD_SHORT[cf.name] || cf.label)}</option>`)
        .join("");
      return `<tr>
        <td><strong>${esc(p.source_column)}</strong>${samples ? `<div class="step-desc">${esc(samples)}</div>` : ""}</td>
        <td>
          <span class="pill ${pillClass}">${esc(stText)}</span>
          <div class="conf-bar"><div class="conf-fill" style="width:${pct}%"></div></div>
        </td>
        <td>${flags || `<span class="step-desc">${pct}% match</span>`}${hintLine}</td>
        <td><select class="map-select" data-col="${esc(p.source_column)}">${opts}</select></td>
      </tr>`;
    })
    .join("");
}

async function approveAndLoad() {
  const up = state.pendingUpload;
  if (!up) return;
  const mappings = {};
  $$(".map-select").forEach((sel) => { mappings[sel.dataset.col] = sel.value; });
  const taxMode = $("#sel-tax-mode").value;
  const uom = $("#sel-uom").value;
  const hasDrift = Boolean(up.drift && up.drift.has_drift);
  const driftChk = $("#chk-drift-override");
  const allowDriftOverride = hasDrift && Boolean(driftChk && driftChk.checked);
  const banner = $("#reconciliation-banner");
  banner.hidden = false;
  try {
    const res = await apiFetch("/ingest/approve-and-load", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        staging_id: up.staging_id,
        retailer_id: up.retailer,
        source_id: up.source,
        mappings,
        tax_mode: up.grain === "inventory" ? "not_applicable" : taxMode,
        unit_of_measure: uom,
        grain_type: up.grain,
        allow_drift_override: allowDriftOverride,
        snapshot_timing: $("#sel-inv-timing") ? $("#sel-inv-timing").value : "closing",
        location_level: $("#sel-inv-location") ? $("#sel-inv-location").value : "store",
        time_granularity: $("#sel-inv-granularity") ? $("#sel-inv-granularity").value : "daily",
      }),
    });
    if (res.status === "blocked_tax_unknown") {
      banner.innerHTML = `<div class="alert alert-warn">Pick <strong>Tax</strong> first.</div>`;
      return;
    }
    if (res.status === "duplicate_file_skipped") {
      banner.innerHTML = `<div class="alert alert-info">Already uploaded</div>`;
      return;
    }
    const ok = res.status === "loaded" && res.reconciliation_passed;
    let warnHtml = "";
    if (res.identical_line_reviews && res.identical_line_reviews.length) {
      const items = res.identical_line_reviews
        .slice(0, 5)
        .map(
          (r) =>
            `<li>Invoice <strong>${esc(r.source_txn_id)}</strong> · ${esc(r.product_id)} · Qty ${esc(r.units_sold)} · ₹${fmtNum(r.net_sales_amt)} (line #${r.occurrence})</li>`
        )
        .join("");
      warnHtml = `<div class="alert alert-warn" style="margin-top:8px">
        <strong>${res.identical_line_reviews.length} identical receipt line(s) preserved for review:</strong>
        <ul style="margin:6px 0 0 18px;padding:0">${items}</ul>
        <div class="step-desc" style="margin-top:4px">Both rows were kept because identical lines can be genuine. Re-uploading the same file is still deduplicated.</div>
      </div>`;
    }
    banner.innerHTML = `<div class="alert ${ok ? "alert-ok" : "alert-err"}">
      <strong>${ok ? "Saved" : "Check totals"}</strong> ·
      Loaded <strong>${res.silver_valid_rows}</strong> ·
      Issues <strong>${res.quarantined_rows}</strong> ·
      Total <strong>₹${fmtNum(res.warehouse_net_total)}</strong>
    </div>${warnHtml}`;
    if (res.status === "loaded") {
      const mapBadge = $("#nav-mapping-badge");
      if (mapBadge) {
        mapBadge.hidden = true;
        mapBadge.textContent = "0";
      }
    }
    await loadKPIs();
    await loadQuarantine();
    toast(ok ? "Saved" : "Check totals", ok ? "ok" : "err");
  } catch (err) {
    banner.innerHTML = `<div class="alert alert-err">${esc(err.message)}</div>`;
    toast(err.message, "err");
  }
}

const QUAR_STATUS_LABELS = {
  quarantined: ["Quarantined", "pill-warn"],
  under_review: ["Under Review", "pill-neutral"],
  ignored_exception: ["Ignored Exception", "pill-neutral"],
  resolved_pending_reupload: ["Resolved", "pill-ok"],
};

async function loadQuarantine() {
  try {
    const q = await apiFetch("/data-health/quarantine");
    state.quarantineRows = q.rows || [];
    $("#health-q-count").textContent = String(q.count);
    $("#health-q-rules").textContent = String(new Set(state.quarantineRows.map((r) => r.rule_id)).size);
    $("#health-q-value").textContent = fmtNum(state.quarantineRows.reduce((a, r) => a + Number(r.net_amt_raw || 0), 0));
    const badge = $("#nav-quarantine-badge");
    badge.hidden = q.count === 0;
    badge.textContent = String(q.count);
    renderQuarantineTable();
    await loadQuarantineActions();
  } catch (err) {
    toast(err.message, "err");
  }
}

async function loadQuarantineActions() {
  const tbody = $("#health-actions-tbody");
  if (!tbody) return;
  try {
    const data = await apiFetch("/data-health/quarantine/actions");
    const acts = data.actions || [];
    tbody.innerHTML = acts.length
      ? acts
          .map(
            (a) => `<tr>
              <td><code>${esc(a.quarantine_id)}</code></td>
              <td><span class="pill pill-neutral">${esc(a.decision)}</span></td>
              <td>${esc(a.previous_status)} → ${esc(a.resulting_status)}</td>
              <td>${esc(a.reason)}</td>
              <td>${esc(a.decided_by)}</td>
              <td>${esc(new Date(a.decided_at).toLocaleString())}</td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="chart-empty">No review actions recorded yet</td></tr>`;
  } catch (err) {
    toast(err.message, "err");
  }
}

async function submitQuarantineAction(quarantineId, decision) {
  let reason = "";
  if (decision === "ignore" || decision === "resolve") {
    const prompted = window.prompt(
      decision === "ignore"
        ? "Enter business reason to ignore (record stays excluded from KPIs):"
        : "Enter how this issue was resolved (e.g., corrected in source file):"
    );
    if (prompted === null) return;
    reason = prompted.trim();
    if (!reason) {
      toast("Reason is required", "err");
      return;
    }
  } else {
    reason = "Flagged for investigation";
  }
  try {
    await apiFetch(`/data-health/quarantine/${encodeURIComponent(quarantineId)}/action`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision, reason }),
    });
    toast(`Saved ${decision} decision`);
    await loadQuarantine();
  } catch (err) {
    toast(err.message, "err");
  }
}

function renderQuarantineTable() {
  const q = ($("#health-search").value || "").toLowerCase();
  const rows = state.quarantineRows.filter((r) => {
    const label = (RULE_LABELS[r.rule_id] || r.rule_id).toLowerCase();
    return !q || label.includes(q) || String(r.reason).toLowerCase().includes(q) || String(r.file_name || "").toLowerCase().includes(q);
  });
  $("#health-tbody").innerHTML = rows.length
    ? rows
        .map((r) => {
          const stKey = r.review_status || "quarantined";
          const [stLabel, stCls] = QUAR_STATUS_LABELS[stKey] || [stKey, "pill-neutral"];
          return `<tr>
            <td>${r.row_number}</td>
            <td>${esc(r.file_name || r.upload_id)}</td>
            <td><span class="pill pill-warn">${esc(RULE_LABELS[r.rule_id] || r.rule_id)}</span></td>
            <td>${esc(r.reason)}</td>
            <td><span class="pill ${stCls}">${esc(stLabel)}</span></td>
            <td class="num">${fmtNum(r.net_amt_raw)}</td>
            <td style="white-space:nowrap">
              <button class="btn btn-secondary btn-sm q-act" data-id="${esc(r.quarantine_id)}" data-decision="review" type="button">Review</button>
              <button class="btn btn-secondary btn-sm q-act" data-id="${esc(r.quarantine_id)}" data-decision="ignore" type="button">Ignore</button>
              <button class="btn btn-secondary btn-sm q-act" data-id="${esc(r.quarantine_id)}" data-decision="resolve" type="button">Resolve</button>
            </td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="7" class="chart-empty">No issues</td></tr>`;
  $$(".q-act").forEach((btn) =>
    btn.addEventListener("click", () => submitQuarantineAction(btn.dataset.id, btn.dataset.decision))
  );
  applyRolePermissions();
}

async function loadLineage() {
  try {
    const rows = (await apiFetch("/analytics/lineage")).rows || [];
    $("#lineage-tbody").innerHTML = rows.length
      ? rows
          .map(
            (r) => `<tr>
              <td><strong>${esc(r.file_name)}</strong></td>
              <td>${esc(r.source_column)}</td>
              <td>${esc(FIELD_SHORT[r.target_column] || r.target_column)}</td>
              <td>${esc(r.metric_name || "—")}</td>
              <td><span class="pill ${r.reconciliation_passed ? "pill-ok" : "pill-err"}">${r.reconciliation_passed ? "Ready" : "Check"}</span></td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="chart-empty">No history yet</td></tr>`;
  } catch (err) {
    toast(err.message, "err");
  }
}

async function loadTestEvidence() {
  try {
    const ev = await apiFetch("/benchmarks/test-evidence");
    const elCount = $("#proof-test-count");
    if (elCount) elCount.textContent = ev.passed_test_count ? `${ev.passed_test_count} Passing` : "Unverified";
    const grid = $("#security-checks-grid");
    const overall = $("#security-overall-pill");
    if (grid && ev.checks) {
      const freshLabels = {
        current_run: "Current",
        previously_generated: "Previous",
        stale: "Stale",
        missing: "Missing",
      };
      const allCurrent = ev.checks.every((c) => c.verified_current);
      overall.textContent = allCurrent ? "All Current" : "Needs Refresh";
      overall.className = `pill ${allCurrent ? "pill-ok" : "pill-warn"}`;
      grid.innerHTML = ev.checks
        .map((c) => {
          const fl = freshLabels[c.freshness] || c.freshness || "Unknown";
          const ts = c.generated_at ? new Date(c.generated_at).toLocaleString() : "—";
          const cls = c.verified_current ? "pill-ok" : c.passed ? "pill-warn" : "pill-err";
          const badge = c.verified_current ? "Passed" : c.passed ? `Passed (${fl})` : fl;
          return `<div class="check-row">
            <div><div>${esc(c.name)}</div><div class="step-desc">${esc(c.evidence)} · ${esc(ts)} · <code>${esc(c.source)}</code></div></div>
            <span class="pill ${cls}">${esc(badge)}</span>
          </div>`;
        })
        .join("");
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

async function loadBenchmarks() {
  loadTestEvidence();
  try {
    if (!state.benchmarks) state.benchmarks = await apiFetch("/benchmarks/summary");
    const sm = state.benchmarks.schema_matching;
    if (sm && sm.matchers) {
      const entries = Object.entries(sm.matchers).map(([name, m]) => ({ name, ...m }));
      renderSVGBarChart($("#bench-chart"), entries, "name", "business_interpretation_pass_rate", "#059669", 205, { format: "pct", hint: "Safe meaning rate · Higher is better" });
      $("#bench-tbody").innerHTML = entries
        .map(
          (m) => `<tr>
            <td><strong>${esc(SHORT_LABELS[m.name] || m.name)}</strong></td>
            <td class="num">${(m.top1_accuracy * 100).toFixed(1)}%</td>
            <td class="num">${(m.business_interpretation_pass_rate * 100).toFixed(1)}%</td>
            <td class="num">${m.auto_accepted_count}</td>
            <td class="num">${m.false_auto_accepted_count}</td>
          </tr>`
        )
        .join("");
    }
    const frn = state.benchmarks.forecasting_freshretailnet;
    if (frn && frn.models) {
      renderSVGBarChart($("#frn-chart"), frn.models, "model_name", "mae", "#1d4ed8", 205, { hint: "Average daily error · Lower is better" });
      $("#frn-tbody").innerHTML = frn.models
        .map(
          (m) => `<tr>
            <td><strong>${esc(SHORT_LABELS[m.model_name] || m.model_name)}</strong></td>
            <td class="num">${m.mae.toFixed(2)}</td>
            <td class="num">${m.sim_stockout_days}</td>
            <td class="num">${fmtNum(m.sim_lost_sales_units, 1)}</td>
          </tr>`
        )
        .join("");
    }
    const sim = state.benchmarks.forecasting_simulated;
    if (sim && sim.cost_sensitivity) {
      $("#sens-tbody").innerHTML = sim.cost_sensitivity
        .map(
          (r) => `<tr>
            <td><strong>${esc(REGIME_LABELS[r.regime] || r.regime)}</strong></td>
            <td><span class="pill pill-neutral">${esc(SHORT_LABELS[r.winner_by_cost] || r.winner_by_cost)}</span></td>
            <td class="num">${fmtNum(r.naive_cost, 0)}</td>
            <td class="num">${fmtNum(r.xgb_obs_cost, 0)}</td>
            <td class="num">${fmtNum(r.two_stage_cost, 0)}</td>
            <td class="num">${fmtNum(r.naive_lost_units, 0)}</td>
            <td class="num">${fmtNum(r.two_stage_lost_units, 0)}</td>
          </tr>`
        )
        .join("");
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

async function submitQA(question) {
  try {
    const res = await apiFetch("/analytics/qa", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
    const div = document.createElement("div");
    div.className = "qa-msg";
    let tblHtml = "";
    if (res.table_records && res.table_records.length) {
      const niceCols = {
        canonical_sku: "SKU",
        product_name: "Product",
        net_sales_amt: "Net Sales",
        gross_units_sold: "Sold",
        units_returned: "Returned",
        net_units: "Net Qty",
        asp: "Avg Price",
      };
      const cols = Object.keys(res.table_records[0]);
      tblHtml = `<div class="table-wrap mt-3"><table class="data-table"><thead><tr>${cols.map((c) => `<th>${esc(niceCols[c] || c.replace(/_/g, " "))}</th>`).join("")}</tr></thead><tbody>${res.table_records.slice(0, 6).map((row) => `<tr>${cols.map((c) => `<td>${esc(row[c])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
    }
    div.innerHTML = `
      <div class="qa-msg-q">${esc(question)}</div>
      <div class="qa-msg-a"><span class="pill ${res.answered ? "pill-ok" : "pill-warn"}" style="margin-right:6px">${res.answered ? "Done" : "Missing"}</span> ${esc(res.answer_text)}</div>
      ${tblHtml}`;
    $("#qa-thread").prepend(div);
  } catch (err) {
    toast(err.message, "err");
  }
}

function wireEvents() {
  $$(".nav-item").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));
  $$("[data-jump]").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.jump)));
  $("#btn-quick-upload").addEventListener("click", () => switchView("upload"));
  $("#btn-refresh").addEventListener("click", () => { loadKPIs(); loadQuarantine(); toast("Updated"); });

  $("#btn-menu").addEventListener("click", () => {
    const open = $("#sidebar").classList.toggle("open");
    $("#sidebar-backdrop").hidden = !open;
    $("#btn-menu").setAttribute("aria-expanded", String(open));
  });
  $("#sidebar-backdrop").addEventListener("click", () => {
    $("#sidebar").classList.remove("open");
    $("#sidebar-backdrop").hidden = true;
    $("#btn-menu").setAttribute("aria-expanded", "false");
  });

  $$(".tab-btn").forEach((btn) =>
    btn.addEventListener("click", () => {
      $$(".tab-btn").forEach((b) => {
        const isActive = b === btn;
        b.classList.toggle("active", isActive);
        b.setAttribute("aria-selected", String(isActive));
      });
      $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === btn.dataset.tab));
    })
  );

  const dz = $("#drop-zone"), fi = $("#file-input");
  dz.addEventListener("click", () => fi.click());
  dz.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") fi.click(); });
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => { e.preventDefault(); dz.classList.remove("dragover"); if (e.dataTransfer.files[0]) handleFileUpload(e.dataTransfer.files[0]); });
  fi.addEventListener("change", () => { if (fi.files[0]) handleFileUpload(fi.files[0]); });

  $("#btn-load-demo-csv").addEventListener("click", () => {
    const sampleCsv = [
      "receipt_no,product_ref,item_description,bill_dt,units,amount",
      "R1001,SKU-101,Filter Coffee 500g,2026-11-01,3,750.00",
      "R1002,SKU-102,Whole Milk 1L,2026-11-01,10,600.00",
      "R1003,SKU-103,Sourdough Bread,2026-11-02,4,480.00",
      "R1004,SKU-101,Filter Coffee 500g,BAD_DATE,2,500.00",
      "R1001,SKU-101,Filter Coffee 500g,2026-11-01,3,750.00",
      "R1005,SKU-104,Groundnut Oil 1L,2026-11-03,-1,-310.00",
    ].join("\n");
    handleFileUpload(new File([sampleCsv], "sample_retailer_messy.csv", { type: "text/csv" }));
  });

  $("#btn-approve-load").addEventListener("click", approveAndLoad);
  $("#health-search").addEventListener("input", renderQuarantineTable);
  $("#btn-export-quarantine").addEventListener("click", () => {
    if (!state.quarantineRows.length) return toast("No issues", "err");
    const cols = ["row_number", "rule_id", "reason", "net_amt_raw"];
    const csv = [cols.join(","), ...state.quarantineRows.map((r) => cols.map((c) => `"${String(r[c] ?? "").replace(/"/g, '""')}"`).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = `issues_${state.tenant}.csv`;
    a.click();
  });

  $("#form-replenish").addEventListener("submit", async (e) => {
    e.preventDefault();
    const numOrNull = (id) => ($(id).value === "" ? null : Number($(id).value));
    const inbStatus = $("#rep-inb-status").value || null;
    try {
      const rec = await apiFetch("/forecasting/replenish", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          product_id: $("#rep-sku").value.trim(),
          store_id: $("#rep-store").value.trim(),
          avg_daily_forecast: numOrNull("#rep-fcst"),
          daily_demand_std: numOrNull("#rep-std"),
          stock_on_hand: numOrNull("#rep-soh"),
          inbound_qty: inbStatus ? numOrNull("#rep-inb") : null,
          inbound_status: inbStatus,
          lead_time_days: numOrNull("#rep-lt") !== null ? Math.round(numOrNull("#rep-lt")) : null,
        }),
      });
      const box = $("#rep-result");
      box.hidden = false;
      box.innerHTML = `<div class="alert ${rec.status === "refused" ? "alert-warn" : "alert-ok"}"><strong>${rec.status === "refused" ? "Missing info" : rec.status === "healthy_stock" ? "OK" : "Order"}</strong> · ${esc(rec.explanation)}</div>`;
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $$(".chip").forEach((c) => c.addEventListener("click", () => { $("#inp-qa").value = c.dataset.q; submitQA(c.dataset.q); }));
  $("#form-qa").addEventListener("submit", (e) => { e.preventDefault(); const q = $("#inp-qa").value.trim(); if (q) submitQA(q); });

  const dlg = $("#auth-dialog");
  $("#btn-open-auth").addEventListener("click", () => {
    $("#auth-tenant").value = state.tenant;
    $("#auth-user").value = state.user;
    $("#auth-role").value = state.role;
    dlg.showModal();
  });
  $("#btn-close-auth").addEventListener("click", () => dlg.close());
  $("#btn-cancel-auth").addEventListener("click", () => dlg.close());
  $("#form-auth").addEventListener("submit", async (e) => {
    e.preventDefault();
    state.tenant = $("#auth-tenant").value.trim();
    state.user = $("#auth-user").value.trim();
    state.role = $("#auth-role").value;
    sessionStorage.setItem("meridian_tenant", state.tenant);
    sessionStorage.setItem("meridian_user", state.user);
    sessionStorage.setItem("meridian_role", state.role);
    state.pendingUpload = null;
    state.benchmarks = null;
    const mapBadge = $("#nav-mapping-badge");
    if (mapBadge) {
      mapBadge.hidden = true;
      mapBadge.textContent = "0";
    }
    const uploadBox = $("#upload-result-box");
    if (uploadBox) {
      uploadBox.hidden = true;
      uploadBox.innerHTML = "";
    }
    const qaThread = $("#qa-thread");
    if (qaThread) qaThread.innerHTML = "";
    const repResult = $("#rep-result");
    if (repResult) {
      repResult.hidden = true;
      repResult.innerHTML = "";
    }
    try {
      await ensureToken();
      dlg.close();
      renderMappingsWorkbench();
      await loadKPIs();
      await loadQuarantine();
      toast(`Switched to ${state.tenant}`);
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

(async function init() {
  wireEvents();
  try {
    await loadCanonicalFields();
    await ensureToken();
    await loadKPIs();
    await loadQuarantine();
    await loadTestEvidence();
  } catch (err) {
    toast(err.message, "err");
  }
})();
