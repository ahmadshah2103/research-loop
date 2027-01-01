"""Keyword query helpers for grounded search."""

from __future__ import annotations

import re

_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]*")
_STOPWORDS = {
    "a",
    "an",
    "the",
    "and",
    "or",
    "but",
    "if",
    "then",
    "than",
    "that",
    "this",
    "these",
    "those",
    "to",
    "of",
    "in",
    "on",
    "for",
    "with",
    "from",
    "by",
    "as",
    "at",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "being",
    "it",
    "its",
    "when",
    "where",
    "which",
    "who",
    "whom",
    "what",
    "why",
    "how",
    "into",
    "over",
    "under",
    "after",
    "before",
    "about",
    "against",
    "between",
    "through",
    "during",
    "without",
    "within",
    "predicts",
    "predict",
    "prediction",
    "increases",
    "increase",
    "removed",
}


def extract_keyword_query(text: str, *, max_words: int = 8) -> str:
    tokens = [tok for tok in _TOKEN_RE.findall(text or "") if tok.lower() not in _STOPWORDS]
    if not tokens:
        tokens = _TOKEN_RE.findall(text or "")
    clipped = tokens[:max_words]
    return " ".join(clipped).strip()


def fallback_search_queries(statement: str, prediction: str) -> list[str]:
    queries: list[str] = []
    for source in (statement, prediction, f"{statement} {prediction}"):
        query = extract_keyword_query(source)
        if query and query not in queries:
            queries.append(query)
        if len(queries) >= 3:
            break
    return queries[:3]


def fallback_falsification_query(statement: str, prediction: str) -> str:
    base = extract_keyword_query(prediction or statement, max_words=6)
    if not base:
        base = extract_keyword_query(statement, max_words=6)
    extra = "counterexample replication failure"
    query = f"{base} {extra}".strip()
    words = query.split()
    return " ".join(words[:8])
