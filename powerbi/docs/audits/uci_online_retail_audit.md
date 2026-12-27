# Phase 1 Dataset Audit — UCI Online Retail

- **Source / URL:** https://archive.ics.uci.edu/dataset/352/online+retail
- **Local File:** `data/raw/Online Retail.xlsx` (23,715,344 bytes)
- **SHA-256:** `43465a06f2ccf7c8b5bd2892bc7defb52f97487934fe93b16ae4c3936424676d`
- **License / Usage Terms:** CC BY 4.0 (public academic/benchmark use)
- **Validation Track:** Public Benchmark
- **Intended Phases:** Phase 1 (Audit), Phase 2 (Schema Baseline), Phase 3 (Warehouse Ingestion & Reconciliation), Phase 4 (KPI Verification)

---

## 1. Structural Profile (Observed)

- **Total rows:** `541,909`
- **Total columns:** `8` (`InvoiceNo`, `StockCode`, `Description`, `Quantity`, `InvoiceDate`, `UnitPrice`, `CustomerID`, `Country`)
- **Actual grain:** Transaction line item (`fact_sales_txn`)
- **Candidate key check:**
  - Exact duplicate rows across all 8 columns: **`5,268`**
  - Duplicate `(InvoiceNo, StockCode)` pairs: **`10,684`** — proves `(InvoiceNo, StockCode)` is **not** unique; a synthetic `line_no` per invoice is required when loading `fact_sales_txn`.
- **Date range:** `2010-12-01 08:26:00` to `2011-12-09 12:50:00` (`23,260` distinct timestamps)

## 2. Data Quality & Business Meaning Risks (Observed)

| Column | Nulls | Key Anomaly / Risk |
| :--- | :---: | :--- |
| `InvoiceNo` | `0` | **`9,288` rows** start with `'C'` (cancellations/credit notes) |
| `StockCode` | `0` | `4,070` distinct codes, including non-merchandise service lines (`POST`: 1,256, `DOT`: 710, `M`: 571, `C2`: 144, `D`: 77, `S`: 63, `BANK CHARGES`: 37, `AMAZONFEE`: 34, `CRUK`: 16) |
| `Description` | `1,454` (0.27%) | Missing product descriptions |
| `Quantity` | `0` | **`10,624` negative rows** (min `-80,995`, max `80,995`); `1,336` negative rows lack a `'C'` invoice prefix (manual stock adjustments/write-offs) |
| `UnitPrice` | `0` | **`2,517` rows `<= 0`** (`2` negative adjustments down to `-11,062.06`, `2,515` zero-price rows) |
| `CustomerID` | `135,080` (24.93%) | Stored as float (`17850.0`); missing for ~25% of guest/non-registered orders |
| `Country` | `0` | `38` countries (`United Kingdom` dominant) |

- **Tax mode:** `unknown` in raw file (must be confirmed/explicitly parameterized per source policy; UK B2C/B2B mix is not flagged in columns).
- **Units of measure:** Not explicitly column-encoded (assumed `pcs` / unit per line unless mapped otherwise).

## 3. Leakage & Limitation Assessment

- **CAN prove:** Transaction-level ingestion, line-item deduplication, return/cancellation separation (`units_sold` vs `units_returned`), monetary reconciliation, ratio-of-sums ASP, and non-merchandise code quarantine.
- **CANNOT prove:** Inventory on hand, stockout rate, supplier lead times, replenishment order quantities, or modern grocery/multi-store POS schema drift.
- **Refusal guarantee:** Any inventory/stockout/reorder query backed only by UCI Online Retail **must return `N/A` / explicit refusal** (never `0%` stockout).
