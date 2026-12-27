"""Phase 1 tests: file profiling, ambiguity warnings, and UCI Online Retail verification."""

from pathlib import Path

import pandas as pd

from src.profiler.profile import compute_sha256, profile_dataframe, profile_file


def test_profiler_detects_ambiguities_and_arithmetic(tmp_path: Path) -> None:
    df = pd.DataFrame(
        {
            "InvoiceNo": ["1001", "C1002", "1003"],
            "StockCode": ["SKU1", "SKU1", "SKU2"],
            "OrderDate": ["2026-01-01", "2026-01-02", "2026-01-03"],
            "ShipDate": ["2026-01-02", "2026-01-03", "2026-01-04"],
            "Quantity": [5, -1, 3],
            "UnitPrice": [10.0, 10.0, 20.0],
            "Amount": [50.0, -10.0, 60.0],
        }
    )
    csv_path = tmp_path / "sample.csv"
    df.to_csv(csv_path, index=False)

    prof = profile_file(csv_path)
    assert prof.row_count == 3
    assert prof.column_count == 7
    assert prof.grain_hint == "transaction_candidate"
    assert any("Multiple date-like columns" in w for w in prof.ambiguity_warnings)
    assert any("ambiguous tax/discount semantics" in w for w in prof.ambiguity_warnings)
    assert any("negative values" in w for w in prof.ambiguity_warnings)
    assert any("Quantity * UnitPrice ≈ Amount" in h for h in prof.cross_column_hints)


def test_uci_online_retail_file_present_and_auditable() -> None:
    uci_path = Path("data/raw/Online Retail.xlsx")
    if not uci_path.exists():
        return
    assert uci_path.stat().st_size == 23715344
    assert compute_sha256(uci_path) == "43465a06f2ccf7c8b5bd2892bc7defb52f97487934fe93b16ae4c3936424676d"
    df = pd.read_excel(uci_path, nrows=5000)
    assert len(df) == 5000
    prof = profile_dataframe(df, uci_path.name)
    assert prof.column_count == 8
    assert prof.grain_hint == "transaction_candidate"
