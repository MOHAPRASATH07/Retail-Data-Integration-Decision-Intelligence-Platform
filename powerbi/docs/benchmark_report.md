# Phase 2 Schema-Family Held-Out Benchmark Report

- **Split rule:** Strict schema-family split (8 dev families vs 8 unseen held-out test families; `62` evaluated test columns)
- **Calibrated auto-approve threshold (low-risk fields only):** `0.8`

> **Audit Qualifications:**
> - `llm_offline_proxy` is a deterministic offline contextual heuristic proxy — **not** a real LLM API evaluation.
> - Evaluated on 8 synthetic held-out schema families (62 columns). Auto-approval remains gated off unless `auto_accepted_count >= 15` and `false_auto_accept <= 2%`.

| Matcher | Top-1 Field Acc | ECE | Brier | Auto-Accepted | False Auto-Accept | Auto Policy | Business-Interpretation Safe Rate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `rule_fuzzy` | 98.4% | 0.0337 | 0.0236 | 0 | 0 | `insufficient_sample_keep_human_review` | 25.0% |
| `embedding_rf` | 71.0% | 0.3110 | 0.2148 | 0 | 0 | `insufficient_sample_keep_human_review` | 37.5% |
| `llm_offline_proxy` | 100.0% | 0.0467 | 0.0203 | 0 | 0 | `insufficient_sample_keep_human_review` | 12.5% |
| `hybrid_uncertainty_aware` | 100.0% | 0.1632 | 0.0835 | 28 | 0 | `calibrated_ready` | 100.0% |
