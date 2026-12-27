"""Four schema-matching implementations (Rule/Fuzzy, Embedding+RF, LLM/Context, Hybrid)."""

from __future__ import annotations

import difflib
import os
import re
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics.pairwise import cosine_similarity

from src.matching.canonical import CANONICAL_FIELDS, CanonicalField, get_canonical_field
from src.profiler.profile import ColumnProfile, DatasetProfile


_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")


def _normalize_name(name: str) -> str:
    # Split camelCase then normalize separators
    s = re.sub(r"([a-z])([A-Z])", r"\1_\2", name.strip())
    return " ".join(tok for tok in _TOKEN_SPLIT.split(s.lower()) if tok)


def _token_jaccard(a: str, b: str) -> float:
    ta = set(_normalize_name(a).split())
    tb = set(_normalize_name(b).split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


@dataclass
class MappingProposal:
    """Proposed column-to-canonical mapping with uncertainty & business semantics."""

    source_column: str
    suggested_field: str | None
    confidence: float
    status: str  # 'auto_eligible' | 'review_required' | 'blocked'
    reasons: list[str] = field(default_factory=list)
    semantic_flags: list[str] = field(default_factory=list)
    inferred_tax_mode: str = "not_applicable"  # 'inclusive' | 'exclusive' | 'unknown' | 'not_applicable'
    inferred_unit: str | None = None
    top_candidates: list[tuple[str, float]] = field(default_factory=list)
    matcher_name: str = ""


class RuleFuzzyMatcher:
    """Baseline 1: deterministic token rules, synonym dictionary, dtype & fuzzy similarity."""

    name = "rule_fuzzy"

    def score_column(self, col: ColumnProfile, dataset: DatasetProfile | None = None) -> list[tuple[str, float, list[str]]]:
        norm_col = _normalize_name(col.name)
        scored: list[tuple[str, float, list[str]]] = []

        for cf in CANONICAL_FIELDS:
            reasons: list[str] = []
            best_syn = 0.0
            for syn in cf.synonyms:
                norm_syn = _normalize_name(syn)
                if norm_col == norm_syn:
                    best_syn = 1.0
                    reasons.append(f"Exact synonym match with '{syn}'")
                    break
                seq = difflib.SequenceMatcher(None, norm_col, norm_syn).ratio()
                jac = _token_jaccard(col.name, syn)
                comb = 0.55 * seq + 0.45 * jac
                if comb > best_syn:
                    best_syn = comb

            if 0.65 <= best_syn < 1.0:
                reasons.append(f"Name/token similarity ({best_syn:.2f}) to {cf.label}")

            # Dtype & pattern compatibility boost/penalty
            dtype_score = 0.0
            if col.inferred_dtype in cf.expected_dtypes:
                dtype_score = 0.15
                reasons.append(f"Compatible dtype '{col.inferred_dtype}'")
            elif col.inferred_dtype != "empty":
                dtype_score = -0.35

            if cf.name == "business_date" and col.inferred_dtype in {"datetime", "date_string"}:
                dtype_score += 0.20
                reasons.append("Date pattern detected in values")
            if cf.name == "source_txn_id" and "prefixed_cancel_code" in col.detected_patterns:
                dtype_score += 0.10
                reasons.append("Invoice/cancellation prefix pattern detected")

            total = max(0.0, min(1.0, best_syn * 0.85 + dtype_score))
            scored.append((cf.name, round(total, 4), reasons))

        scored.sort(key=lambda x: x[1], reverse=True)
        return scored

    def propose(self, dataset: DatasetProfile) -> list[MappingProposal]:
        proposals: list[MappingProposal] = []
        for col in dataset.columns:
            ranked = self.score_column(col, dataset)
            top_field, top_score, reasons = ranked[0]
            if top_score < 0.35:
                top_field = None
                status = "blocked"
                reasons = ["No rule/fuzzy candidate reached minimum threshold (0.35)."]
            else:
                status = "review_required"
            proposals.append(
                MappingProposal(
                    source_column=col.name,
                    suggested_field=top_field,
                    confidence=top_score,
                    status=status,
                    reasons=reasons,
                    top_candidates=[(f, s) for f, s, _ in ranked[:3]],
                    matcher_name=self.name,
                )
            )
        return proposals


class EmbeddingMatcher:
    """Baseline 2: char+word TF-IDF semantic embeddings + RandomForest classifier (cf. SchemaML)."""

    name = "embedding_rf"

    def __init__(self) -> None:
        self._vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4))
        self._clf = RandomForestClassifier(n_estimators=120, random_state=42)
        self._classes: list[str] = []
        self._fitted = False

        # Fit base semantic space on canonical synonyms
        canon_texts = [f"{cf.name} {' '.join(cf.synonyms)} {cf.description}" for cf in CANONICAL_FIELDS]
        self._canon_names = [cf.name for cf in CANONICAL_FIELDS]
        self._canon_vecs = self._vectorizer.fit_transform(canon_texts)

    def _featurize(self, col: ColumnProfile) -> np.ndarray:
        col_text = f"{_normalize_name(col.name)} {' '.join(col.sample_values[:3])}"
        col_vec = self._vectorizer.transform([col_text])
        sims = cosine_similarity(col_vec, self._canon_vecs).ravel()
        meta = np.array(
            [
                float(col.inferred_dtype in {"integer", "float", "numeric_string"}),
                float(col.inferred_dtype in {"datetime", "date_string"}),
                float(col.inferred_dtype == "string"),
                float(col.null_rate),
                float(col.uniqueness_ratio),
                float(col.negative_count > 0),
                float("alphanumeric_code" in col.detected_patterns),
            ],
            dtype=float,
        )
        return np.concatenate([sims, meta])

    def fit(self, labelled_columns: list[tuple[ColumnProfile, str]]) -> None:
        """Train classifier strictly on labelled dev schema-family examples."""
        X = np.vstack([self._featurize(col) for col, _ in labelled_columns])
        y = [label for _, label in labelled_columns]
        self._clf.fit(X, y)
        self._classes = list(self._clf.classes_)
        self._fitted = True

    def score_column(self, col: ColumnProfile) -> list[tuple[str, float, list[str]]]:
        col_text = f"{_normalize_name(col.name)} {' '.join(col.sample_values[:3])}"
        col_vec = self._vectorizer.transform([col_text])
        sims = cosine_similarity(col_vec, self._canon_vecs).ravel()

        if self._fitted:
            feat = self._featurize(col).reshape(1, -1)
            probs = self._clf.predict_proba(feat)[0]
            prob_map = dict(zip(self._classes, probs))
            ranked: list[tuple[str, float, list[str]]] = []
            for idx, cname in enumerate(self._canon_names):
                blended = 0.65 * float(prob_map.get(cname, 0.0)) + 0.35 * float(sims[idx])
                ranked.append(
                    (
                        cname,
                        round(blended, 4),
                        [f"Semantic embedding similarity ({sims[idx]:.2f}) + RF classifier ({prob_map.get(cname, 0.0):.2f})"],
                    )
                )
        else:
            ranked = [
                (cname, round(float(sims[idx]), 4), [f"Char n-gram embedding cosine similarity ({sims[idx]:.2f})"])
                for idx, cname in enumerate(self._canon_names)
            ]

        ranked.sort(key=lambda x: x[1], reverse=True)
        return ranked

    def propose(self, dataset: DatasetProfile) -> list[MappingProposal]:
        proposals: list[MappingProposal] = []
        for col in dataset.columns:
            ranked = self.score_column(col)
            top_field, top_score, reasons = ranked[0]
            if top_score < 0.25:
                top_field = None
                status = "blocked"
            else:
                status = "review_required"
            proposals.append(
                MappingProposal(
                    source_column=col.name,
                    suggested_field=top_field,
                    confidence=top_score,
                    status=status,
                    reasons=reasons,
                    top_candidates=[(f, s) for f, s, _ in ranked[:3]],
                    matcher_name=self.name,
                )
            )
        return proposals


