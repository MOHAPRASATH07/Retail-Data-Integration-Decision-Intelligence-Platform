# Local Retailer Data Anonymisation Checklist (Validation B)

Complete this checklist **before** copying any local retailer CSV/Excel export into `data/local_sample/` or running any profiling script.

> **Hard rules:**
> 1. Never commit raw or local retailer files to Git (enforced in `.gitignore`).
> 2. Never fabricate pilot results if permission or data access falls through.
> 3. If a field contains personal or commercially sensitive identifiers, remove or pseudonymise it **before** ingestion.

---

## 1. Permission & Scope
- [ ] Written/recorded permission obtained from the retailer/owner for educational & portfolio evaluation.
- [ ] Agreement confirmed on whether *anonymised screenshots or aggregate metrics only* may be shared publicly.
- [ ] Export date range and business context recorded (without naming the real store publicly unless explicitly allowed).

## 2. PII & Business-Identity Removal
- [ ] Remove or hash customer names, phone numbers, email addresses, street addresses, and GST/tax IDs.
- [ ] Replace real store names/addresses with synthetic codes (`STORE_01`, `STORE_02`).
- [ ] Replace real supplier names/contact details with synthetic codes (`SUP_01`, `SUP_02`).
- [ ] Replace invoice/bill numbers with deterministic salted hashes **only if** uniqueness must be preserved for record-level idempotency testing.
- [ ] Verify no embedded notes/comments column contains personal info or phone numbers.

## 3. Data Fidelity Preservation (Do Not Break Testing)
- [ ] Preserve original **column names** (messy naming is what we are testing).
- [ ] Preserve original **data types, date formats, nulls, typos, and duplicate rows** so the profiler and quarantine engine are tested honestly.
- [ ] Document known business meanings in a separate ground-truth note (not inside the CSV):
  - Does `sales` / `amount` include tax (`inclusive` / `exclusive` / `unknown`)?
  - Are returns represented as negative rows, a flag column, or a separate file?
  - What unit of measure is used for quantities (`pcs`, `kg`, `g`, `l`, mixed)?
  - Is the file **transaction-level** or **daily summary**?
  - If stock data exists: is it `opening`, `closing`, or `intraday`, and is it `store` or `warehouse` level?

## 4. Storage Verification
- [ ] File placed strictly under `data/local_sample/` (ignored by `.gitignore`).
- [ ] Confirmed via `git status` that zero local data files appear as untracked/staged.
