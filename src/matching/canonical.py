"""Canonical retail schema fields, risk policies, and semantic requirements."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CanonicalField:
    name: str
    label: str
    expected_dtypes: tuple[str, ...]
    risk_tier: str  # 'low_risk' | 'high_risk'
    description: str
    synonyms: tuple[str, ...]
    requires_tax_confirmation: bool = False
    requires_unit_confirmation: bool = False
    forbidden_tokens: tuple[str, ...] = field(default_factory=tuple)


CANONICAL_FIELDS: tuple[CanonicalField, ...] = (
    CanonicalField(
        name="product_id",
        label="Product / SKU ID",
        expected_dtypes=("string", "integer"),
        risk_tier="low_risk",
        description="Retailer SKU, barcode, or item identifier.",
        synonyms=("product_id", "sku", "sku_id", "item_code", "stockcode", "stock_code", "product_ref", "barcode", "ean", "item_id", "art_no", "plu"),
    ),
    CanonicalField(
        name="product_name",
        label="Product Name",
        expected_dtypes=("string",),
        risk_tier="low_risk",
        description="Human-readable product title or item description.",
        synonyms=("product_name", "item_name", "item_desc", "description", "sku_label", "sku_name", "prod_desc", "title", "item_description"),
    ),
    CanonicalField(
        name="category",
        label="Category",
        expected_dtypes=("string",),
        risk_tier="low_risk",
        description="Product category or department.",
        synonyms=("category", "cat_name", "dept", "department", "product_group", "merch_cat", "sub_category"),
    ),
    CanonicalField(
        name="store_id",
        label="Store / Branch ID",
        expected_dtypes=("string", "integer"),
        risk_tier="low_risk",
        description="Store, branch, or outlet identifier.",
        synonyms=("store_id", "store_code", "outlet", "branch_no", "branch_id", "shop_id", "pos_loc", "location_id", "site_id"),
    ),
    CanonicalField(
        name="source_txn_id",
        label="Transaction / Bill ID",
        expected_dtypes=("string", "integer"),
        risk_tier="low_risk",
        description="Source invoice, receipt, or bill identifier.",
        synonyms=("invoice_no", "invoiceno", "bill_no", "bill_id", "txn_id", "receipt_no", "order_id", "ticket_id", "voucher_no"),
    ),
    CanonicalField(
        name="business_date",
        label="Sale / Business Date",
        expected_dtypes=("datetime", "date_string"),
        risk_tier="high_risk",
        description="Primary accounting date for sales or inventory snapshot.",
        synonyms=("business_date", "sale_date", "bill_date", "bill_dt", "invoicedate", "invoice_date", "txn_date", "txn_dt", "txn_day", "order_date", "date", "sales_dt"),
    ),
    CanonicalField(
        name="units_sold",
        label="Units Sold",
        expected_dtypes=("integer", "float", "numeric_string"),
        risk_tier="high_risk",
        description="Quantity of units sold (or signed quantity in POS feeds).",
        synonyms=("units_sold", "quantity", "qty", "qty_sold", "sold_qty", "units", "pcs", "nos", "sales_qty", "item_qty"),
        requires_unit_confirmation=True,
    ),
    CanonicalField(
        name="units_returned",
        label="Units Returned",
        expected_dtypes=("integer", "float", "numeric_string"),
        risk_tier="high_risk",
        description="Quantity of units returned or cancelled.",
        synonyms=("units_returned", "return_qty", "ret_qty", "returned_units", "refund_qty"),
        requires_unit_confirmation=True,
    ),
    CanonicalField(
        name="unit_price",
        label="Unit Selling Price",
        expected_dtypes=("float", "integer", "numeric_string"),
        risk_tier="high_risk",
        description="Price per single unit.",
        synonyms=("unit_price", "unitprice", "selling_price", "mrp", "rate", "item_price", "price_per_unit", "usp"),
    ),
    CanonicalField(
        name="gross_sales_amt",
        label="Gross Sales Amount",
        expected_dtypes=("float", "integer", "numeric_string"),
        risk_tier="high_risk",
        description="Gross sales value before returns/deductions.",
        synonyms=("gross_sales", "gross_amt", "gross_revenue", "gross_total", "bill_gross", "gross_value"),
        requires_tax_confirmation=True,
    ),
    CanonicalField(
        name="net_sales_amt",
        label="Net Sales Amount",
        expected_dtypes=("float", "integer", "numeric_string"),
        risk_tier="high_risk",
        description="Net sales revenue after returns & discounts, excluding pass-through tax.",
        synonyms=("net_sales", "net_amt", "net_amount", "net_revenue", "sales_value", "net_total", "taxable_sales", "excl_tax_sales", "before_tax_amt", "before_tax_sales"),
        requires_tax_confirmation=True,
    ),
    CanonicalField(
        name="discount_amt",
        label="Discount Amount",
        expected_dtypes=("float", "integer", "numeric_string"),
        risk_tier="high_risk",
        description="Promotional or line-level discount deduction.",
        synonyms=("discount", "discount_amt", "disc_amt", "markdown", "promo_disc"),
    ),
    CanonicalField(
        name="tax_amt",
        label="Tax / GST / VAT Amount",
        expected_dtypes=("float", "integer", "numeric_string"),
        risk_tier="high_risk",
        description="Sales tax, GST, or VAT amount.",
        synonyms=("tax_amt", "tax", "gst", "gst_amt", "vat", "vat_amt", "cgst_sgst"),
    ),
    CanonicalField(
        name="unit_of_measure",
        label="Unit of Measure",
        expected_dtypes=("string",),
        risk_tier="high_risk",
        description="Unit label such as pcs, kg, g, or l.",
        synonyms=("uom", "unit", "unit_of_measure", "pack_unit", "qty_unit"),
    ),
    CanonicalField(
        name="stock_on_hand",
        label="Stock on Hand",
        expected_dtypes=("integer", "float", "numeric_string"),
        risk_tier="high_risk",
        description="Available inventory quantity at snapshot time.",
        synonyms=("stock_on_hand", "soh", "closing_stock", "avail_stock", "inv_qty", "on_hand_qty", "curr_stock"),
    ),
    CanonicalField(
        name="inbound_qty",
        label="Inbound Stock Quantity",
        expected_dtypes=("integer", "float", "numeric_string"),
        risk_tier="high_risk",
        description="Ordered, confirmed, or received replenishment quantity.",
        synonyms=("inbound_qty", "on_order_qty", "po_qty", "incoming_stock", "in_transit_qty"),
    ),
    CanonicalField(
        name="is_stockout",
        label="Stockout Flag",
        expected_dtypes=("boolean", "integer", "string"),
        risk_tier="low_risk",
        description="Indicator of whether item was out of stock.",
        synonyms=("is_stockout", "stockout_flag", "oos", "out_of_stock", "zero_stock_flag"),
    ),
    CanonicalField(
        name="customer_id",
        label="Customer ID",
        expected_dtypes=("string", "integer", "float"),
        risk_tier="low_risk",
        description="Anonymised customer or loyalty identifier.",
        synonyms=("customer_id", "customerid", "cust_id", "member_id", "loyalty_no"),
    ),
    CanonicalField(
        name="country",
        label="Country / Region",
        expected_dtypes=("string",),
        risk_tier="low_risk",
        description="Country or market region.",
        synonyms=("country", "region", "market", "state"),
    ),
)

_BY_NAME: dict[str, CanonicalField] = {f.name: f for f in CANONICAL_FIELDS}


def get_canonical_field(name: str) -> CanonicalField | None:
    return _BY_NAME.get(name)