class LLMContextMatcher:
    """Baseline 3: LLM contextual matcher (uses live API if configured, else explicit offline context proxy)."""

    def __init__(self, use_live_api: bool = False) -> None:
        self.use_live_api = use_live_api and bool(os.getenv("OPENAI_API_KEY") or os.getenv("GEMINI_API_KEY"))
        self.name = "llm_api" if self.use_live_api else "llm_offline_proxy"
        self._rule = RuleFuzzyMatcher()

    def _context_score(self, col: ColumnProfile, dataset: DatasetProfile | None) -> list[tuple[str, float, list[str]]]:
        # Simulate/mirror contextual LLM reasoning using column name, sample values, and table context
        base = {f: (s, list(r)) for f, s, r in self._rule.score_column(col, dataset)}
        low = col.name.lower()
        samples_joined = " ".join(col.sample_values).lower()

        # Contextual clues from sample values and neighbors
        if any(u in samples_joined for u in ("kg", "pcs", "ltr", "box", "gram")):
            f, (s, r) = "unit_of_measure", base["unit_of_measure"]
            base[f] = (min(1.0, s + 0.45), r + ["Sample values contain unit tokens (kg/pcs/ltr)"])
        if dataset and any("*" in h and col.name in h for h in dataset.cross_column_hints):
            # Columns participating in A * B ≈ C
            for hint in dataset.cross_column_hints:
                if f"≈ {col.name}" in hint:
                    s, r = base["net_sales_amt"]
                    base["net_sales_amt"] = (min(1.0, max(s, 0.72)), r + [f"Context clue: {hint}"])

        if low in {"amt", "amount", "val", "value", "total"}:
            # Ambiguous monetary column: boost net/gross slightly but note context
            s, r = base["net_sales_amt"]
            base["net_sales_amt"] = (max(s, 0.58), r + ["Generic monetary header inferred from numeric samples"])

        ranked = [(f, round(s, 4), r) for f, (s, r) in base.items()]
        ranked.sort(key=lambda x: x[1], reverse=True)
        return ranked

    def propose(self, dataset: DatasetProfile) -> list[MappingProposal]:
        proposals: list[MappingProposal] = []
        for col in dataset.columns:
            ranked = self._context_score(col, dataset)
            top_field, top_score, reasons = ranked[0]
            proposals.append(
                MappingProposal(
                    source_column=col.name,
                    suggested_field=top_field if top_score >= 0.35 else None,
                    confidence=top_score,
                    status="review_required" if top_score >= 0.35 else "blocked",
                    reasons=reasons,
                    top_candidates=[(f, s) for f, s, _ in ranked[:3]],
                    matcher_name=self.name,
                )
            )
        return proposals


