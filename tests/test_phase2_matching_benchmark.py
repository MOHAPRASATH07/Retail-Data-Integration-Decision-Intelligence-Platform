"""Phase 2 tests: 8v8 leakage-free schema-family benchmark, 4-way matchers & calibration."""

from benchmarks.schema_family_benchmark import run_benchmark


def test_schema_family_benchmark_no_leakage_and_two_level_eval() -> None:
    res = run_benchmark(save_outputs=True)
    dev_fams = set(res["protocol"]["dev_families"])
    test_fams = set(res["protocol"]["held_out_test_families"])
    assert len(dev_fams) == 8
    assert len(test_fams) == 8
    assert dev_fams.isdisjoint(test_fams), "Schema families must not overlap between dev and held-out test!"

    matchers = res["matchers"]
    assert set(matchers.keys()) == {"rule_fuzzy", "embedding_rf", "llm_offline_proxy", "hybrid_uncertainty_aware"}

    hybrid = matchers["hybrid_uncertainty_aware"]
    assert hybrid["total_evaluated_columns"] >= 60
    assert hybrid["top1_accuracy"] >= 0.80
    assert hybrid["false_auto_acceptance_rate"] <= 0.05
    assert hybrid["business_interpretation_pass_rate"] == 1.0
