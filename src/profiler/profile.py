"""Phase 1 & Bronze-intake file profiler for unfamiliar retail CSV/Excel exports."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd


_DATE_PATTERNS = {
    "iso_date": re.compile(r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$"),
    "slash_dmy_or_mdy": re.compile(r"^\d{1,2}[/-]\d{1,2}[/-]\d{2,4}(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?$"),
}
_SKU_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,24}$")
_CANCEL_INV_PATTERN = re.compile(r"^[Cc]\d+")


@dataclass
class ColumnProfile:
    """Statistical and semantic profile for a single column."""

    name: str
    position: int
    inferred_dtype: str
    non_null_count: int
    null_count: int
    null_rate: float
    distinct_count: int
    uniqueness_ratio: float
    sample_values: list[str]
    detected_patterns: list[str] = field(default_factory=list)
    numeric_min: float | None = None
    numeric_max: float | None = None
    numeric_mean: float | None = None
    negative_count: int = 0
    zero_count: int = 0


@dataclass
class DatasetProfile:
    """Complete file-level and column-level profile for an uploaded dataset."""

    file_name: str
    file_path: str
    file_size_bytes: int
    sha256: str
    row_count: int
    column_count: int
    exact_duplicate_rows: int
    columns: list[ColumnProfile]
    candidate_keys: list[str]
    grain_hint: str
    ambiguity_warnings: list[str] = field(default_factory=list)
    cross_column_hints: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_sha256(path: Path) -> str:
    """Return hex SHA-256 hash of file contents."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_tabular_file(path: str | Path, sheet_name: str | int = 0) -> pd.DataFrame:
    """Load CSV or Excel file with defensive encoding handling."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"File not found: {p}")
    suffix = p.suffix.lower()
    if suffix == ".csv":
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                return pd.read_csv(p, encoding=enc)
            except UnicodeDecodeError:
                continue
        raise ValueError(f"Unable to decode CSV file with supported encodings: {p.name}")
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(p, sheet_name=sheet_name)
    if suffix == ".parquet":
        return pd.read_parquet(p)
    raise ValueError(f"Unsupported file format '{suffix}'. Expected CSV, Excel, or Parquet.")


def _infer_logical_dtype(series: pd.Series) -> tuple[str, list[str]]:
    """Infer logical retail dtype and matching regex patterns."""
    non_null = series.dropna()
    if non_null.empty:
        return "empty", []

    if pd.api.types.is_bool_dtype(non_null):
        return "boolean", []
    if pd.api.types.is_datetime64_any_dtype(non_null):
        return "datetime", ["native_datetime"]
    if pd.api.types.is_integer_dtype(non_null):
        return "integer", []
    if pd.api.types.is_float_dtype(non_null):
        return "float", []

    # String column: inspect sample values for numeric, datetime, or code patterns
    sample = non_null.astype(str).str.strip()
    if len(sample) > 2000:
        step = max(1, len(sample) // 2000)
        sample = sample.iloc[::step].head(2000)
    patterns: list[str] = []

    if (sample.str.match(_CANCEL_INV_PATTERN)).any():
        patterns.append("prefixed_cancel_code")

    for pat_name, pat in _DATE_PATTERNS.items():
        if (sample.str.match(pat)).mean() >= 0.7:
            patterns.append(pat_name)
    if any(k in patterns for k in _DATE_PATTERNS):
        return "date_string", patterns

    numeric_coerced = pd.to_numeric(sample.str.replace(",", "", regex=False), errors="coerce")
    if numeric_coerced.notna().mean() >= 0.98 and "prefixed_cancel_code" not in patterns:
        return "numeric_string", patterns + ["formatted_number"]

    if (sample.str.match(_SKU_PATTERN)).mean() >= 0.7:
        patterns.append("alphanumeric_code")

    return "string", patterns


def _profile_column(series: pd.Series, position: int) -> ColumnProfile:
    total = len(series)
    non_null = series.dropna()
    non_null_count = int(len(non_null))
    null_count = int(total - non_null_count)
    distinct_count = int(non_null.nunique(dropna=True))
    logical_dtype, patterns = _infer_logical_dtype(series)

    samples = [str(v) for v in non_null.drop_duplicates().head(5).tolist()]

    num_min = num_max = num_mean = None
    neg_count = zero_count = 0
    if logical_dtype in {"integer", "float", "numeric_string"}:
        if logical_dtype == "numeric_string":
            nums = pd.to_numeric(non_null.astype(str).str.replace(",", "", regex=False), errors="coerce").dropna()
        else:
            nums = pd.to_numeric(non_null, errors="coerce").dropna()
        if not nums.empty:
            num_min = float(nums.min())
            num_max = float(nums.max())
            num_mean = float(nums.mean())
            neg_count = int((nums < 0).sum())
            zero_count = int((nums == 0).sum())

    return ColumnProfile(
        name=str(series.name),
        position=position,
        inferred_dtype=logical_dtype,
        non_null_count=non_null_count,
        null_count=null_count,
        null_rate=round(null_count / total, 6) if total else 0.0,
        distinct_count=distinct_count,
        uniqueness_ratio=round(distinct_count / non_null_count, 6) if non_null_count else 0.0,
        sample_values=samples,
        detected_patterns=patterns,
        numeric_min=num_min,
        numeric_max=num_max,
        numeric_mean=round(num_mean, 4) if num_mean is not None else None,
        negative_count=neg_count,
        zero_count=zero_count,
    )


def _detect_ambiguities(df: pd.DataFrame, col_profiles: list[ColumnProfile]) -> tuple[list[str], list[str], str]:
    warnings: list[str] = []
    cross_hints: list[str] = []

    date_cols = [c.name for c in col_profiles if c.inferred_dtype in {"datetime", "date_string"}]
    if len(date_cols) >= 2:
        warnings.append(f"Multiple date-like columns detected ({', '.join(date_cols)}): user must choose business_date.")

    for c in col_profiles:
        low_name = c.name.lower()
        if c.negative_count > 0 and any(k in low_name for k in ("qty", "quantity", "units", "price", "amt", "amount", "sales")):
            warnings.append(
                f"Column '{c.name}' contains {c.negative_count} negative values (possible returns, cancellations, or adjustments)."
            )
        if any(tok in low_name for tok in ("amount", "amt", "sales", "total", "value")) and not any(
            tok in low_name for tok in ("tax", "gst", "vat", "net", "gross")
        ):
            warnings.append(
                f"Monetary column '{c.name}' has ambiguous tax/discount semantics (tax_mode unknown until confirmed)."
            )
        if "prefixed_cancel_code" in c.detected_patterns:
            warnings.append(f"Column '{c.name}' has 'C'-prefixed codes (likely cancellation/credit records).")

    # Cross-column arithmetic check (e.g., qty * unit_price == amount)
    num_cols = [c.name for c in col_profiles if c.inferred_dtype in {"integer", "float"}]
    if len(num_cols) >= 3:
        sample = df[num_cols].dropna().head(500)
        if len(sample) >= 3:
            for i in range(len(num_cols)):
                for j in range(i + 1, len(num_cols)):
                    prod = sample[num_cols[i]] * sample[num_cols[j]]
                    for k in range(len(num_cols)):
                        if k in (i, j):
                            continue
                        target = sample[num_cols[k]]
                        if (target.abs() > 0).sum() >= 3:
                            match_rate = ((prod - target).abs() <= 0.02).mean()
                            if match_rate >= 0.9:
                                cross_hints.append(
                                    f"Arithmetic relation: {num_cols[i]} * {num_cols[j]} ≈ {num_cols[k]} ({match_rate:.1%} match)"
                                )

    # Grain hint
    col_names_lower = " ".join(c.name.lower() for c in col_profiles)
    if any(k in col_names_lower for k in ("invoice", "bill", "txn", "receipt", "order")):
        grain_hint = "transaction_candidate"
    elif any(k in col_names_lower for k in ("stock", "inventory", "on_hand", "soh")):
        grain_hint = "inventory_candidate"
    elif date_cols:
        grain_hint = "daily_or_summary_candidate"
    else:
        grain_hint = "master_or_unknown"

    return warnings, cross_hints, grain_hint


def profile_dataframe(df: pd.DataFrame, file_name: str, file_path: str = "", file_size_bytes: int = 0, sha256: str = "") -> DatasetProfile:
    """Profile an already-loaded DataFrame."""
    col_profiles = [_profile_column(df[col], idx) for idx, col in enumerate(df.columns)]
    exact_dups = int(df.duplicated().sum())
    candidate_keys = [
        c.name for c in col_profiles if c.non_null_count == len(df) and c.uniqueness_ratio >= 0.99
    ]
    warnings, cross_hints, grain_hint = _detect_ambiguities(df, col_profiles)

    return DatasetProfile(
        file_name=file_name,
        file_path=file_path,
        file_size_bytes=file_size_bytes,
        sha256=sha256,
        row_count=int(len(df)),
        column_count=int(len(df.columns)),
        exact_duplicate_rows=exact_dups,
        columns=col_profiles,
        candidate_keys=candidate_keys,
        grain_hint=grain_hint,
        ambiguity_warnings=warnings,
        cross_column_hints=cross_hints,
    )


def profile_file(path: str | Path, sheet_name: str | int = 0) -> DatasetProfile:
    """Load and profile a CSV/Excel/Parquet file."""
    p = Path(path)
    df = load_tabular_file(p, sheet_name=sheet_name)
    return profile_dataframe(
        df=df,
        file_name=p.name,
        file_path=str(p),
        file_size_bytes=p.stat().st_size,
        sha256=compute_sha256(p),
    )
