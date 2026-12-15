"""Turkish + English text normalization and safe SQLite FTS5 query builder."""

from __future__ import annotations

import re

_TR_MAP = str.maketrans(
    {
        "İ": "i",
        "I": "i",
        "ı": "i",
        "Ğ": "g",
        "ğ": "g",
        "Ü": "u",
        "ü": "u",
        "Ş": "s",
        "ş": "s",
        "Ö": "o",
        "ö": "o",
        "Ç": "c",
        "ç": "c",
    }
)

_TOKEN_RE = re.compile(r"[a-z0-9_+#.-]+")

# Conservative Turkish nominal suffixes (longest first)
_TR_SUFFIXES = (
    "larindan",
    "lerinden",
    "larinda",
    "lerinde",
    "larimiz",
    "lerimiz",
    "lariniz",
    "leriniz",
    "larina",
    "lerine",
    "larini",
    "lerini",
    "lardan",
    "lerden",
    "larda",
    "lerde",
    "larin",
    "lerin",
    "lari",
    "leri",
    "lar",
    "ler",
    "ndan",
    "nden",
    "daki",
    "deki",
    "taki",
    "teki",
    "dan",
    "den",
    "tan",
    "ten",
    "nin",
    "nun",
    "yla",
    "yle",
    "imiz",
    "umuz",
    "iniz",
    "unuz",
    "lik",
    "luk",
    "ci",
    "cu",
    "da",
    "de",
    "ta",
    "te",
    "na",
    "ne",
    "ni",
    "nu",
    "ya",
    "ye",
    "yi",
    "yu",
    "in",
    "un",
    "im",
    "um",
    "si",
    "su",
)

_STOPWORDS = frozenset(
    {
        "ve",
        "veya",
        "ile",
        "icin",
        "gibi",
        "daha",
        "cok",
        "ama",
        "fakat",
        "bir",
        "bu",
        "su",
        "o",
        "ne",
        "nasil",
        "neden",
        "mi",
        "mu",
        "da",
        "de",
        "ben",
        "sen",
        "biz",
        "siz",
        "var",
        "yok",
        "olan",
        "olarak",
        "kadar",
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "are",
        "was",
        "were",
        "have",
        "has",
        "not",
        "but",
        "what",
        "how",
        "why",
        "can",
    }
)


def fold_tr(text: str) -> str:
    """Fold Turkish and ASCII characters into lowercase ASCII."""
    return text.translate(_TR_MAP).lower()


def stem_token(tok: str) -> str:
    """Conservatively strip common Turkish nominal suffixes for better recall."""
    if len(tok) < 5 or not tok.isalpha():
        return tok
    for suf in _TR_SUFFIXES:
        if tok.endswith(suf) and len(tok) - len(suf) >= 3:
            stem = tok[: -len(suf)]
            if stem.endswith("g") and len(stem) >= 4:
                return stem[:-1] + "k"
            return stem
    return tok


def normalize_for_index(text: str) -> str:
    """Produce searchable text combining folded originals and Turkish stems."""
    folded = fold_tr(text)
    tokens = _TOKEN_RE.findall(folded)
    extras: list[str] = []
    seen = set(tokens)
    for t in tokens:
        s = stem_token(t)
        if s != t and s not in seen:
            extras.append(s)
            seen.add(s)
    if extras:
        return folded + "\n" + " ".join(extras)
    return folded


def build_fts_query(query: str, operator: str = "OR") -> str:
    """Build a safe, injection-proof SQLite FTS5 MATCH expression."""
    folded = fold_tr(query)
    raw_tokens = _TOKEN_RE.findall(folded)
    terms: list[str] = []
    seen: set[str] = set()

    for tok in raw_tokens:
        clean = tok.strip(".-_+")
        if len(clean) < 2 or clean in _STOPWORDS:
            continue
        for candidate in (clean, stem_token(clean)):
            if len(candidate) >= 2 and candidate not in seen:
                seen.add(candidate)
                escaped = candidate.replace('"', "")
                if len(escaped) >= 4 and escaped.isalnum():
                    terms.append(f'"{escaped}"*')
                else:
                    terms.append(f'"{escaped}"')
        if len(terms) >= 12:
            break

    if not terms:
        fallback = re.sub(r"[^a-z0-9]+", " ", folded).strip()
        if not fallback:
            return ""
        return f'"{fallback}"'

    joiner = f" {operator} "
    return joiner.join(terms)
