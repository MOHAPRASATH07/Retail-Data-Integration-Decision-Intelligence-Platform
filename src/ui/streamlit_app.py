"""Phase 6: API-backed 8-Screen Streamlit UI with Stitch-inspired SaaS design tokens."""

from __future__ import annotations

import os
import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import pandas as pd
import plotly.express as px
import streamlit as st

from src.forecasting.demand_model import evaluate_cost_sensitivity, evaluate_forecasting_models, generate_censored_retail_panel
from src.matching.canonical import CANONICAL_FIELDS
from src.ui.api_client import PlatformAPIClient

st.set_page_config(page_title="Retail Data Intelligence", layout="wide")

# Stitch-inspired clean SaaS surface & semantic badge styling
st.markdown(
    """
    <style>
    .block-container { padding-top: 1.5rem; max-width: 1200px; }
    .kpi-card {
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 12px;
        padding: 1rem 1.15rem;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
    }
    .kpi-label { font-size: 0.78rem; color: #64748b; text-transform: uppercase; letter-spacing: 0.04em; }
    .kpi-val { font-size: 1.55rem; font-weight: 700; color: #0f172a; margin-top: 0.25rem; }
    .pill {
        display: inline-block; padding: 0.2rem 0.65rem; border-radius: 999px;
        font-size: 0.75rem; font-weight: 600;
    }
    .pill-ok { background: #dcfce7; color: #166534; }
    .pill-warn { background: #fef3c7; color: #92400e; }
    .pill-err { background: #fee2e2; color: #991b1b; }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource
def _get_api_client() -> PlatformAPIClient:
    return PlatformAPIClient(os.getenv("RETAIL_DB_PATH", "data/warehouse.duckdb"))


api = _get_api_client()

st.sidebar.title("Retail Intelligence")
st.sidebar.caption("Authenticated FastAPI REST Backend")
tenant_id = st.sidebar.text_input("Tenant ID", value="tenant_demo")
user_id = st.sidebar.text_input("User ID", value="business_owner")
role = st.sidebar.selectbox("Role", ["analyst", "admin", "viewer"])
retailer_id = st.sidebar.text_input("Retailer ID", value="ret_01")
source_id = st.sidebar.text_input("Source Feed ID", value="pos_csv")

screen = st.sidebar.radio(
    "Workflow Screens (PRD Order)",
    [
        "1. Upload Business Files",
        "2. Check What We Found",
        "3. Data Health",
        "4. Business Home",
        "5. Sales & Products",
        "6. Where Did This Number Come From?",
        "7. Stock & Replenishment",
        "8. Ask Your Business Data",
    ],
    key="nav_screen",
)

canonical_options = ["unmapped_ignore"] + [f.name for f in CANONICAL_FIELDS]


def _render_kpi_card(label: str, value: str) -> None:
    st.markdown(
        f'<div class="kpi-card"><div class="kpi-label">{label}</div><div class="kpi-val">{value}</div></div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Screen 1 — Upload Business Files
# ---------------------------------------------------------------------------
if screen == "1. Upload Business Files":
    st.header("Bring Your Business Data")
    st.write("Upload CSV or Excel exports through the authenticated FastAPI intake endpoint.")
    grain_type = st.selectbox("File grain", ["transaction", "daily"])
    uploaded = st.file_uploader("Choose CSV or Excel file", type=["csv", "xlsx", "xls"])

    if uploaded is not None:
        try:
            api.register_source(tenant_id, user_id, role, retailer_id, source_id, grain_type)
            res = api.profile_and_propose(tenant_id, user_id, role, source_id, uploaded.name, uploaded.getvalue())
            res["file_name"] = uploaded.name
            res["grain_type"] = grain_type
            st.session_state["pending_upload"] = res
            prof = res["profile"]
            drift = res["drift"]
            st.success(f"Detected **{prof['row_count']:,} rows** and **{prof['column_count']} columns** (`{prof['grain_hint']}`). Proceed to **2. Check What We Found**.")
            for w in prof.get("ambiguity_warnings", []):
                st.warning(w)
            if drift.get("has_drift"):
                st.error(
                    f"Schema drift detected! New: {drift['new_columns']} | Removed: {drift['removed_columns']} | Suspected renames: {drift['suspected_renames']}"
                )
        except Exception as exc:
            st.error(str(exc))

# ---------------------------------------------------------------------------
# Screen 2 — Check What We Found
# ---------------------------------------------------------------------------
elif screen == "2. Check What We Found":
    st.header("Check What We Found")
    pending = st.session_state.get("pending_upload")
    if not pending:
        st.info("Upload a file on Screen 1 first.")
    else:
        st.write(f"Reviewing **{pending['file_name']}** ({pending['profile']['row_count']:,} rows). AI proposes; you approve.")
        chosen_map: dict[str, str] = {}
        for prop in pending["proposals"]:
            c1, c2, c3 = st.columns([2, 3, 2])
            with c1:
                st.markdown(f"**`{prop['source_column']}`**")
                st.caption(f"Status: `{prop['status']}` | Conf: {prop['confidence']:.2f}")
            with c2:
                st.write("; ".join(prop.get("reasons", [])) or "No strong match")
                if prop.get("semantic_flags"):
                    st.warning("Flags: " + ", ".join(prop["semantic_flags"]))
            with c3:
                sug = prop.get("suggested_field")
                idx = canonical_options.index(sug) if sug in canonical_options else 0
                chosen_map[prop["source_column"]] = st.selectbox(
                    f"Map `{prop['source_column']}`",
                    canonical_options,
                    index=idx,
                    key=f"map_{prop['source_column']}",
                )

        st.divider()
        tax_mode = st.selectbox("Confirm tax treatment (required before calculating Net Sales)", ["unknown", "exclusive", "inclusive"])
        uom = st.selectbox("Confirm base unit of measure", ["pcs", "kg", "ltr"])

        if st.button("Approve Mapping & Load to Warehouse", type="primary"):
            try:
                res = api.approve_and_load(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    role=role,
                    staging_id=pending["staging_id"],
                    retailer_id=retailer_id,
                    source_id=source_id,
                    mappings=chosen_map,
                    tax_mode=tax_mode,
                    unit_of_measure=uom,
                    grain_type=pending["grain_type"],
                    allow_drift_override=True,
                )
                if res["status"] == "loaded" and res["reconciliation_passed"]:
                    st.success(res["message"])
                elif res["status"] == "duplicate_file_skipped":
                    st.info(res["message"])
                else:
                    st.error(res["message"])
                st.json(res)
            except Exception as exc:
                st.error(str(exc))

# ---------------------------------------------------------------------------
# Screen 3 — Data Health
# ---------------------------------------------------------------------------
elif screen == "3. Data Health":
    st.header("Data Health & Quarantined Rows")
    try:
        q = api.get_quarantine(tenant_id, user_id, role)
        st.metric("Quarantined Rows Needing Review", q["count"])
        if q["count"] == 0:
            st.success("No quarantined rows for this tenant.")
        else:
            qdf = pd.DataFrame(q["rows"])
            st.dataframe(qdf[["upload_id", "row_number", "rule_id", "reason", "net_amt_raw"]], use_container_width=True)
            st.download_button("Download Issue Rows (CSV)", qdf.to_csv(index=False), file_name="quarantined_issues.csv")
    except Exception as exc:
        st.error(str(exc))

# ---------------------------------------------------------------------------
# Screen 4 — Business Home
# ---------------------------------------------------------------------------
elif screen == "4. Business Home":
    st.header("Your Business at a Glance")
    try:
        data = api.get_kpis(tenant_id, user_id, role)
        s = data["summary"]
        pill_cls = "pill-ok" if s["status"] == "VERIFIED" else ("pill-warn" if s["status"] == "EMPTY" else "pill-err")
        st.markdown(
            f'<span class="pill {pill_cls}">STATUS: {s["status"]}</span> &nbsp; '
            f'Tax Mode: <code>{s["tax_mode"]}</code> · UOM: <code>{s["unit_of_measure"]}</code>',
            unsafe_allow_html=True,
        )
        for w in s.get("warnings", []):
            st.warning(w)
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            _render_kpi_card("Net Sales", f"{s['net_sales_amt']:,.2f}" if s["net_sales_amt"] is not None else "Blocked / N/A")
        with c2:
            _render_kpi_card("Net Units Sold", f"{s['net_units']:,.1f}" if s["net_units"] is not None else "Blocked / N/A")
        with c3:
            _render_kpi_card("Avg Selling Price", f"{s['avg_selling_price']:,.2f}" if s["avg_selling_price"] is not None else "N/A")
        with c4:
            _render_kpi_card("Stock Availability", f"{s['stock_availability_pct']:.1f}%" if s["stock_availability_pct"] is not None else "N/A")
        st.info(s["inventory_status_note"])
    except Exception as exc:
        st.error(str(exc))

# ---------------------------------------------------------------------------
# Screen 5 — Sales & Products
# ---------------------------------------------------------------------------
elif screen == "5. Sales & Products":
    st.header("What Is Selling in Your Business?")
    try:
        data = api.get_kpis(tenant_id, user_id, role)
        trend = pd.DataFrame(data["daily_trend"])
        prods = pd.DataFrame(data["top_products"])
        if trend.empty:
            st.info("No validated sales data loaded yet.")
        else:
            st.plotly_chart(px.line(trend, x="business_date", y="net_sales_amt", title="Daily Net Sales"), use_container_width=True)
            st.dataframe(prods, use_container_width=True)
    except Exception as exc:
        st.error(str(exc))

# ---------------------------------------------------------------------------
# Screen 6 — Where Did This Number Come From?
# ---------------------------------------------------------------------------
elif screen == "6. Where Did This Number Come From?":
    st.header("Where Did This Number Come From? (Lineage & Audit)")
    try:
        rows = api.get_lineage(tenant_id, user_id, role)["rows"]
        if not rows:
            st.info("No lineage records yet.")
        else:
            st.dataframe(pd.DataFrame(rows), use_container_width=True)
    except Exception as exc:
        st.error(str(exc))

# ---------------------------------------------------------------------------
# Screen 7 — Stock & Replenishment
# ---------------------------------------------------------------------------
elif screen == "7. Stock & Replenishment":
    st.header("Stock & Constrained Replenishment")
    with st.expander("Run Fixed-Origin Stockout Demand & Cost Sensitivity Benchmark (Simulated Panel)"):
        if st.button("Run Benchmark & Sensitivity"):
            panel = generate_censored_retail_panel()
            report = evaluate_forecasting_models(panel, test_days=14)
            sens = evaluate_cost_sensitivity(panel, test_days=14)
            st.write(f"Best by MAE: `{report['best_model_by_mae']}` | Best by Cost (default): `{report['best_model_by_decision_cost']}`")
            st.dataframe(pd.DataFrame(report["models"]), use_container_width=True)
            st.subheader("Cost & Lead-Time Sensitivity")
            st.dataframe(pd.DataFrame(sens), use_container_width=True)

    st.subheader("Constrained Reorder Calculator")
    c1, c2 = st.columns(2)
    with c1:
        sku = st.text_input("Product ID", "SKU_001")
        soh = st.number_input("Current Stock on Hand (-1 if unknown)", value=-1.0)
        fcst = st.number_input("Expected Daily Demand (-1 if unknown)", value=15.0)
    with c2:
        lt = st.number_input("Supplier Lead Time Days (0 if unknown)", value=0)
        inbound = st.number_input("Inbound Quantity", value=0.0)
        inb_status = st.selectbox("Inbound Status", ["missing", "none", "ordered", "confirmed", "received"])

    try:
        rec = api.compute_replenish(
            tenant_id,
            user_id,
            role,
            {
                "product_id": sku,
                "store_id": "STORE_01",
                "avg_daily_forecast": None if fcst < 0 else fcst,
                "daily_demand_std": 4.0,
                "stock_on_hand": None if soh < 0 else soh,
                "inbound_qty": None if inb_status == "missing" else inbound,
                "inbound_status": None if inb_status == "missing" else inb_status,
                "lead_time_days": None if lt <= 0 else int(lt),
            },
        )
        if rec["status"] == "refused":
            st.warning(rec["explanation"])
        else:
            st.success(rec["explanation"])
    except Exception as exc:
        st.error(str(exc))

# ---------------------------------------------------------------------------
# Screen 8 — Ask Your Business Data
# ---------------------------------------------------------------------------
elif screen == "8. Ask Your Business Data":
    st.header("Ask a Question About Your Business")
    q = st.text_input("Ask using governed metrics", "What are total sales and top selling products?")
    if st.button("Ask"):
        try:
            resp = api.ask_qa(tenant_id, user_id, role, q)
            if resp["answered"]:
                st.success(resp["answer_text"])
            else:
                st.warning(resp["answer_text"])
            st.caption(f"Metric template: `{resp['metric_used']}` | Missing data: {resp['missing_data']}")
            if resp["table_records"]:
                st.dataframe(pd.DataFrame(resp["table_records"]), use_container_width=True)
        except Exception as exc:
            st.error(str(exc))
