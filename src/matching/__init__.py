"""Uncertainty-aware retail schema matching & canonical schema definitions."""

from src.matching.canonical import CANONICAL_FIELDS, CanonicalField, get_canonical_field
from src.matching.matchers import (
    EmbeddingMatcher,
    HybridMatcher,
    LLMContextMatcher,
    MappingProposal,
    RuleFuzzyMatcher,
)

__all__ = [
    "CANONICAL_FIELDS",
    "CanonicalField",
    "get_canonical_field",
    "MappingProposal",
    "RuleFuzzyMatcher",
    "EmbeddingMatcher",
    "LLMContextMatcher",
    "HybridMatcher",
]