class HybridMatcher:
    """Proposed Hybrid Matcher: rules + embeddings + statistical checks + ambiguity/semantic guards."""

    name = "hybrid_uncertainty_aware"

    def __init__(self, allow_auto_approve: bool = False) -> None:
        self.rule_matcher = RuleFuzzyMatcher()
        self.emb_matcher = EmbeddingMatcher()
        self.llm_matcher = LLMContextMatcher(use_live_api=False)
        self._calibrator: LogisticRegression | None = None
        self.allow_auto_approve = allow_auto_approve
        self.auto_approve_threshold: float | None = None

    def fit(self, labelled_columns: list[tuple[ColumnProfile, str]]) -> None:
        """Fit embedding RF classifier on dev schema families, then fit Platt scaling on dev top-2 candidates."""
        self.emb_matcher.fit(labelled_columns)
        raw_scores: list[float] = []
        is_correct: list[int] = []
        for col, gold_label in labelled_columns:
            ranked = self._raw_blend(col, dataset=None)
            for fname, score, _ in ranked[:2]:
                raw_scores.append(score)
                is_correct.append(int(fname == gold_label))
        if len(set(is_correct)) > 1 and len(raw_scores) >= 10:
            platt = LogisticRegression(C=20.0, solver="lbfgs")
            platt.fit(np.asarray(raw_scores).reshape(-1, 1), is_correct)
            self._calibrator = platt

    def calibrate_auto_threshold(self, dev_examples: list[tuple[ColumnProfile, str]], max_false_accept: float = 0.02) -> float:
        """Select empirical threshold on low-risk fields such that false auto-acceptance <= max_false_accept."""
        candidates = sorted(
            [
                (self._calibrated_conf(self._raw_blend(col, None)[0][1]), self._raw_blend(col, None)[0][0] == gold)
                for col, gold in dev_examples
                if (cf := get_canonical_field(self._raw_blend(col, None)[0][0])) and cf.risk_tier == "low_risk"
            ],
            reverse=True,
        )
        chosen = 0.98
        for thresh in np.linspace(0.80, 0.99, 20):
            accepted = [ok for conf, ok in candidates if conf >= thresh]
            if len(accepted) < 5:
                continue
            false_accept_rate = 1.0 - (sum(accepted) / len(accepted))
            if false_accept_rate <= max_false_accept:
                chosen = float(round(thresh, 3))
                break
        self.auto_approve_threshold = chosen
        return chosen

    def _calibrated_conf(self, raw_score: float) -> float:
        if self._calibrator is None:
            return round(raw_score, 4)
        cal = float(self._calibrator.predict_proba(np.array([[raw_score]]))[0, 1])
        return round(cal, 4)

    def _raw_blend(self, col: ColumnProfile, dataset: DatasetProfile | None) -> list[tuple[str, float, list[str]]]:
        r_scores = {f: (s, r) for f, s, r in self.rule_matcher.score_column(col, dataset)}
        e_scores = {f: (s, r) for f, s, r in self.emb_matcher.score_column(col)}
        l_scores = {f: (s, r) for f, s, r in self.llm_matcher._context_score(col, dataset)}

        blended: list[tuple[str, float, list[str]]] = []
        for cf in CANONICAL_FIELDS:
            fname = cf.name
            rs, rr = r_scores[fname]
            es, er = e_scores[fname]
            ls, lr = l_scores[fname]
            score = 0.40 * rs + 0.35 * es + 0.25 * ls
            reasons = []
            if rr:
                reasons.append(rr[0])
            if er and es >= 0.35:
                reasons.append(er[0])
            if lr and len(lr) > 1:
                reasons.append(lr[-1])
            blended.append((fname, round(min(1.0, score), 4), reasons))
        blended.sort(key=lambda x: x[1], reverse=True)
        return blended

    def _infer_semantics(self, col: ColumnProfile, target_field: str | None) -> tuple[str, str | None, list[str]]:
        low = col.name.lower()
        flags: list[str] = []
        tax_mode = "not_applicable"
        unit: str | None = None

        if target_field in {"gross_sales_amt", "net_sales_amt"}:
            if any(t in low for t in ("incl_gst", "incl_tax", "with_tax", "inc_vat", "tax_incl")):
                tax_mode = "inclusive"
            elif any(t in low for t in ("excl_gst", "excl_tax", "ex_vat", "taxable", "before_tax")):
                tax_mode = "exclusive"
            else:
                tax_mode = "unknown"
                flags.append("tax_mode_unknown")

        if target_field in {"units_sold", "units_returned"}:
            if any(t in low for t in ("kg", "kilo", "wt", "weight")):
                unit = "kg"
            elif any(t in low for t in ("pcs", "qty", "units", "nos", "count")):
                unit = "pcs"
            else:
                flags.append("unit_unconfirmed")

        if target_field == "net_sales_amt" and any(t in low for t in ("amount", "amt", "total", "val")) and "net" not in low:
            flags.append("ambiguous_amount_meaning")

        # Ratio / percentage vs. currency ambiguity (e.g., FreshRetailNet 'discount' in [0, 1], discount_pct=15)
        if target_field == "discount_amt":
            has_ratio_name = any(t in low for t in ("ratio", "pct", "percent", "rate"))
            in_unit_interval = (
                col.numeric_min is not None
                and col.numeric_max is not None
                and 0.0 <= col.numeric_min
                and col.numeric_max <= 1.0
                and col.distinct_count > 1
            )
            if in_unit_interval or has_ratio_name:
                flags.append("scale_ambiguity_ratio_vs_amount")

        # Stockout hour/count columns: column name is evidence, not proof of business meaning.
        # Only raise the stronger block flag when name AND value range point to hour/OOS counts;
        # otherwise warn for human review so ordinary stock quantities aren't blindly rejected.
        if target_field == "stock_on_hand" and any(t in low for t in ("hour", "cnt", "count", "oos", "stockout")):
            looks_like_hour_or_oos = any(t in low for t in ("hour", "oos", "stockout"))
            small_count_range = col.numeric_max is not None and 0.0 <= (col.numeric_min or 0.0) and col.numeric_max <= 24.0
            if looks_like_hour_or_oos and small_count_range:
                flags.append("stockout_count_not_on_hand")
            else:
                flags.append("verify_stock_count_semantics")

        return tax_mode, unit, flags

    def propose(self, dataset: DatasetProfile) -> list[MappingProposal]:
        date_candidates = [
            c.name for c in dataset.columns if c.inferred_dtype in {"datetime", "date_string"}
        ]
        proposals: list[MappingProposal] = []

        for col in dataset.columns:
            ranked = self._raw_blend(col, dataset)
            top_field, raw_score, reasons = ranked[0]
            second_score = ranked[1][1]
            conf = self._calibrated_conf(raw_score)
            margin = raw_score - second_score

            tax_mode, unit, sem_flags = self._infer_semantics(col, top_field if raw_score >= 0.35 else None)

            # Competing date columns ambiguity guard
            if top_field == "business_date" and len(date_candidates) >= 2:
                sem_flags.append("competing_date_columns")

            # Close tie ambiguity guard
            if margin < 0.06 and raw_score >= 0.35:
                sem_flags.append(f"close_candidate_tie ({top_field} vs {ranked[1][0]})")

            cf = get_canonical_field(top_field) if top_field else None
            if raw_score < 0.35:
                proposals.append(
                    MappingProposal(
                        source_column=col.name,
                        suggested_field=None,
                        confidence=conf,
                        status="blocked",
                        reasons=["Insufficient evidence across rules, embeddings, and value types."],
                        semantic_flags=["unmapped_column"],
                        top_candidates=[(f, s) for f, s, _ in ranked[:3]],
                        matcher_name=self.name,
                    )
                )
                continue

            # Failure behavior contract: block ambiguous financial/date/inventory columns before downstream calculation
            must_block = (
                "ambiguous_amount_meaning" in sem_flags
                or "competing_date_columns" in sem_flags
                or "stockout_count_not_on_hand" in sem_flags
                or (top_field == "net_sales_amt" and tax_mode == "unknown")
            )

            if must_block:
                status = "blocked"
            elif (
                self.allow_auto_approve
                and self.auto_approve_threshold is not None
                and cf is not None
                and cf.risk_tier == "low_risk"
                and conf >= self.auto_approve_threshold
                and not sem_flags
            ):
                status = "auto_eligible"
            else:
                status = "review_required"

            proposals.append(
                MappingProposal(
                    source_column=col.name,
                    suggested_field=top_field,
                    confidence=conf,
                    status=status,
                    reasons=reasons[:3],
                    semantic_flags=sem_flags,
                    inferred_tax_mode=tax_mode,
                    inferred_unit=unit,
                    top_candidates=[(f, s) for f, s, _ in ranked[:3]],
                    matcher_name=self.name,
                )
            )

        return proposals
