# Phase 1 Dataset Audit Template

Copy one section per dataset (`UCI Online Retail`, `Local Retailer Sample`, `M5 Walmart`, `FreshRetailNet-50K`, `MaDI-Bench`).

---

## Dataset: `<NAME>`

- **Source / URL:** 
- **License / Usage Terms:** 
- **Validation Track:** Public Benchmark / Conditional Local Pilot / Reference Benchmark
- **Audit Date:** 
- **Intended Project Phase(s):** 

### 1. Structural Profile
- **Files inspected:** 
- **Total rows / columns:** 
- **Actual grain:** Transaction line item / Daily store-SKU / Hourly store-SKU / Other
- **Primary / candidate business key:** 
- **Date range & timezone:** 
- **Duplicate rows detected:** 

### 2. Data Quality & Business Meaning Risks
- **Missing values (top columns):** 
- **Negative values / returns / cancellations:** 
- **Tax mode (`inclusive` / `exclusive` / `unknown`):** 
- **Units of measure:** 
- **Encoding / parsing quirks (dates, currencies, Excel formatting):** 

### 3. Leakage & Limitation Assessment
- **What this dataset CAN prove:** 
- **What this dataset CANNOT prove:** 
- **Schema-family / chronological split rule:** 
- **Future-data leakage risks to guard against:** 

### 4. Fit With Canonical Gold Model
- Maps to `fact_sales_txn`? Yes / No
- Maps to `fact_sales_daily`? Yes / No
- Maps to `fact_inventory_obs`? Yes / No (specify `snapshot_timing`, `location_level`, `time_granularity`)
- Missing fields requiring explicit refusal/N/A behaviour: 
