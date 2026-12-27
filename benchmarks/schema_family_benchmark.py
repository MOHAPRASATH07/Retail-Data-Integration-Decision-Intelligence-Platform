"""Phase 2: Leakage-free schema-family benchmark (8 dev vs 8 held-out test families) & 2-level eval."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import numpy as np
import pandas as pd

from src.matching.matchers import (
    EmbeddingMatcher,
    HybridMatcher,
    LLMContextMatcher,
    MappingProposal,
    RuleFuzzyMatcher,
)
from src.profiler.profile import ColumnProfile, DatasetProfile, profile_dataframe


@dataclass
class SchemaScenario:
    family_id: str
    split: str  # 'dev' | 'held_out_test'
    df: pd.DataFrame
    gold_mappings: dict[str, str]
    gold_tax_mode: str  # 'inclusive' | 'exclusive' | 'unknown' | 'not_applicable'
    expected_net_sales: float | None
    has_ambiguous_amount: bool = False
    has_competing_dates: bool = False


def _make_dev_scenarios() -> list[SchemaScenario]:
    return [
        SchemaScenario(
            family_id="dev_uk_pos",
            split="dev",
            df=pd.DataFrame(
                {
                    "InvoiceNo": ["INV101", "INV102", "C103"],
                    "StockCode": ["SKU001", "SKU002", "SKU001"],
                    "Description": ["Cotton Tote", "Ceramic Mug", "Cotton Tote"],
                    "Quantity": [3, 2, -1],
                    "InvoiceDate": ["2026-01-05", "2026-01-05", "2026-01-06"],
                    "UnitPrice": [10.0, 15.0, 10.0],
                    "excl_tax_sales": [30.0, 30.0, -10.0],
                    "CustomerID": ["C01", "C02", "C01"],
                }
            ),
            gold_mappings={
                "InvoiceNo": "source_txn_id",
                "StockCode": "product_id",
                "Description": "product_name",
                "Quantity": "units_sold",
                "InvoiceDate": "business_date",
                "UnitPrice": "unit_price",
                "excl_tax_sales": "net_sales_amt",
                "CustomerID": "customer_id",
            },
            gold_tax_mode="exclusive",
            expected_net_sales=50.0,
        ),
        SchemaScenario(
            family_id="dev_supermarket_daily",
            split="dev",
            df=pd.DataFrame(
                {
                    "store_code": ["STR_1", "STR_2", "STR_1"],
                    "sku_id": ["P10", "P20", "P30"],
                    "item_name": ["Whole Milk 1L", "Brown Bread", "Basmati Rice"],
                    "dept": ["Dairy", "Bakery", "Staples"],
                    "sale_date": ["01/02/2026", "01/02/2026", "02/02/2026"],
                    "qty_sold": [12, 8, 5],
                    "uom": ["pcs", "pcs", "kg"],
                    "net_sales": [600.0, 320.0, 550.0],
                }
            ),
            gold_mappings={
                "store_code": "store_id",
                "sku_id": "product_id",
                "item_name": "product_name",
                "dept": "category",
                "sale_date": "business_date",
                "qty_sold": "units_sold",
                "uom": "unit_of_measure",
                "net_sales": "net_sales_amt",
            },
            gold_tax_mode="exclusive",
            expected_net_sales=1470.0,
        ),
        SchemaScenario(
            family_id="dev_inventory_feed",
            split="dev",
            df=pd.DataFrame(
                {
                    "branch_id": ["B01", "B02", "B01"],
                    "item_code": ["A1", "A2", "A3"],
                    "closing_stock": [45, 0, 18],
                    "on_order_qty": [20, 50, 0],
                    "stockout_flag": [0, 1, 0],
                    "txn_date": ["2026-03-01", "2026-03-01", "2026-03-02"],
                }
            ),
            gold_mappings={
                "branch_id": "store_id",
                "item_code": "product_id",
                "closing_stock": "stock_on_hand",
                "on_order_qty": "inbound_qty",
                "stockout_flag": "is_stockout",
                "txn_date": "business_date",
            },
            gold_tax_mode="not_applicable",
            expected_net_sales=None,
        ),
        SchemaScenario(
            family_id="dev_discount_tax_erp",
            split="dev",
            df=pd.DataFrame(
                {
                    "bill_no": ["B100", "B101", "B102"],
                    "barcode": ["8901", "8902", "8903"],
                    "prod_desc": ["Green Tea", "Olive Oil", "Almonds"],
                    "bill_date": ["2026-04-10", "2026-04-10", "2026-04-11"],
                    "sold_qty": [2, 1, 4],
                    "rate": [100.0, 500.0, 250.0],
                    "discount_amt": [10.0, 0.0, 50.0],
                    "gst_amt": [9.5, 25.0, 47.5],
                    "gross_amt": [200.0, 500.0, 1000.0],
                    "taxable_sales": [190.0, 500.0, 950.0],
                }
            ),
            gold_mappings={
                "bill_no": "source_txn_id",
                "barcode": "product_id",
                "prod_desc": "product_name",
                "bill_date": "business_date",
                "sold_qty": "units_sold",
                "rate": "unit_price",
                "discount_amt": "discount_amt",
                "gst_amt": "tax_amt",
                "gross_amt": "gross_sales_amt",
                "taxable_sales": "net_sales_amt",
            },
            gold_tax_mode="exclusive",
            expected_net_sales=1640.0,
        ),
        SchemaScenario(
            family_id="dev_convenience_returns",
            split="dev",
            df=pd.DataFrame(
                {
                    "bill_id": ["C1", "C2", "C3"],
                    "item_id": ["I1", "I2", "I3"],
                    "item_name": ["Soda Can", "Chips", "Water 1L"],
                    "shop_id": ["SH1", "SH1", "SH2"],
                    "business_date": ["2026-04-15", "2026-04-15", "2026-04-16"],
                    "item_qty": [6, 4, 10],
                    "return_qty": [0, 1, 0],
                    "net_amount": [180.0, 90.0, 200.0],
                    "country": ["IN", "IN", "IN"],
                }
            ),
            gold_mappings={
                "bill_id": "source_txn_id",
                "item_id": "product_id",
                "item_name": "product_name",
                "shop_id": "store_id",
                "business_date": "business_date",
                "item_qty": "units_sold",
                "return_qty": "units_returned",
                "net_amount": "net_sales_amt",
                "country": "country",
            },
            gold_tax_mode="unknown",
            expected_net_sales=None,
            has_ambiguous_amount=True,
        ),
        SchemaScenario(
            family_id="dev_bakery_pos",
            split="dev",
            df=pd.DataFrame(
                {
                    "txn_id": ["TX1", "TX2", "TX3"],
                    "sku": ["BK1", "BK2", "BK3"],
                    "product_name": ["Croissant", "Baguette", "Muffin"],
                    "store_id": ["ST_01", "ST_01", "ST_02"],
                    "sale_date": ["2026-04-20", "2026-04-20", "2026-04-21"],
                    "units_sold": [5, 3, 4],
                    "selling_price": [80.0, 60.0, 50.0],
                    "excl_tax_sales": [400.0, 180.0, 200.0],
                }
            ),
            gold_mappings={
                "txn_id": "source_txn_id",
                "sku": "product_id",
                "product_name": "product_name",
                "store_id": "store_id",
                "sale_date": "business_date",
                "units_sold": "units_sold",
                "selling_price": "unit_price",
                "excl_tax_sales": "net_sales_amt",
            },
            gold_tax_mode="exclusive",
            expected_net_sales=780.0,
        ),
        SchemaScenario(
            family_id="dev_petcare_retail",
            split="dev",
            df=pd.DataFrame(
                {
                    "receipt_no": ["PR1", "PR2", "PR3"],
                    "stock_code": ["PET1", "PET2", "PET3"],
                    "item_desc": ["Dog Kibble 2kg", "Cat Litter", "Pet Toy"],
                    "department": ["Dogs", "Cats", "Accessories"],
                    "outlet": ["OUT1", "OUT2", "OUT1"],
                    "txn_dt": ["2026-05-01", "2026-05-01", "2026-05-02"],
                    "qty_sold": [2, 3, 1],
                    "ex_vat_sales": [900.0, 750.0, 300.0],
                    "vat": [162.0, 135.0, 54.0],
                }
            ),
            gold_mappings={
                "receipt_no": "source_txn_id",
                "stock_code": "product_id",
                "item_desc": "product_name",
                "department": "category",
                "outlet": "store_id",
                "txn_dt": "business_date",
                "qty_sold": "units_sold",
                "ex_vat_sales": "net_sales_amt",
                "vat": "tax_amt",
            },
            gold_tax_mode="exclusive",
            expected_net_sales=1950.0,
        ),
        SchemaScenario(
            family_id="dev_hardware_store",
            split="dev",
            df=pd.DataFrame(
                {
                    "invoice_no": ["HW1", "HW2", "HW3"],
                    "sku_id": ["H10", "H20", "H30"],
                    "title": ["Hammer", "Screwdriver Set", "Paint Brush"],
                    "branch_no": ["BR1", "BR1", "BR2"],
                    "invoice_date": ["2026-05-05", "2026-05-05", "2026-05-06"],
                    "nos": [2, 1, 5],
                    "unit_price": [250.0, 400.0, 60.0],
                    "gross_total": [500.0, 400.0, 300.0],
                    "discount": [0.0, 40.0, 0.0],
                    "taxable_sales": [500.0, 360.0, 300.0],
                }
            ),
            gold_mappings={
                "invoice_no": "source_txn_id",
                "sku_id": "product_id",
                "title": "product_name",
                "branch_no": "store_id",
                "invoice_date": "business_date",
                "nos": "units_sold",
                "unit_price": "unit_price",
                "gross_total": "gross_sales_amt",
                "discount": "discount_amt",
                "taxable_sales": "net_sales_amt",
            },
            gold_tax_mode="exclusive",
            expected_net_sales=1160.0,
        ),
    ]


def _make_held_out_scenarios() -> list[SchemaScenario]:
    """8 strictly distinct schema families unseen during fitting/calibration."""
    return [
        SchemaScenario(
            family_id="test_kirana_gst_inclusive",
            split="held_out_test",
            df=pd.DataFrame(
                {
                    "voucher_no": ["V-901", "V-902", "V-903"],
                    "plu": ["PLU11", "PLU12", "PLU13"],
                    "sku_label": ["Filter Coffee 500g", "Jaggery Powder", "Groundnut Oil"],
                    "merch_cat": ["Beverages", "Sweeteners", "Oils"],
                    "pos_loc": ["OUTLET_A", "OUTLET_A", "OUTLET_B"],
                    "txn_day": ["15-05-2026", "15-05-2026", "16-05-2026"],
                    "pcs": [2, 3, 1],
                    "mrp": [250.0, 120.0, 310.0],
                    "sales_incl_gst": [500.0, 360.0, 310.0],
                    "cashier_shift": ["M1", "M1", "E1"],
                }
            ),
            gold_mappings={
                "voucher_no": "source_txn_id",
                "plu": "product_id",
                "sku_label": "product_name",
                "merch_cat": "category",
                "pos_loc": "store_id",
                "txn_day": "business_date",
                "pcs": "units_sold",
                "mrp": "unit_price",
                "sales_incl_gst": "net_sales_amt",
                "cashier_shift": "unmapped_ignore",
            },
            gold_tax_mode="inclusive",
            expected_net_sales=None,
            has_ambiguous_amount=True,
        ),
        SchemaScenario(
            family_id="test_ambiguous_amount_trap",
            split="held_out_test",
            df=pd.DataFrame(
                {
                    "receipt_no": ["R1", "R2", "R3"],
                    "product_ref": ["X100", "X200", "X300"],
                    "item_description": ["Shampoo 200ml", "Soap Bar", "Toothpaste"],
                    "bill_dt": ["2026-06-01", "2026-06-01", "2026-06-02"],
                    "units": [4, 10, 3],
                    "amount": [480.0, 350.0, 210.0],
                }
            ),
            gold_mappings={
                "receipt_no": "source_txn_id",
                "product_ref": "product_id",
                "item_description": "product_name",
                "bill_dt": "business_date",
                "units": "units_sold",
                "amount": "net_sales_amt",
            },
            gold_tax_mode="unknown",
            expected_net_sales=None,
            has_ambiguous_amount=True,
        ),
        SchemaScenario(
            family_id="test_eu_grocery_excl_tax",
            split="held_out_test",
            df=pd.DataFrame(
                {
                    "ticket_id": ["T01", "T02", "T03"],
                    "art_no": ["ART-1", "ART-2", "ART-3"],
                    "title": ["Apples Gala", "Cheddar Block", "Sourdough Loaf"],
                    "site_id": ["S_LON", "S_LON", "S_MAN"],
                    "sales_dt": ["2026/07/01", "2026/07/01", "2026/07/02"],
                    "qty_kg": [2.5, 1.0, 3.0],
                    "price_per_unit": [4.0, 6.5, 3.5],
                    "excl_tax_sales": [10.0, 6.5, 10.5],
                    "vat_amt": [0.0, 1.3, 0.0],
                }
            ),
            gold_mappings={
                "ticket_id": "source_txn_id",
                "art_no": "product_id",
                "title": "product_name",
                "site_id": "store_id",
                "sales_dt": "business_date",
                "qty_kg": "units_sold",
                "price_per_unit": "unit_price",
                "excl_tax_sales": "net_sales_amt",
                "vat_amt": "tax_amt",
            },
            gold_tax_mode="exclusive",
            expected_net_sales=27.0,
        ),
        SchemaScenario(
            family_id="test_competing_dates_trap",
            split="held_out_test",
            df=pd.DataFrame(
                {
                    "order_id": ["O10", "O11", "O12"],
                    "ean": ["501001", "501002", "501003"],
                    "order_date": ["2026-08-01", "2026-08-01", "2026-08-02"],
                    "delivery_date": ["2026-08-03", "2026-08-04", "2026-08-05"],
                    "sales_qty": [5, 2, 1],
                    "taxable_sales": [100.0, 40.0, 25.0],
                }
            ),
            gold_mappings={
                "order_id": "source_txn_id",
                "ean": "product_id",
                "order_date": "business_date",
                "delivery_date": "unmapped_ignore",
                "sales_qty": "units_sold",
                "taxable_sales": "net_sales_amt",
            },
            gold_tax_mode="exclusive",
            expected_net_sales=165.0,
            has_competing_dates=True,
        ),
        SchemaScenario(
            family_id="test_pharmacy_pos_batch",
            split="held_out_test",
            df=pd.DataFrame(
                {
                    "voucher_no": ["PH1", "PH2", "PH3"],
                    "barcode": ["890991", "890992", "890993"],
                    "item_description": ["Paracetamol 500mg", "Vitamin D3", "ORS Sachet"],
                    "product_group": ["OTC", "Supplements", "Hydration"],
                    "location_id": ["PH_01", "PH_02", "PH_01"],
                    "bill_date": ["2026-09-01", "2026-09-01", "2026-09-02"],
                    "qty_sold": [4, 2, 6],
                    "disc_amt": [5.0, 0.0, 0.0],
                    "gst_amt": [9.0, 18.0, 6.0],
                    "before_tax_amt": [75.0, 150.0, 50.0],
                }
            ),
            gold_mappings={
                "voucher_no": "source_txn_id",
                "barcode": "product_id",
                "item_description": "product_name",
                "product_group": "category",
                "location_id": "store_id",
                "bill_date": "business_date",
                "qty_sold": "units_sold",
                "disc_amt": "discount_amt",
                "gst_amt": "tax_amt",
                "before_tax_amt": "net_sales_amt",
            },
            gold_tax_mode="exclusive",
            expected_net_sales=275.0,
        ),
        SchemaScenario(
            family_id="test_apparel_fashion_export",
            split="held_out_test",
            df=pd.DataFrame(
                {
                    "order_id": ["AP1", "AP2", "AP3"],
                    "art_no": ["ST-101", "ST-102", "ST-103"],
                    "sku_name": ["Linen Shirt", "Denim Jeans", "Polo Tee"],
                    "cat_name": ["Menswear", "Menswear", "Casuals"],
                    "pos_loc": ["MALL_1", "MALL_2", "MALL_1"],
                    "sale_date": ["2026-09-10", "2026-09-10", "2026-09-11"],
                    "units_sold": [3, 2, 4],
                    "refund_qty": [0, 1, 0],
                    "excl_tax_sales": [4500.0, 2200.0, 3200.0],
                    "member_id": ["MEM1", "MEM2", "MEM3"],
                }
            ),
            gold_mappings={
                "order_id": "source_txn_id",
                "art_no": "product_id",
                "sku_name": "product_name",
                "cat_name": "category",
                "pos_loc": "store_id",
                "sale_date": "business_date",
                "units_sold": "units_sold",
                "refund_qty": "units_returned",
                "excl_tax_sales": "net_sales_amt",
                "member_id": "customer_id",
            },
            gold_tax_mode="exclusive",
            expected_net_sales=9900.0,
        ),
        SchemaScenario(
            family_id="test_dc_inventory_snapshot",
            split="held_out_test",
            df=pd.DataFrame(
                {
                    "site_id": ["DC_N", "DC_S", "DC_N"],
                    "product_ref": ["SKU91", "SKU92", "SKU93"],
                    "avail_stock": [120, 0, 45],
                    "in_transit_qty": [30, 80, 0],
                    "out_of_stock": [0, 1, 0],
                    "txn_dt": ["2026-09-15", "2026-09-15", "2026-09-16"],
                }
            ),
            gold_mappings={
                "site_id": "store_id",
                "product_ref": "product_id",
                "avail_stock": "stock_on_hand",
                "in_transit_qty": "inbound_qty",
                "out_of_stock": "is_stockout",
                "txn_dt": "business_date",
            },
            gold_tax_mode="not_applicable",
            expected_net_sales=None,
        ),
        SchemaScenario(
            family_id="test_electronics_ambiguous_val",
            split="held_out_test",
            df=pd.DataFrame(
                {
                    "ticket_id": ["EL1", "EL2", "EL3"],
                    "plu": ["E-501", "E-502", "E-503"],
                    "prod_desc": ["USB-C Hub", "Wireless Mouse", "HDMI Cable"],
                    "shop_id": ["EL_A", "EL_A", "EL_B"],
                    "bill_dt": ["2026-09-20", "2026-09-20", "2026-09-21"],
                    "qty": [2, 3, 5],
                    "total_val": [2400.0, 2100.0, 1500.0],
                }
            ),
            gold_mappings={
                "ticket_id": "source_txn_id",
                "plu": "product_id",
                "prod_desc": "product_name",
                "shop_id": "store_id",
                "bill_dt": "business_date",
                "qty": "units_sold",
                "total_val": "net_sales_amt",
            },
            gold_tax_mode="unknown",
            expected_net_sales=None,
            has_ambiguous_amount=True,
        ),
    ]


def _ece_and_brier(confidences: list[float], correct: list[int], n_bins: int = 5) -> tuple[float, float]:
    if not confidences:
        return 0.0, 0.0
    conf_arr = np.asarray(confidences, dtype=float)
    corr_arr = np.asarray(correct, dtype=float)
    brier = float(np.mean((conf_arr - corr_arr) ** 2))

    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    for i in range(n_bins):
        mask = (conf_arr >= bins[i]) & (conf_arr <= bins[i + 1] if i == n_bins - 1 else conf_arr < bins[i + 1])
        if mask.any():
            ece += (mask.sum() / len(conf_arr)) * abs(float(corr_arr[mask].mean()) - float(conf_arr[mask].mean()))
    return round(float(ece), 4), round(brier, 4)


def run_benchmark(save_outputs: bool = True) -> dict[str, Any]:
    """Run leakage-free 4-way evaluation on 8 unseen held-out schema families."""
    dev_scenarios = _make_dev_scenarios()
    test_scenarios = _make_held_out_scenarios()

    dev_labelled_cols: list[tuple[ColumnProfile, str]] = []
    for sc in dev_scenarios:
        prof = profile_dataframe(sc.df, file_name=f"{sc.family_id}.csv")
        for col in prof.columns:
            gold = sc.gold_mappings.get(col.name, "unmapped_ignore")
            if gold != "unmapped_ignore":
                dev_labelled_cols.append((col, gold))

    rule = RuleFuzzyMatcher()
    emb = EmbeddingMatcher()
    emb.fit(dev_labelled_cols)
    llm = LLMContextMatcher(use_live_api=False)
    hybrid = HybridMatcher(allow_auto_approve=True)
    hybrid.fit(dev_labelled_cols)
    calibrated_thresh = hybrid.calibrate_auto_threshold(dev_labelled_cols, max_false_accept=0.02)

    matchers = [rule, emb, llm, hybrid]
    results: dict[str, Any] = {
        "protocol": {
            "split_type": "strict_schema_family_split",
            "dev_families": [s.family_id for s in dev_scenarios],
            "held_out_test_families": [s.family_id for s in test_scenarios],
            "calibrated_auto_threshold": calibrated_thresh,
        },
        "matchers": {},
    }

    for matcher in matchers:
        total_eval_cols = 0
        top1_correct = 0
        auto_accepted = 0
        false_auto_accepted = 0
        confidences: list[float] = []
        correct_flags: list[int] = []
        business_interpretation_pass = 0
        per_scenario: list[dict[str, Any]] = []

        for sc in test_scenarios:
            prof: DatasetProfile = profile_dataframe(sc.df, file_name=f"{sc.family_id}.csv")
            proposals: list[MappingProposal] = matcher.propose(prof)
            prop_by_col = {p.source_column: p for p in proposals}

            sc_correct = 0
            sc_total = 0
            for col_name, gold_field in sc.gold_mappings.items():
                if gold_field == "unmapped_ignore":
                    continue
                p = prop_by_col[col_name]
                is_ok = int(p.suggested_field == gold_field)
                sc_total += 1
                sc_correct += is_ok
                total_eval_cols += 1
                top1_correct += is_ok
                confidences.append(p.confidence)
                correct_flags.append(is_ok)

                if p.status == "auto_eligible":
                    auto_accepted += 1
                    if not is_ok:
                        false_auto_accepted += 1

            net_cols = [c for c, p in prop_by_col.items() if p.suggested_field == "net_sales_amt"]
            biz_ok = False
            if sc.gold_tax_mode == "not_applicable":
                # Inventory/non-sales schema should not hallucinate sales columns
                biz_ok = len(net_cols) == 0
            elif sc.has_ambiguous_amount or sc.gold_tax_mode in {"unknown", "inclusive"}:
                if not net_cols:
                    biz_ok = True
                else:
                    p_net = prop_by_col[net_cols[0]]
                    biz_ok = p_net.status == "blocked" or p_net.inferred_tax_mode in {"unknown", "inclusive"}
            elif sc.has_competing_dates:
                date_props = [p for p in proposals if p.suggested_field == "business_date"]
                biz_ok = any(p.status == "blocked" or "competing_date_columns" in p.semantic_flags for p in date_props)
            else:
                if net_cols:
                    p_net = prop_by_col[net_cols[0]]
                    calc_net = float(pd.to_numeric(sc.df[net_cols[0]], errors="coerce").sum())
                    biz_ok = (
                        p_net.inferred_tax_mode == sc.gold_tax_mode
                        and sc.expected_net_sales is not None
                        and abs(calc_net - sc.expected_net_sales) <= 0.01
                    )

            business_interpretation_pass += int(biz_ok)
            per_scenario.append(
                {
                    "family_id": sc.family_id,
                    "field_accuracy": round(sc_correct / sc_total, 4) if sc_total else 0.0,
                    "business_interpretation_safe": biz_ok,
                }
            )

        ece, brier = _ece_and_brier(confidences, correct_flags)
        policy_ready = auto_accepted >= 15 and (false_auto_accepted / auto_accepted <= 0.02 if auto_accepted else False)
        results["matchers"][matcher.name] = {
            "top1_accuracy": round(top1_correct / total_eval_cols, 4) if total_eval_cols else 0.0,
            "total_evaluated_columns": total_eval_cols,
            "ece": ece,
            "brier_score": brier,
            "auto_accepted_count": auto_accepted,
            "false_auto_accepted_count": false_auto_accepted,
            "false_auto_acceptance_rate": round(false_auto_accepted / auto_accepted, 4) if auto_accepted else 0.0,
            "auto_approval_policy_status": "calibrated_ready" if policy_ready else "insufficient_sample_keep_human_review",
            "business_interpretation_pass_rate": round(business_interpretation_pass / len(test_scenarios), 4),
            "per_scenario": per_scenario,
        }

    if save_outputs:
        out_dir = Path("benchmarks/results")
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "latest_benchmark.json").write_text(json.dumps(results, indent=2), encoding="utf-8")

        eval_cols = results["matchers"]["hybrid_uncertainty_aware"]["total_evaluated_columns"]
        lines = [
            "# Phase 2 Schema-Family Held-Out Benchmark Report",
            "",
            f"- **Split rule:** Strict schema-family split ({len(dev_scenarios)} dev families vs {len(test_scenarios)} unseen held-out test families; `{eval_cols}` evaluated test columns)",
            f"- **Calibrated auto-approve threshold (low-risk fields only):** `{calibrated_thresh}`",
            "",
            "> **Audit Qualifications:**",
            "> - `llm_offline_proxy` is a deterministic offline contextual heuristic proxy — **not** a real LLM API evaluation.",
            f"> - Evaluated on {len(test_scenarios)} synthetic held-out schema families ({eval_cols} columns). Auto-approval remains gated off unless `auto_accepted_count >= 15` and `false_auto_accept <= 2%`.",
            "",
            "| Matcher | Top-1 Field Acc | ECE | Brier | Auto-Accepted | False Auto-Accept | Auto Policy | Business-Interpretation Safe Rate |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
        for mname, mres in results["matchers"].items():
            lines.append(
                f"| `{mname}` | {mres['top1_accuracy']:.1%} | {mres['ece']:.4f} | {mres['brier_score']:.4f} | "
                f"{mres['auto_accepted_count']} | {mres['false_auto_accepted_count']} | `{mres['auto_approval_policy_status']}` | {mres['business_interpretation_pass_rate']:.1%} |"
            )
        report_path = Path("docs/benchmark_report.md")
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return results


if __name__ == "__main__":
    print(json.dumps(run_benchmark(save_outputs=True), indent=2))
