"""Local NCO occupation matching.

Hybrid retrieval over the master rows in ``nco_2015_codes``. Exact title,
approved alias, fuzzy match, title unigram BM25, phrase BM25, and semantic
search each return their own candidates. Reciprocal rank fusion merges
those ranked lists. Phrase alignment is applied with the cross-encoder
when the shortlist is scored, not as a fusion multiplier. Hierarchy titles
are a separate index. Medium-confidence rows refresh hierarchy candidates
from parents of the top occupations plus embedding nearest neighbours,
then re-apply specificity rules. The chat model is not called here.

Does not write PDF grouping embeddings.
"""

from __future__ import annotations

import math
import os
import re
import time
from collections import Counter, defaultdict
from difflib import SequenceMatcher

# Conservative expansions only. Related jobs are not treated as synonyms.
_ABBREV = {
    "sr": "senior",
    "jr": "junior",
    "asst": "assistant",
    "engr": "engineer",
    "engg": "engineer",
    "mgr": "manager",
    "dev": "developer",
}
# Function words only. Residual markers (other, nec, support, worker, …)
# stay in occupation titles and in the value being classified.
_GENERIC_STOP = frozenset({
    "a", "an", "and", "the", "of", "or", "etc", "related",
})
# Dropped only from column names and table headings, not from official titles.
_NON_TITLE_STOP = frozenset({"worker", "workers"})
_PUNCT_RE = re.compile(r"[^a-z0-9\s]")
_NEC_PHRASE_RE = re.compile(r"\bnot elsewhere classified\b")
_NEC_INITIALS_RE = re.compile(r"\bn e c\b")

# Initial weights from the matching design. Renormalized over signals
# that are actually present so a missing table heading does not cap the score.
_WEIGHTS = {
    "semantic": 0.30,
    "rerank": 0.30,
    "lexical": 0.15,
    "alias": 0.10,
    "context": 0.10,
    "hierarchy": 0.05,
}
_AUTO_SCORE = 0.90
_REVIEW_SCORE = 0.75
_MARGIN = 0.05
_UNMATCHED_LEXICAL = 0.42
# Each method contributes its own top hits. The merged shortlist is capped
# after deduplication; these sizes are benchmarks, not a recall guarantee.
# Raised K / shortlist improve ranks 2–N recall (correct codes less often
# missed) without changing the weighted score formula used for the primary hit.
#
# NCO 2015 retrieve limits restored to the pre-2026-12-14 recipe.
_NCO_FUZZY_K = 10
_NCO_BM25_K = 10
_NCO_PHRASE_K = 10
_NCO_SEMANTIC_K = 10
_NCO_SHORTLIST = 25
# NIC recall trial limits. NIC stays on this recipe.
_FUZZY_K = 25
_BM25_K = 25
_PHRASE_K = 25
_SEMANTIC_K = 25
# Title-only documents are short, so the usual length penalty is unchanged.
# Hierarchy wording is not mixed into this index.
_TITLE_BM25_B = 0.75
_SHORTLIST = 50
# Standard reciprocal-rank smoothing. Ranks are 1-based.
_RRF_K = 60
# Deepest first. A broader level is used only when it has its own evidence.
_LEVELS = ("occupation", "family", "group", "subdivision", "division")
# Overlap on these words alone does not identify a classification node.
_GENERIC_EVIDENCE = frozenset({"worker", "other", "support"})
# A broader heading may contain the query plus one of these structural words.
# "other" is NOT structural — "Other X" is a residual bucket of X, not X itself.
# A content word such as "street" or "sale" is a different classification.
_STRUCTURAL_EXTRA = frozenset({"support"})
_SHALLOW_LEVELS = ("division", "subdivision", "group", "family", "occupation")
_RESIDUAL_TITLE_START = re.compile(r"^other\b", re.I)
_RESIDUAL_TITLE_TAIL = re.compile(r",\s*others?\b", re.I)
_RESIDUAL_INPUT_MARKERS = frozenset({
    "other", "others", "nec", "elsewhere",
})
_LEVEL_WEIGHTS = {
    "occupation": {
        "semantic": 0.30, "rerank": 0.30, "lexical": 0.15,
        "alias": 0.10, "context": 0.10, "hierarchy": 0.05,
    },
    # Broader titles are judged on their own wording, not on a short-title bonus.
    # NCO family/group restored to the pre-2026-12-14 recipe.
    "family": {
        "semantic": 0.15, "rerank": 0.35, "lexical": 0.35,
        "alias": 0.00, "context": 0.10, "hierarchy": 0.05,
    },
    "group": {
        "semantic": 0.15, "rerank": 0.35, "lexical": 0.35,
        "alias": 0.00, "context": 0.10, "hierarchy": 0.05,
    },
    "subdivision": {
        "semantic": 0.10, "rerank": 0.40, "lexical": 0.40,
        "alias": 0.00, "context": 0.05, "hierarchy": 0.05,
    },
    "division": {
        "semantic": 0.10, "rerank": 0.40, "lexical": 0.40,
        "alias": 0.00, "context": 0.05, "hierarchy": 0.05,
    },
}
# NIC storage-slot weights stay on the current NIC recipe.
# subclass→occupation, class→family, group→group, division→subdivision, section→division.
_NIC_SLOT_WEIGHTS = {
    "occupation": {
        "semantic": 0.30, "rerank": 0.30, "lexical": 0.15,
        "alias": 0.10, "context": 0.10, "hierarchy": 0.05,
    },
    "family": {
        "semantic": 0.08, "rerank": 0.35, "lexical": 0.42,
        "alias": 0.00, "context": 0.10, "hierarchy": 0.05,
    },
    "group": {
        "semantic": 0.08, "rerank": 0.35, "lexical": 0.42,
        "alias": 0.00, "context": 0.10, "hierarchy": 0.05,
    },
    "subdivision": {
        "semantic": 0.10, "rerank": 0.40, "lexical": 0.40,
        "alias": 0.00, "context": 0.05, "hierarchy": 0.05,
    },
    "division": {
        "semantic": 0.10, "rerank": 0.40, "lexical": 0.40,
        "alias": 0.00, "context": 0.05, "hierarchy": 0.05,
    },
}
_LEVEL_AUTO = {
    "occupation": 0.90,
    "family": 0.80,
    "group": 0.82,
    "subdivision": 0.84,
    "division": 0.86,
}
# Review pass: parents of the top occupations + hierarchy neighbours.
_REVIEW_OCC_PARENTS = 5
_REVIEW_HIERARCHY_K = 20
_REVIEW_EMBED_FLOOR = 0.62

# One paired leaf+hierarchy entry per standard_key. Capacity matches the three
# bundled catalogues; a fourth distinct standard_key evicts the LRU entry.
INDEX_CACHE_CAPACITY = 3
_INDEX_CACHE: dict = {}
_CROSS = None
_CROSS_TRIED = False


def clear_index_cache():
    """Drop every in-memory index entry. The embedding model stays loaded."""
    global _CROSS, _CROSS_TRIED
    from app.services.classification.nco_embedder import embedder_index_lock

    with embedder_index_lock():
        _INDEX_CACHE.clear()
        _CROSS = None
        _CROSS_TRIED = False


def cached_index_standard_keys() -> tuple[str, ...]:
    return tuple(_INDEX_CACHE.keys())


def _index_is_complete(index) -> bool:
    if not isinstance(index, dict):
        return False
    if not isinstance(index.get("docs"), list):
        return False
    hierarchy = index.get("hierarchy")
    return isinstance(hierarchy, dict) and isinstance(hierarchy.get("docs"), list)


def freeze_catalogue_embeddings(index) -> None:
    """Make catalogue vectors read-only. Query caches stay writable."""
    try:
        import numpy as np
    except Exception:
        return
    for part in (index, (index or {}).get("hierarchy") if isinstance(index, dict) else None):
        if not isinstance(part, dict):
            continue
        embeddings = part.get("embeddings")
        if embeddings is None:
            continue
        arr = np.array(embeddings, dtype=np.float32, copy=True)
        arr.flags.writeable = False
        part["embeddings"] = arr


def _cache_standard_key() -> str:
    return (_request_standard_key() or "unknown").strip().lower() or "unknown"


def _cache_lookup(standard_key: str, fingerprint: str):
    entry = _INDEX_CACHE.get(standard_key)
    if not entry:
        return None
    if entry.get("fingerprint") != fingerprint:
        return None
    if entry.get("standard_key") != standard_key:
        return None
    index = entry.get("index")
    if not _index_is_complete(index):
        return None
    entry["last_used"] = time.monotonic()
    return index


def _cache_insert(standard_key: str, fingerprint: str, index) -> None:
    if not _index_is_complete(index):
        return
    _INDEX_CACHE.pop(standard_key, None)
    while len(_INDEX_CACHE) >= INDEX_CACHE_CAPACITY:
        oldest_key = min(
            _INDEX_CACHE,
            key=lambda key: float(_INDEX_CACHE[key].get("last_used") or 0.0),
        )
        _INDEX_CACHE.pop(oldest_key, None)
    _INDEX_CACHE[standard_key] = {
        "fingerprint": fingerprint,
        "standard_key": standard_key,
        "index": index,
        "leaf_docs": index.get("docs"),
        "leaf_codes": [str(doc.get("nco_code") or "") for doc in index.get("docs") or []],
        "hierarchy": index.get("hierarchy"),
        "hierarchy_docs": (index.get("hierarchy") or {}).get("docs"),
        "hierarchy_keys": [
            f"{doc.get('level')}:{doc.get('code')}"
            for doc in ((index.get("hierarchy") or {}).get("docs") or [])
        ],
        "last_used": time.monotonic(),
    }


def unload_matching_runtime(*, unload_model: bool = True) -> None:
    """Explicit unload for tests and process shutdown."""
    clear_index_cache()
    if unload_model:
        from app.services.classification.nco_embedder import clear_embedder

        clear_embedder()


def normalize_text(text) -> str:
    """Lowercase, strip punctuation, and collapse NEC forms to one marker."""
    s = _PUNCT_RE.sub(" ", (text or "").lower())
    s = re.sub(r"\s+", " ", s).strip()
    s = _NEC_PHRASE_RE.sub("nec", s)
    s = _NEC_INITIALS_RE.sub("nec", s)
    return s


def expand_abbreviations(normalized: str) -> str:
    """Expand a short abbreviation list. Leaves the source cell untouched."""
    if not normalized:
        return ""
    return " ".join(_ABBREV.get(tok, tok) for tok in normalized.split())


def _stem(token: str) -> str:
    if len(token) > 4 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _tokens(text: str, *, classification_sensitive: bool = True) -> list[str]:
    """Tokenize a field.

    Official titles and the value being classified keep worker/workers.
    Column names and table headings do not.
    """
    out = []
    for raw in (text or "").split():
        if not raw or raw in _GENERIC_STOP:
            continue
        if not classification_sensitive and raw in _NON_TITLE_STOP:
            continue
        stemmed = _stem(raw)
        if not stemmed or stemmed in _GENERIC_STOP:
            continue
        if not classification_sensitive and stemmed in _NON_TITLE_STOP:
            continue
        out.append(stemmed)
    return out


def _word_ngrams(tokens: list[str], max_n: int = 3) -> list[str]:
    """Unigrams plus ordered word sequences, joined so a phrase is one feature."""
    features = list(tokens)
    for n in range(2, max_n + 1):
        features.extend(
            "_".join(tokens[i:i + n])
            for i in range(len(tokens) - n + 1)
        )
    return features


def _phrase_features(tokens: list[str], max_n: int = 3) -> list[str]:
    """Bigrams and trigrams only. Unigrams stay in the title BM25 index."""
    return [feat for feat in _word_ngrams(tokens, max_n) if "_" in feat]


def _phrase_alignment_score(query: str, title: str) -> float:
    """How much of the query survives as an ordered token span in the title.

    A full title match is stronger than a multi-word phrase inside a longer
    title. A single shared word inside a longer title is weak evidence.
    """
    q = _tokens(expand_abbreviations(normalize_text(query)))
    d = _tokens(expand_abbreviations(normalize_text(title)))
    if not q or not d:
        return 0.0
    if q == d:
        return 1.0
    if len(q) > len(d):
        return 0.0
    span = len(q)
    for i in range(len(d) - span + 1):
        if d[i:i + span] == q:
            return 0.85 if span >= 2 else 0.45
    return 0.0


def _char_ngrams(text: str, n: int = 3) -> set[str]:
    compact = (text or "").replace(" ", "")
    if len(compact) < n:
        return {compact} if compact else set()
    return {compact[i:i + n] for i in range(len(compact) - n + 1)}


def _fuzzy(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    try:
        from rapidfuzz import fuzz
        return float(fuzz.WRatio(a, b)) / 100.0
    except Exception:
        seq = SequenceMatcher(None, a, b).ratio()
        sort_a = " ".join(sorted(a.split()))
        sort_b = " ".join(sorted(b.split()))
        return max(seq, SequenceMatcher(None, sort_a, sort_b).ratio())


def _f1(query_tokens: set, doc_tokens: set) -> float:
    if not query_tokens or not doc_tokens:
        return 0.0
    inter = len(query_tokens & doc_tokens)
    if not inter:
        return 0.0
    precision = inter / len(doc_tokens)
    recall = inter / len(query_tokens)
    return 2 * precision * recall / (precision + recall)


class _BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = _TITLE_BM25_B):
        self.k1 = k1
        self.b = b
        self.N = len(docs)
        self.tf = []
        self.dl = []
        df = Counter()
        total = 0
        for doc in docs:
            counts = Counter(doc)
            self.tf.append(counts)
            self.dl.append(len(doc))
            total += len(doc)
            df.update(counts.keys())
        self.avgdl = (total / self.N) if self.N else 0.0
        self.idf = {
            term: math.log(1.0 + (self.N - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def scores(self, query: list[str]) -> dict[int, float]:
        out = {}
        if not self.N or not self.avgdl:
            return out
        seen = set()
        for term in query:
            if term in seen:
                continue
            seen.add(term)
            idf = self.idf.get(term)
            if not idf:
                continue
            for idx, counts in enumerate(self.tf):
                freq = counts.get(term)
                if not freq:
                    continue
                denom = freq + self.k1 * (1 - self.b + self.b * self.dl[idx] / self.avgdl)
                out[idx] = out.get(idx, 0.0) + idf * (freq * (self.k1 + 1) / denom)
        return out


def _unit(vec: dict[str, float]) -> tuple[dict[str, float], float]:
    norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
    return {k: v / norm for k, v in vec.items()}, norm


def _cosine_sparse(query: dict[str, float], doc: dict[str, float]) -> float:
    if not query or not doc:
        return 0.0
    return sum(query[k] * doc.get(k, 0.0) for k in query)


def _load_embedder():
    """Optional local model. Unset NCO_EMBEDDING_MODEL keeps matching TF-IDF-only.

    Desktop: absolute folder to bundled BGE (offline). Docker: Hub id such as
    ``google/embeddinggemma-300m``.
    """
    from app.services.classification.nco_embedder import load_embedder

    return load_embedder()


def _load_cross_encoder():
    global _CROSS, _CROSS_TRIED
    if _CROSS_TRIED:
        return _CROSS
    _CROSS_TRIED = True
    name = os.environ.get("NCO_CROSS_ENCODER_MODEL", "").strip()
    if not name:
        _CROSS = None
        return None
    try:
        from sentence_transformers import CrossEncoder
        _CROSS = CrossEncoder(name)
    except Exception:
        _CROSS = None
    return _CROSS


def _leaf_search_text(row) -> str:
    title = str((row or {}).get("occupation_title") or "").strip()
    return " | ".join(filter(None, [
        title,
        str((row or {}).get("family_title") or ""),
        str((row or {}).get("group_title") or ""),
        str((row or {}).get("subdivision_title") or ""),
        str((row or {}).get("division_title") or ""),
    ]))


def _prebuilt_vector_fingerprint(rows, cache_fingerprint: str, standard_key: str) -> str:
    """NIC prebuilt acceptance uses catalogue vectors only. NCO keeps the cache stamp."""
    from app.services.classification.nco_embedder import nic_standard_key

    if nic_standard_key(standard_key):
        return _nic_vector_fingerprint(rows)
    return cache_fingerprint


def build_index(rows, extra_aliases=None):
    """One search record per occupation, hierarchy attached to the record."""
    fingerprint = _index_content_hash(rows, extra_aliases)
    standard_key = _cache_standard_key()
    vector_fingerprint = _prebuilt_vector_fingerprint(rows, fingerprint, standard_key)
    docs = []
    by_title = defaultdict(list)
    postings = defaultdict(list)
    char_postings = defaultdict(list)
    token_docs = []
    title_token_docs = []
    phrase_docs = []
    for row in rows or []:
        title = str(row.get("occupation_title") or "").strip()
        code = str(row.get("nco_code") or "").strip()
        if not title or not code:
            continue
        norm = normalize_text(title)
        expanded = expand_abbreviations(norm)
        title_tokens = _tokens(expanded)
        family_tokens = set(_tokens(normalize_text(row.get("family_title"))))
        group_tokens = set(_tokens(normalize_text(row.get("group_title"))))
        subdivision_tokens = set(_tokens(normalize_text(row.get("subdivision_title"))))
        division_tokens = set(_tokens(normalize_text(row.get("division_title"))))
        search_tokens = list(dict.fromkeys(
            title_tokens
            + list(family_tokens)
            + list(group_tokens)
            + list(subdivision_tokens)
            + list(division_tokens)
        ))
        search_text = _leaf_search_text(row)
        idx = len(docs)
        docs.append({
            "level": "occupation",
            "code": code,
            "row": row,
            "nco_code": code,
            "title": title,
            "norm_title": expanded,
            "search_text": search_text,
            "title_tokens": set(title_tokens),
            "family_tokens": family_tokens,
            "group_tokens": group_tokens,
            "subdivision_tokens": subdivision_tokens,
            "division_tokens": division_tokens,
        })
        token_docs.append(search_tokens)
        title_token_docs.append(list(title_tokens))
        phrase_docs.append(_phrase_features(title_tokens))
        by_title[expanded].append(idx)
        if norm != expanded:
            by_title[norm].append(idx)
        for tok in set(search_tokens):
            postings[tok].append(idx)
        for gram in _char_ngrams(expanded):
            char_postings[gram].append(idx)

    alias_to_idx = defaultdict(list)
    for alias in extra_aliases or []:
        norm_alias = expand_abbreviations(normalize_text(alias.get("normalized_alias") or alias.get("alias_text")))
        code = str(alias.get("nco_code") or "").strip()
        if not norm_alias or not code:
            continue
        for idx, doc in enumerate(docs):
            if doc["nco_code"] == code:
                alias_to_idx[norm_alias].append(idx)
                break

    bm25 = _BM25(title_token_docs)
    phrase_bm25 = _BM25(phrase_docs)
    df = Counter()
    for doc in token_docs:
        df.update(set(doc))
    n = len(token_docs) or 1
    idf = {term: math.log((n + 1) / (freq + 0.5)) + 1.0 for term, freq in df.items()}
    tfidf = []
    for doc in token_docs:
        counts = Counter(doc)
        raw = {}
        for term, freq in counts.items():
            weight = idf.get(term)
            if weight:
                raw[term] = (1.0 + math.log(freq)) * weight
        vec, _ = _unit(raw)
        tfidf.append(vec)

    embeddings = None
    doc_codes = [str(d.get("nco_code") or "") for d in docs]
    if docs:
        try:
            from app.services.classification.nco_embedder import (
                load_prebuilt_occupation_embeddings,
                set_retrieval_status,
            )

            prebuilt = load_prebuilt_occupation_embeddings(
                doc_codes,
                fingerprint=vector_fingerprint,
                standard_key=standard_key,
            )
            if prebuilt is not None:
                embeddings = prebuilt
                set_retrieval_status("semantic", "prebuilt occupation index")
        except Exception:
            embeddings = None
    if embeddings is None:
        embedder = _load_embedder()
        if embedder is not None and docs:
            try:
                from app.services.classification.nco_embedder import (
                    persist_prebuilt_occupation_embeddings,
                    set_retrieval_status,
                    touch_embedder_used,
                )

                texts = [d["search_text"] for d in docs]
                embeddings = embedder.encode(
                    texts, normalize_embeddings=True, show_progress_bar=False,
                )
                touch_embedder_used()
                set_retrieval_status("semantic", "")
                # Cache identical vectors for the next cold start (opt-in via env).
                persist_prebuilt_occupation_embeddings(
                    doc_codes,
                    embeddings,
                    titles=[str(d.get("title") or "") for d in docs],
                    standard_key=standard_key,
                    fingerprint=vector_fingerprint,
                )
            except Exception:
                embeddings = None

    return {
        "docs": docs,
        "by_title": by_title,
        "postings": postings,
        "alias_to_idx": alias_to_idx,
        "bm25": bm25,
        "phrase_bm25": phrase_bm25,
        "idf": idf,
        "tfidf": tfidf,
        "embeddings": embeddings,
        "norm_titles": [d["norm_title"] for d in docs],
        "char_postings": char_postings,
        "query_embeddings": {},
        "query_tfidf": {},
        "fingerprint": fingerprint,
        "standard_key": standard_key,
        "hierarchy": _pack_level_index(
            _hierarchy_docs(rows),
            fingerprint=vector_fingerprint,
            standard_key=standard_key,
        ),
    }


def _hierarchy_docs(rows):
    """One node per division, subdivision, group, and family code."""
    specs = (
        ("division", ("division",)),
        ("subdivision", ("division", "subdivision")),
        ("group", ("division", "subdivision", "group")),
        ("family", ("division", "subdivision", "group", "family")),
    )
    seen = set()
    docs = []
    for row in rows or []:
        for level, parts in specs:
            code = str(row.get(f"{level}_code") or "").strip()
            title = str(row.get(f"{level}_title") or "").strip()
            if not code or not title or (level, code) in seen:
                continue
            seen.add((level, code))
            docs.append(_hierarchy_doc(row, level, code, title, parts))
    return docs


def _hierarchy_doc(row, level, code, title, parts):
    expanded = expand_abbreviations(normalize_text(title))
    ordered_title = _tokens(expanded)
    title_tokens = set(ordered_title)
    token_sets = {part: set() for part in ("division", "subdivision", "group", "family")}
    titles = []
    stored = {}
    for part in ("division", "subdivision", "group", "family"):
        part_code = str(row.get(f"{part}_code") or "").strip()
        part_title = str(row.get(f"{part}_title") or "").strip()
        if part not in parts:
            stored[f"{part}_code"] = None
            stored[f"{part}_title"] = None
            continue
        stored[f"{part}_code"] = part_code or None
        stored[f"{part}_title"] = part_title or None
        token_sets[part] = set(_tokens(normalize_text(part_title)))
        if part_title:
            titles.append(part_title)
    if level == "family":
        token_sets["family"] = set(title_tokens)
        stored["family_code"] = code
        stored["family_title"] = title
    stored["nco_code"] = None
    stored["occupation_title"] = None
    return {
        "level": level,
        "code": code,
        "row": stored,
        "nco_code": f"{level}:{code}",
        "title": title,
        "norm_title": expanded,
        "search_text": " | ".join(dict.fromkeys(titles)),
        "title_token_seq": ordered_title,
        "title_tokens": title_tokens,
        "family_tokens": token_sets["family"],
        "group_tokens": token_sets["group"],
        "subdivision_tokens": token_sets["subdivision"],
        "division_tokens": token_sets["division"],
    }


def _pack_level_index(docs, fingerprint=None, standard_key=None):
    """Search structures for one hierarchy layer. Separate from occupation retrieval."""
    by_title = defaultdict(list)
    char_postings = defaultdict(list)
    token_docs = []
    phrase_docs = []
    for idx, doc in enumerate(docs):
        ordered = list(doc.get("title_token_seq") or doc["title_tokens"])
        token_docs.append(ordered)
        phrase_docs.append(_phrase_features(ordered))
        by_title[doc["norm_title"]].append(idx)
        for gram in _char_ngrams(doc["norm_title"]):
            char_postings[gram].append(idx)
    bm25 = _BM25(token_docs)
    phrase_bm25 = _BM25(phrase_docs)
    df = Counter()
    for doc in token_docs:
        df.update(set(doc))
    n = len(token_docs) or 1
    idf = {term: math.log((n + 1) / (freq + 0.5)) + 1.0 for term, freq in df.items()}
    tfidf = []
    for doc in token_docs:
        counts = Counter(doc)
        raw = {}
        for term, freq in counts.items():
            weight = idf.get(term)
            if weight:
                raw[term] = (1.0 + math.log(freq)) * weight
        vec, _norm = _unit(raw)
        tfidf.append(vec)
    by_level_code = {
        (doc["level"], doc["code"]): idx for idx, doc in enumerate(docs)
    }
    embeddings = None
    keys = [f"{d.get('level')}:{d.get('code')}" for d in docs]
    if docs:
        try:
            from app.services.classification.nco_embedder import (
                load_prebuilt_hierarchy_embeddings,
            )

            embeddings = load_prebuilt_hierarchy_embeddings(
                keys,
                fingerprint=fingerprint,
                standard_key=standard_key,
            )
        except Exception:
            embeddings = None
    if embeddings is None:
        embedder = _load_embedder()
        if embedder is not None and docs:
            try:
                from app.services.classification.nco_embedder import (
                    persist_prebuilt_hierarchy_embeddings,
                    touch_embedder_used,
                )

                texts = [d["search_text"] or d["title"] for d in docs]
                embeddings = embedder.encode(
                    texts, normalize_embeddings=True, show_progress_bar=False,
                )
                touch_embedder_used()
                persist_prebuilt_hierarchy_embeddings(
                    keys,
                    embeddings,
                    standard_key=standard_key or _request_standard_key(),
                    fingerprint=fingerprint,
                )
            except Exception:
                embeddings = None
    return {
        "docs": docs,
        "by_title": by_title,
        "postings": defaultdict(list),
        "alias_to_idx": defaultdict(list),
        "bm25": bm25,
        "phrase_bm25": phrase_bm25,
        "idf": idf,
        "tfidf": tfidf,
        "embeddings": embeddings,
        "norm_titles": [d["norm_title"] for d in docs],
        "char_postings": char_postings,
        "by_level_code": by_level_code,
        "query_embeddings": {},
        "query_tfidf": {},
        "fingerprint": fingerprint,
        "standard_key": standard_key,
    }


def _fingerprint_text(value) -> str:
    """Treat missing and blank catalogue fields as the same empty value."""
    if value is None:
        return ""
    return str(value).strip()


def _nic_vector_fingerprint(rows) -> str:
    """Canonical NIC stamp for saved leaf and hierarchy vectors.

    Aliases and database row order are excluded. Both can change without
    changing the encoded documents. The hash is computed from the rows
    passed in, not copied from the installer file.
    """
    import hashlib
    import json

    from app.services.classification.nco_embedder import embedding_config_fingerprint

    leaf_records = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        code = _fingerprint_text(row.get("nco_code"))
        title = _fingerprint_text(row.get("occupation_title"))
        if not code or not title:
            continue
        leaf_records.append(
            {
                "code": code,
                "title": title,
                "division_code": _fingerprint_text(row.get("division_code")),
                "division_title": _fingerprint_text(row.get("division_title")),
                "subdivision_code": _fingerprint_text(row.get("subdivision_code")),
                "subdivision_title": _fingerprint_text(row.get("subdivision_title")),
                "group_code": _fingerprint_text(row.get("group_code")),
                "group_title": _fingerprint_text(row.get("group_title")),
                "family_code": _fingerprint_text(row.get("family_code")),
                "family_title": _fingerprint_text(row.get("family_title")),
                "search_text": _leaf_search_text(row),
            }
        )
    leaf_records.sort(key=lambda item: (item["code"], item["title"], item["search_text"]))

    hierarchy_records = []
    for doc in _hierarchy_docs(rows):
        stored = doc.get("row") or {}
        hierarchy_records.append(
            {
                "key": f"{doc.get('level')}:{doc.get('code')}",
                "level": _fingerprint_text(doc.get("level")),
                "code": _fingerprint_text(doc.get("code")),
                "search_text": _fingerprint_text(doc.get("search_text")),
                "division_code": _fingerprint_text(stored.get("division_code")),
                "division_title": _fingerprint_text(stored.get("division_title")),
                "subdivision_code": _fingerprint_text(stored.get("subdivision_code")),
                "subdivision_title": _fingerprint_text(stored.get("subdivision_title")),
                "group_code": _fingerprint_text(stored.get("group_code")),
                "group_title": _fingerprint_text(stored.get("group_title")),
                "family_code": _fingerprint_text(stored.get("family_code")),
                "family_title": _fingerprint_text(stored.get("family_title")),
            }
        )
    hierarchy_records.sort(key=lambda item: item["key"])

    payload = json.dumps(
        {
            "standard_key": _cache_standard_key(),
            "embedding": embedding_config_fingerprint(),
            "leaves": leaf_records,
            "hierarchy": hierarchy_records,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _index_content_hash(rows, extra_aliases=None) -> str:
    """Fingerprint of every input that changes build_index output."""
    import hashlib
    import json

    from app.services.classification.nco_embedder import embedding_config_fingerprint

    row_bits = []
    leaf_docs = []
    leaf_codes = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        row_bits.append(
            {
                "nco_code": r.get("nco_code"),
                "occupation_title": r.get("occupation_title"),
                "division_code": r.get("division_code"),
                "division_title": r.get("division_title"),
                "subdivision_code": r.get("subdivision_code"),
                "subdivision_title": r.get("subdivision_title"),
                "group_code": r.get("group_code"),
                "group_title": r.get("group_title"),
                "family_code": r.get("family_code"),
                "family_title": r.get("family_title"),
            }
        )
        title = str(r.get("occupation_title") or "").strip()
        code = str(r.get("nco_code") or "").strip()
        if not title or not code:
            continue
        leaf_codes.append(code)
        leaf_docs.append({"code": code, "search_text": _leaf_search_text(r)})
    hierarchy_docs = []
    hierarchy_keys = []
    for doc in _hierarchy_docs(rows):
        stored = doc.get("row") or {}
        key = f"{doc.get('level')}:{doc.get('code')}"
        hierarchy_keys.append(key)
        hierarchy_docs.append(
            {
                "level": doc.get("level"),
                "code": doc.get("code"),
                "search_text": doc.get("search_text"),
                "division_code": stored.get("division_code"),
                "division_title": stored.get("division_title"),
                "subdivision_code": stored.get("subdivision_code"),
                "subdivision_title": stored.get("subdivision_title"),
                "group_code": stored.get("group_code"),
                "group_title": stored.get("group_title"),
                "family_code": stored.get("family_code"),
                "family_title": stored.get("family_title"),
            }
        )
    alias_bits = []
    for a in extra_aliases or []:
        if isinstance(a, dict):
            alias_bits.append(
                {
                    "normalized_value": a.get("normalized_value") or a.get("alias") or a.get("value") or a.get("normalized_alias"),
                    "code": a.get("code") or a.get("nco_code"),
                    "level": a.get("level"),
                    "title": a.get("title") or a.get("alias_text"),
                    "normalized_alias": a.get("normalized_alias"),
                    "alias_text": a.get("alias_text"),
                    "kind": a.get("kind"),
                    "source": a.get("source"),
                }
            )
        else:
            alias_bits.append(str(a))
    payload = json.dumps(
        {
            "standard_key": _cache_standard_key(),
            "embedding": embedding_config_fingerprint(),
            "rows": row_bits,
            "leaf_docs": leaf_docs,
            "leaf_codes": leaf_codes,
            "hierarchy_docs": hierarchy_docs,
            "hierarchy_keys": hierarchy_keys,
            "aliases": alias_bits,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _request_standard_key():
    """Standard key captured for this Suggest after the working set was loaded."""
    try:
        from app.services.classification.nco_matching import get_active_config

        raw = str(getattr(get_active_config(), "id", "") or "").strip()
    except Exception:
        raw = ""
    return raw or None


def get_index(rows, extra_aliases=None):
    from app.services.classification.nco_embedder import embedder_index_lock

    standard_key = _cache_standard_key()
    fingerprint = _index_content_hash(rows, extra_aliases)
    with embedder_index_lock():
        hit = _cache_lookup(standard_key, fingerprint)
        if hit is not None:
            return hit
        index = build_index(rows, extra_aliases=extra_aliases)
        if _index_is_complete(index):
            freeze_catalogue_embeddings(index)
            _cache_insert(standard_key, fingerprint, index)
        return index


def _query_vector(index, tokens: list[str]) -> dict[str, float]:
    counts = Counter(tokens)
    raw = {}
    for term, freq in counts.items():
        weight = index["idf"].get(term)
        if weight:
            raw[term] = (1.0 + math.log(freq)) * weight
    vec, _ = _unit(raw)
    return vec


def _cached_query_embedding(index, embedder, query_text):
    """Encode the query once per distinct text and reuse it for every candidate."""
    from app.services.classification.nco_embedder import query_text_for_encode, touch_embedder_used

    cache = index.setdefault("query_embeddings", {})
    cached = cache.get(query_text)
    if cached is not None:
        return cached
    encoded = query_text_for_encode(query_text)
    vector = embedder.encode(
        [encoded],
        normalize_embeddings=True,
        show_progress_bar=False,
    )[0]
    touch_embedder_used()
    cache[query_text] = vector
    return vector


def _cached_query_tfidf(index, query_tokens, query_text):
    cache = index.setdefault("query_tfidf", {})
    cached = cache.get(query_text)
    if cached is not None:
        return cached
    vector = _query_vector(index, query_tokens)
    cache[query_text] = vector
    return vector


def _top_dense(query, matrix, k):
    """Cosine-style dot product of one query against every occupation vector."""
    try:
        import numpy as np
        scores = np.asarray(matrix, dtype=float) @ np.asarray(query, dtype=float)
        count = int(scores.shape[0])
        take = min(k, count)
        if count > take:
            part = np.argpartition(scores, -take)[-take:]
            order = part[np.argsort(scores[part])[::-1]]
        else:
            order = np.argsort(scores)[::-1]
        return [(int(i), max(0.0, min(1.0, float(scores[i])))) for i in order]
    except Exception:
        scored = []
        for i, row in enumerate(matrix):
            scored.append((
                max(0.0, min(1.0, sum(float(a) * float(b) for a, b in zip(query, row)))),
                i,
            ))
        scored.sort(reverse=True)
        return [(i, score) for score, i in scored[:k]]


def _dense_selected(query, matrix, idxs):
    """Cosine of one query against specific rows. Does not sort the registry."""
    if not idxs:
        return []
    try:
        import numpy as np
        rows = np.asarray(matrix, dtype=float)[list(idxs)]
        scores = rows @ np.asarray(query, dtype=float)
        return [
            (idx, max(0.0, min(1.0, float(scores[pos]))))
            for pos, idx in enumerate(idxs)
        ]
    except Exception:
        out = []
        for idx in idxs:
            row = matrix[idx]
            score = sum(float(a) * float(b) for a, b in zip(query, row))
            out.append((idx, max(0.0, min(1.0, score))))
        return out


def _semantic_hits(index, query_text, query_tokens, k):
    """Top semantic candidates over the full registry, not a lexical shortlist."""
    from app.services.classification.nco_embedder import set_retrieval_status

    embeddings = index.get("embeddings")
    embedder = _load_embedder()
    if embeddings is not None and embedder is not None:
        try:
            query = _cached_query_embedding(index, embedder, query_text)
            hits = _top_dense(query, embeddings, k)
            set_retrieval_status("semantic", "")
            return [(idx, score) for idx, score in hits if score > 0.05], "embedding"
        except Exception as e:
            set_retrieval_status("keyword-only", str(e).strip() or "query encode failed")
    query = _cached_query_tfidf(index, query_tokens, query_text)
    scored = [
        (_cosine_sparse(query, doc), idx)
        for idx, doc in enumerate(index["tfidf"])
    ]
    scored.sort(reverse=True)
    hits = [(idx, max(0.0, score)) for score, idx in scored[:k] if score > 0.05]
    return hits, "tfidf"


def _fuzzy_top(index, normalized, k):
    """Fuzzy hits independent of the token postings used by BM25."""
    titles = index.get("norm_titles") or []
    if not titles or not normalized:
        return []
    try:
        from rapidfuzz import fuzz, process
        found = process.extract(normalized, titles, scorer=fuzz.WRatio, limit=k)
        return [
            (idx, float(score) / 100.0)
            for _title, score, idx in found
            if score and float(score) > 0
        ]
    except Exception:
        pass
    counts = Counter()
    for gram in _char_ngrams(normalized):
        for idx in index.get("char_postings", {}).get(gram, ()):
            counts[idx] += 1
    pool = [idx for idx, _count in counts.most_common(80)]
    if not pool:
        pool = list(range(min(len(titles), k)))
    scored = [(_fuzzy(normalized, titles[idx]), idx) for idx in pool]
    scored.sort(reverse=True)
    return [(idx, score) for score, idx in scored[:k] if score > 0.3]


def _hierarchy_consistency(query_tokens: set, doc) -> float:
    """Parent agreement for a node. A parent match is not evidence for the child."""
    if not query_tokens:
        return 0.0
    level = doc.get("level") or "occupation"
    if level != "occupation":
        own = doc.get("title_tokens") or set()
        if not own or not (query_tokens & own):
            return 0.0
        own_cover = len(query_tokens & own) / len(query_tokens)
        parents = set()
        for key in ("division_tokens", "subdivision_tokens", "group_tokens", "family_tokens"):
            parents |= doc.get(key) or set()
        parents -= own
        parent_cover = (len(query_tokens & parents) / len(query_tokens)) if parents else 0.0
        return min(1.0, 0.85 * own_cover + 0.15 * parent_cover)
    levels = (
        doc["division_tokens"],
        doc["subdivision_tokens"],
        doc["group_tokens"],
        doc["family_tokens"],
        doc["title_tokens"],
    )
    path = set()
    for tokens in levels:
        path |= tokens
    cover = len(query_tokens & path) / len(query_tokens)
    parent = 0.0
    for tokens in levels[:-1]:
        if tokens and query_tokens <= tokens:
            parent = 1.0
            break
    return 0.5 * cover + 0.5 * parent


def _add_hit(found, idx, method, rank, score):
    slot = found.setdefault(idx, [])
    slot.append({"method": method, "rank": rank, "score": float(score)})


def _rrf_score(hits) -> float:
    """Reciprocal rank fusion. ``rank`` is 1-based within each method."""
    return sum(1.0 / (_RRF_K + hit["rank"]) for hit in hits)


def _fill_semantic_scores(index, normalized, query_tokens, ordered, semantic_scores, semantic_name, recipe):
    """Cosine only for merged candidates that were outside the semantic top-k."""
    from app.services.classification.nic_retrieval_ablation import skip_semantic_score_fill

    if skip_semantic_score_fill(recipe.retrieval_ablation):
        return
    missing = [idx for idx, _hits in ordered if idx not in semantic_scores]
    if not missing:
        return
    if semantic_name == "embedding" and index.get("embeddings") is not None:
        embedder = _load_embedder()
        if embedder is None:
            return
        try:
            query = _cached_query_embedding(index, embedder, normalized)
            for idx, score in _dense_selected(query, index["embeddings"], missing):
                semantic_scores[idx] = score
        except Exception:
            return
        return
    if semantic_name == "tfidf":
        query = _cached_query_tfidf(index, query_tokens, normalized)
        for idx in missing:
            semantic_scores[idx] = max(0.0, _cosine_sparse(query, index["tfidf"][idx]))


def _retrieve(index, normalized, query_tokens, recipe):
    """Run each retriever on its own, then fuse ranks and dedupe by NCO code."""
    from app.services.classification.nic_retrieval_ablation import (
        use_bm25_retrieval,
        use_fuzzy_retrieval,
        use_phrase_bm25_retrieval,
        use_semantic_retrieval,
    )

    ablation = recipe.retrieval_ablation
    found = {}
    for rank, idx in enumerate(dict.fromkeys(index["by_title"].get(normalized, ())), start=1):
        _add_hit(found, idx, "exact", rank, 1.0)
    for rank, idx in enumerate(dict.fromkeys(index["alias_to_idx"].get(normalized, ())), start=1):
        _add_hit(found, idx, "alias", rank, 0.98)
    if use_fuzzy_retrieval(ablation):
        for rank, (idx, score) in enumerate(_fuzzy_top(index, normalized, recipe.fuzzy_k), start=1):
            _add_hit(found, idx, "fuzzy", rank, score)

    bm25_raw = index["bm25"].scores(query_tokens) if use_bm25_retrieval(ablation) else {}
    bm25_top = sorted(bm25_raw.items(), key=lambda item: item[1], reverse=True)[: recipe.bm25_k]
    max_bm25 = bm25_top[0][1] if bm25_top else 0.0
    if use_bm25_retrieval(ablation):
        for rank, (idx, score) in enumerate(bm25_top, start=1):
            if score <= 0:
                continue
            _add_hit(found, idx, "bm25", rank, (score / max_bm25) if max_bm25 else 0.0)

    phrase_raw = {}
    max_phrase = 0.0
    phrase_index = index.get("phrase_bm25")
    phrase_query = _phrase_features(query_tokens)
    if use_phrase_bm25_retrieval(ablation) and phrase_index is not None and phrase_query:
        phrase_raw = phrase_index.scores(phrase_query)
        phrase_top = sorted(phrase_raw.items(), key=lambda item: item[1], reverse=True)[: recipe.phrase_k]
        max_phrase = phrase_top[0][1] if phrase_top else 0.0
        for rank, (idx, score) in enumerate(phrase_top, start=1):
            if score <= 0:
                continue
            _add_hit(found, idx, "phrase_bm25", rank, (score / max_phrase) if max_phrase else 0.0)

    semantic_hits: list = []
    semantic_name = "tfidf"
    if use_semantic_retrieval(ablation):
        semantic_hits, semantic_name = _semantic_hits(index, normalized, query_tokens, recipe.semantic_k)
    semantic_scores = {}
    for rank, (idx, score) in enumerate(semantic_hits, start=1):
        semantic_scores[idx] = score
        _add_hit(found, idx, semantic_name, rank, score)

    def sort_key(item):
        _idx, hits = item
        return (-_rrf_score(hits), min(hit["rank"] for hit in hits))

    ordered = []
    seen_codes = set()
    for idx, hits in sorted(found.items(), key=sort_key):
        code = index["docs"][idx]["nco_code"]
        if code in seen_codes:
            continue
        seen_codes.add(code)
        ordered.append((idx, hits))
        if len(ordered) >= recipe.shortlist:
            break
    _fill_semantic_scores(
        index, normalized, query_tokens, ordered, semantic_scores, semantic_name, recipe,
    )
    return ordered, bm25_raw, max_bm25, semantic_scores, semantic_name, phrase_raw, max_phrase


def _batch_rerank(query_text, query_tokens, idxs, index):
    """Score every shortlist pair in one cross-encoder call when a model is configured."""
    docs = [index["docs"][idx] for idx in idxs]
    cross = _load_cross_encoder()
    if cross is not None and docs:
        try:
            pairs = [(query_text, doc["search_text"]) for doc in docs]
            raw = cross.predict(pairs, batch_size=32, show_progress_bar=False)
            scores = []
            for value in raw:
                score = float(value)
                if score < 0.0 or score > 1.0:
                    score = 1.0 / (1.0 + math.exp(-score))
                scores.append(max(0.0, min(1.0, score)))
            return scores, "cross_encoder"
        except Exception:
            pass
    scores = []
    for doc in docs:
        title_f = _f1(query_tokens, doc["title_tokens"])
        path = (
            doc["family_tokens"]
            | doc["group_tokens"]
            | doc["subdivision_tokens"]
            | doc["division_tokens"]
        )
        scores.append(max(title_f, 0.85 * _f1(query_tokens, path)))
    return scores, "lexical_rerank"


def _combine(
    signals: dict[str, float],
    use_context: bool,
    use_hierarchy: bool,
    level: str = "occupation",
    weights: dict | None = None,
    recipe=None,
) -> float:
    if weights is not None:
        table = weights
    elif recipe is not None:
        table = recipe.level_weights.get(level) or _WEIGHTS
    else:
        table = _LEVEL_WEIGHTS.get(level) or _WEIGHTS
    names = ["semantic", "rerank", "lexical"]
    if level == "occupation" or signals.get("alias"):
        names.append("alias")
    if use_context and table.get("context"):
        names.append("context")
    if use_hierarchy and table.get("hierarchy"):
        names.append("hierarchy")
    total_w = sum(table[name] for name in names) or 1.0
    return sum(table[name] * signals.get(name, 0.0) for name in names) / total_w


def _result_from_doc(doc, *, status, score, methods, reason, normalized, source_value, alternatives):
    row = doc.get("row") or {}
    level = doc.get("level") or "occupation"
    high = status in ("exact_match", "alias_match", "auto_matched")
    confidence = "high" if high else ("low" if status == "unmatched" else "medium")
    if status == "unmatched":
        code = None
    elif level == "occupation":
        code = doc.get("nco_code") or doc.get("code")
    else:
        code = doc.get("code")
    title = None if status == "unmatched" else doc.get("title")
    occupation_code = code if level == "occupation" else None
    return {
        "level": level,
        "nco_code": occupation_code,
        "occupation_code": occupation_code,
        "code": code,
        "title": title,
        "occupation_title": title if level == "occupation" else None,
        "family_code": row.get("family_code"),
        "family_title": row.get("family_title"),
        "group_code": row.get("group_code"),
        "group_title": row.get("group_title"),
        "subdivision_code": row.get("subdivision_code"),
        "subdivision_title": row.get("subdivision_title"),
        "division_code": row.get("division_code"),
        "division_title": row.get("division_title"),
        "score": round(float(score), 3),
        "confidence_score": round(float(score), 3),
        "confidence": confidence,
        "auto_fill": high,
        "needs_manual_review": not high,
        "source": "nco_pipeline",
        "status": status,
        "matching_method": methods,
        "reason": reason,
        "normalized_value": normalized,
        "source_value": source_value,
        "alternatives": alternatives,
        "needs_llm": status == "needs_review" and score >= _REVIEW_SCORE,
    }


def _title_evidence(qset, title_tokens):
    """Evidence from a node's own title. Parent words are not counted."""
    title_tokens = set(title_tokens or ())
    overlap = set(qset or ()) & title_tokens
    extra = title_tokens - set(qset or ())
    if not qset or not title_tokens:
        recall = precision = 0.0
    else:
        recall = len(overlap) / len(qset)
        precision = len(overlap) / len(title_tokens)
    return {
        "recall": recall,
        "precision": precision,
        "title_subset": bool(title_tokens) and title_tokens <= set(qset or ()),
        "query_subset": bool(qset) and set(qset) <= title_tokens,
        "token_exact": bool(qset) and title_tokens == set(qset),
        "extra": extra,
        "distinctive": bool(overlap - _GENERIC_EVIDENCE),
    }


def _lexically_supported(level, evidence, score) -> bool:
    """True when this node, not its parent or its child, is supported by the input."""
    if not evidence["distinctive"]:
        return False
    if level == "occupation":
        return evidence["title_subset"] and evidence["recall"] >= 0.34 and score >= 0.45
    if evidence["token_exact"] and evidence["recall"] >= 0.67 and score >= 0.45:
        return True
    if evidence["title_subset"] and evidence["recall"] >= 0.67 and score >= 0.5:
        return True
    # A slightly longer official heading may still be the class that was named
    # when the only added words are structural (support, other).
    return (
        evidence["query_subset"]
        and evidence["recall"] >= 0.67
        and evidence["precision"] >= 0.5
        and set(evidence["extra"]) <= _STRUCTURAL_EXTRA
        and score >= 0.5
    )


_LEVEL_REASON = {
    "occupation": "The input names this occupation and it is separated from the next candidate.",
    "family": "The input supports the family classification, but does not provide sufficient evidence for a specific occupation.",
    "group": "The input supports the group classification, but does not provide sufficient evidence for a family or occupation.",
    "subdivision": "The input supports the subdivision classification, but does not provide sufficient evidence for a more specific code.",
    "division": "The input supports the division classification, but does not provide sufficient evidence for a more specific code.",
}


# Steward pick list size for medium/low review (primary + runners-up).
_REVIEW_ALT_LIMIT = 5
# Private dump-only shortlist (Suggest UI / API still use ``_REVIEW_ALT_LIMIT``).
_DUMP_SUGGEST_LIMIT = 10
_DUMP_SUGGEST_KEY = "_dump_suggestions"


def _dump_matches_enabled() -> bool:
    return (os.environ.get("DHARA_DUMP_NCO_MATCHES") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _mixed_alternatives(items, chosen, recipe, limit=4):
    from app.services.classification.nic_scoring import filter_nic_match_candidates

    pool = list(items or [])
    # NIC: section filter + same-title lineage collapse before score order.
    if recipe.nic_filters:
        pool = filter_nic_match_candidates(
            pool, standard_id=recipe.config_key, recipe=recipe,
        )

    alts = []
    seen = set()
    if chosen is not None:
        seen.add((chosen.get("level"), str(chosen.get("code") or "")))
    for item in sorted(pool, key=lambda it: it.get("score") or 0.0, reverse=True):
        key = (item.get("level"), str(item.get("code") or ""))
        if key in seen:
            continue
        seen.add(key)
        row = (item.get("doc") or {}).get("row") or {}
        alts.append({
            "level": item["level"],
            "code": item["code"],
            "title": item.get("title"),
            "score": round(float(item["score"]), 3) if item.get("score") is not None else 0.0,
            "family_code": row.get("family_code"),
            "family_title": row.get("family_title"),
            "group_code": row.get("group_code"),
            "group_title": row.get("group_title"),
            "subdivision_code": row.get("subdivision_code"),
            "subdivision_title": row.get("subdivision_title"),
            "division_code": row.get("division_code"),
            "division_title": row.get("division_title"),
        })
        if len(alts) >= limit:
            break
    return alts


def _primary_pick_from_result(result: dict) -> dict | None:
    code = str(result.get("code") or result.get("nco_code") or "").strip()
    if not code:
        return None
    return {
        "level": result.get("level"),
        "code": code,
        "title": result.get("title") or result.get("occupation_title"),
        "score": result.get("score"),
        "family_code": result.get("family_code"),
        "family_title": result.get("family_title"),
        "group_code": result.get("group_code"),
        "group_title": result.get("group_title"),
        "subdivision_code": result.get("subdivision_code"),
        "subdivision_title": result.get("subdivision_title"),
        "division_code": result.get("division_code"),
        "division_title": result.get("division_title"),
    }


def _build_dump_suggestions(
    result: dict,
    scored_pool: list | None,
    recipe,
    *,
    limit: int = _DUMP_SUGGEST_LIMIT,
) -> list[dict]:
    """Top-N codes+scores for optional file dump only (not shown in the UI)."""
    from app.services.classification.match_signal_export import (
        signal_fields_from_scored_item,
    )
    from app.services.classification.nic_scoring import (
        filter_nic_match_candidates,
        nic_is_section_node,
    )

    picks: list[dict] = []
    seen: set[str] = set()
    nic = recipe.nic_filters

    # Read-only lookup of full _score_pool rows (signals) by code; prefer higher score.
    best_by_code: dict[str, dict] = {}
    for raw in scored_pool or []:
        if not isinstance(raw, dict):
            continue
        code = str(raw.get("code") or raw.get("nco_code") or "").strip()
        if not code:
            continue
        prev = best_by_code.get(code)
        if prev is None:
            best_by_code[code] = raw
            continue
        try:
            if float(raw.get("score") or 0.0) > float(prev.get("score") or 0.0):
                best_by_code[code] = raw
        except (TypeError, ValueError):
            pass

    def _push(item: dict | None) -> None:
        if not item or len(picks) >= limit:
            return
        if nic and nic_is_section_node(item):
            return
        code = str(item.get("code") or "").strip()
        if not code or code in seen:
            return
        seen.add(code)
        # Prefer scored_pool row for signals; never recompute score.
        signal_src = best_by_code.get(code) or item
        row = {
            "rank": len(picks) + 1,
            "level": item.get("level"),
            "code": code,
            "title": item.get("title"),
            "score": item.get("score"),
        }
        row.update(signal_fields_from_scored_item(signal_src))
        picks.append(row)

    primary = _primary_pick_from_result(result)
    if not (nic and primary and nic_is_section_node(primary)):
        _push(primary)
    for item in result.get("candidates") or []:
        _push(item)
    for item in result.get("alternatives") or []:
        _push(item)
    if scored_pool and len(picks) < limit:
        pool = list(scored_pool)
        if nic:
            pool = filter_nic_match_candidates(
                pool, standard_id=recipe.config_key, recipe=recipe,
            )
        chosen = {
            "level": result.get("level"),
            "code": result.get("code") or result.get("nco_code"),
        }
        for item in _mixed_alternatives(pool, chosen, recipe, limit=limit):
            _push(item)
            if len(picks) >= limit:
                break
    return picks


def _attach_dump_suggestions(
    result: dict | None,
    scored_pool: list | None = None,
    recipe=None,
) -> dict | None:
    """Attach or preserve private ``_dump_suggestions`` when dump env is on."""
    if not result or not isinstance(result, dict):
        return result
    prior = result.get(_DUMP_SUGGEST_KEY)
    if not _dump_matches_enabled():
        if _DUMP_SUGGEST_KEY in result:
            out = dict(result)
            out.pop(_DUMP_SUGGEST_KEY, None)
            return out
        return result
    out = dict(result)
    if scored_pool:
        out[_DUMP_SUGGEST_KEY] = _build_dump_suggestions(out, scored_pool, recipe)
    elif isinstance(prior, list) and prior:
        out[_DUMP_SUGGEST_KEY] = prior
    else:
        out[_DUMP_SUGGEST_KEY] = _build_dump_suggestions(out, None, recipe)
    return out


def finalize_review_pick_list(
    result: dict | None,
    scored_pool: list | None = None,
    *,
    limit: int = _REVIEW_ALT_LIMIT,
    recipe=None,
) -> dict | None:
    """Attach multi-pick ``candidates`` for medium/low review matches.

    High-confidence exact / alias / auto_fill results are unchanged. When the
    steward must review (medium/low, needs_review), runners-up from retrieval
    are exposed as ``candidates`` + ``ambiguous`` so the Suggest UI shows chips
    (same pattern as curated span crosswalk picks). Works for NCO and NIC.

    When ``DHARA_DUMP_NCO_MATCHES`` is on, also attaches a private
    ``_dump_suggestions`` list (top 10) for file dump; callers strip it before
    API/job responses so UI shortlist size is unchanged.
    """
    if not result or not isinstance(result, dict):
        return result
    if recipe is None:
        from app.services.classification.match_recipe import capture_match_recipe

        recipe = capture_match_recipe()
    if result.get("status") == "not_an_occupation":
        return _attach_dump_suggestions(result, scored_pool, recipe)
    # Curated span / already multi — leave alone.
    existing = [c for c in (result.get("candidates") or []) if str(c.get("code") or "").strip()]
    if result.get("ambiguous") and len(existing) > 1:
        return _attach_dump_suggestions(result, scored_pool, recipe)
    # Do not alter high-confidence auto paths.
    if result.get("auto_fill") and result.get("confidence") == "high":
        return _attach_dump_suggestions(result, scored_pool, recipe)
    if result.get("status") in ("exact_match", "alias_match"):
        return _attach_dump_suggestions(result, scored_pool, recipe)
    if result.get("status") == "auto_matched" and result.get("confidence") == "high":
        return _attach_dump_suggestions(result, scored_pool, recipe)
    reviewable = (
        result.get("needs_manual_review")
        or result.get("status") in ("needs_review", "unmatched")
        or result.get("confidence") in ("medium", "low")
    )
    if not reviewable:
        return _attach_dump_suggestions(result, scored_pool, recipe)

    out = dict(result)
    chosen = {
        "level": out.get("level"),
        "code": out.get("code") or out.get("nco_code"),
        "title": out.get("title") or out.get("occupation_title"),
        "score": out.get("score"),
    }

    # NIC: full scored_pool → per-level floors → max cap (never pre-truncate to 5).
    if recipe.suggest_chip_floors and scored_pool:
        from app.services.classification.suggest_display import filter_scored_for_suggest

        primary = _primary_pick_from_result(out) or chosen
        picks = filter_scored_for_suggest(
            scored_pool,
            chosen=chosen,
            primary=primary,
            recipe=recipe,
        )
        if len(picks) <= 1:
            if picks:
                out["candidates"] = picks
                out["alternatives"] = []
            return _attach_dump_suggestions(out, scored_pool, recipe)
        out["candidates"] = picks
        out["alternatives"] = picks[1:]
        out["ambiguous"] = True
        out["needs_manual_review"] = True
        out["auto_fill"] = False
        if out.get("status") not in ("needs_review", "unmatched"):
            out["status"] = "needs_review"
        if out.get("confidence") == "high":
            out["confidence"] = "medium"
        return _attach_dump_suggestions(out, scored_pool, recipe)

    # NCO (and NIC without scored_pool): count-capped _mixed_alternatives path.
    alts = list(out.get("alternatives") or [])
    if scored_pool:
        filled = _mixed_alternatives(scored_pool, chosen, recipe, limit=limit)
        if len(alts) < min(2, limit):
            alts = filled
        else:
            seen = {str(a.get("code") or "") for a in alts}
            for item in filled:
                code = str(item.get("code") or "")
                if not code or code in seen:
                    continue
                alts.append(item)
                seen.add(code)
                if len(alts) >= limit:
                    break
        out["alternatives"] = alts

    picks: list = []
    seen_codes: set = set()

    def _push(item: dict | None) -> None:
        if not item:
            return
        code = str(item.get("code") or "").strip()
        if not code or code in seen_codes:
            return
        seen_codes.add(code)
        picks.append({
            "level": item.get("level"),
            "code": code,
            "title": item.get("title"),
            "score": item.get("score"),
            "family_code": item.get("family_code"),
            "family_title": item.get("family_title"),
            "group_code": item.get("group_code"),
            "group_title": item.get("group_title"),
            "subdivision_code": item.get("subdivision_code"),
            "subdivision_title": item.get("subdivision_title"),
            "division_code": item.get("division_code"),
            "division_title": item.get("division_title"),
        })

    _push(_primary_pick_from_result(out))
    for item in out.get("alternatives") or []:
        _push(item)
    for item in existing:
        _push(item)

    if len(picks) <= 1:
        if picks:
            out["candidates"] = picks
        return _attach_dump_suggestions(out, scored_pool, recipe)

    out["candidates"] = picks
    out["alternatives"] = picks[1:]
    out["ambiguous"] = True
    out["needs_manual_review"] = True
    out["auto_fill"] = False
    if out.get("status") not in ("needs_review", "unmatched"):
        out["status"] = "needs_review"
    if out.get("confidence") == "high":
        out["confidence"] = "medium"
    return _attach_dump_suggestions(out, scored_pool, recipe)


def _score_pool(
    level_index, normalized, qset, shortlist, bm25_raw, max_bm25, semantic_scores,
    context_tokens, use_context, recipe, phrase_raw=None, max_phrase=0.0,
):
    pool = [idx for idx, _hits in shortlist]
    if not pool:
        return []
    phrase_raw = phrase_raw or {}
    nic_active = recipe.nic_filters
    nic_class_weights = dict(recipe.nic_leaf_weights) if nic_active and recipe.nic_leaf_weights else None
    hit_map = {idx: hits for idx, hits in shortlist}
    rerank_scores, rerank_name = _batch_rerank(normalized, qset, pool, level_index)
    scored = []
    for idx, rerank in zip(pool, rerank_scores):
        doc = level_index["docs"][idx]
        level = doc.get("level") or "occupation"
        hits = hit_map.get(idx, [])
        fuzzy = next((hit["score"] for hit in hits if hit["method"] == "fuzzy"), None)
        if fuzzy is None:
            fuzzy = _fuzzy(normalized, doc["norm_title"])
        bm25 = (bm25_raw.get(idx, 0.0) / max_bm25) if max_bm25 else 0.0
        phrase_bm25 = (phrase_raw.get(idx, 0.0) / max_phrase) if max_phrase else 0.0
        lexical = max(fuzzy, bm25, phrase_bm25)
        alignment = _phrase_alignment_score(normalized, doc.get("norm_title") or "")
        # Phrase alignment reranks the fused shortlist. It does not vote in RRF.
        if rerank_name == "cross_encoder":
            rerank_signal = (0.7 * rerank) + (0.3 * alignment)
        else:
            rerank_signal = max(rerank, alignment)
        semantic = semantic_scores.get(idx, 0.0)
        # A shared word inside a different title is weak. Down-weight it when
        # the ordered query is not actually present.
        if len(qset) >= 2 and alignment < 0.85 and qset:
            recall = len(qset & doc["title_tokens"]) / len(qset)
            # Partial overlap only. A paraphrase with no shared words keeps its semantic score.
            if 0 < recall < 1.0:
                semantic *= recall
                rerank_signal *= recall
                lexical = max(bm25, phrase_bm25, min(fuzzy, recall))
        alias_signal = 1.0 if any(hit["method"] == "alias" for hit in hits) else 0.0
        hierarchy = _hierarchy_consistency(qset, doc)
        context_score = _f1(
            context_tokens,
            doc["title_tokens"] | doc["family_tokens"] | doc["group_tokens"] | doc["subdivision_tokens"] | doc["division_tokens"],
        ) if use_context else 0.0
        signals = {
            "semantic": semantic,
            "rerank": rerank_signal,
            "lexical": lexical,
            "alias": alias_signal,
            "context": context_score,
            "hierarchy": hierarchy,
        }
        nic_leaf = level == "occupation" and nic_active
        if nic_leaf and nic_class_weights is not None:
            # Class-level table; combine_level family so alias is omitted unless present.
            score = _combine(
                signals,
                use_context=use_context,
                use_hierarchy=True,
                level="family",
                weights=nic_class_weights,
                recipe=recipe,
            )
        else:
            score = _combine(
                signals, use_context=use_context, use_hierarchy=True, level=level, recipe=recipe,
            )
        title_tokens = doc["title_tokens"]
        # Query-in-title +0.04 is occupation-only and NCO-only. Title-in-query elif stays.
        if level == "occupation" and recipe.occupation_title_bonus and qset and qset <= title_tokens:
            score = min(1.0, score + 0.04)
        elif qset and title_tokens and title_tokens <= qset:
            score = min(1.0, score + 0.04)
        if fuzzy >= 0.96:
            score = max(score, 0.93)
        methods = []
        for hit in hits:
            if hit["method"] not in methods:
                methods.append(hit["method"])
        if rerank_name not in methods:
            methods.append(rerank_name)
        if alignment >= 0.85 and "phrase_alignment" not in methods:
            methods.append("phrase_alignment")
        row = {
            "level": level,
            "code": doc.get("code") or doc.get("nco_code"),
            "title": doc.get("title"),
            "score": score,
            "lexical": lexical,
            "semantic": semantic,
            "fuzzy": fuzzy,
            "signals": dict(signals),
            "methods": methods,
            "doc": doc,
            "evidence": _title_evidence(qset, title_tokens),
        }
        # NIC diagnostic only — never added to ``signals`` / ``_combine``.
        if nic_active:
            from app.services.classification.nic_activity import activity_fields_for_pair

            row.update(
                activity_fields_for_pair(
                    normalized,
                    doc.get("title") or doc.get("norm_title") or "",
                )
            )
        scored.append(row)
    scored.sort(key=lambda item: item["score"], reverse=True)
    return scored


def _nic_activity_conflicts(item, nic_active: bool) -> bool:
    """True when a NIC candidate is ineligible for primary due to activity conflict."""
    return bool(nic_active and isinstance(item, dict) and item.get("activity_status") == "conflict")


def _embedding_supported(level, evidence, score, semantic) -> bool:
    """Hierarchy-only. A strong embedding hit still needs some title evidence."""
    if level == "occupation":
        return False
    if semantic < _REVIEW_EMBED_FLOOR or score < 0.55:
        return False
    if evidence.get("token_exact"):
        return True
    # Extra content words mean a narrower class than the input named.
    extras = set(evidence.get("extra") or ())
    if extras and not extras <= _STRUCTURAL_EXTRA:
        return False
    if evidence.get("distinctive") and (
        evidence.get("query_subset") or evidence.get("recall", 0.0) >= 0.5
    ):
        return True
    return False


def title_is_residual(title: str) -> bool:
    """True for official residual buckets: Other …, …, Other(s), NEC / n.e.c."""
    raw = str(title or "").strip()
    if not raw:
        return False
    # Check raw punctuation forms before normalize strips commas.
    if _RESIDUAL_TITLE_TAIL.search(raw):
        return True
    if re.search(r"^other\b", raw, re.I):
        return True
    norm = normalize_text(raw)
    if not norm:
        return False
    tokens = norm.split()
    if "nec" in tokens:
        return True
    if "elsewhere" in tokens and "classified" in tokens:
        return True
    if _RESIDUAL_TITLE_START.search(norm):
        return True
    # After punctuation strip, ", Other" becomes a trailing other token.
    if tokens and tokens[-1] in {"other", "others"}:
        return True
    return bool(tokens and tokens[0] == "other")


def label_has_residual_marker(text: str) -> bool:
    """True when the input itself signals a residual class (Other / NEC / n.e.c.)."""
    norm = expand_abbreviations(normalize_text(text))
    if not norm:
        return False
    tokens = set(norm.split())
    if tokens & _RESIDUAL_INPUT_MARKERS:
        return True
    if "elsewhere" in tokens and "classified" in tokens:
        return True
    return False


def _supported_groups(occupation_scored, hierarchy_scored, recipe, *, source_value=None):
    """Collect supported nodes at every level, then choose a level.

    If any supported node is a genuine token-exact match (and not a residual
    Other/NEC title unless the label itself is residual), prefer the
    **shallowest** among those exact matches. Otherwise keep deepest-first.

    NIC: activity_status=conflict candidates are excluded from both the
    token-exact and deepest-supported branches (exact-title fast path is separate).
    """
    nic_active = recipe.activity_conflict
    grouped = {level: [] for level in _LEVELS}
    for item in occupation_scored:
        if _nic_activity_conflicts(item, nic_active):
            continue
        if _lexically_supported("occupation", item["evidence"], item["score"]):
            grouped["occupation"].append(item)
    for item in hierarchy_scored:
        if _nic_activity_conflicts(item, nic_active):
            continue
        level = item["level"]
        if level not in grouped:
            continue
        if _lexically_supported(level, item["evidence"], item["score"]) or _embedding_supported(
            level, item["evidence"], item["score"], item.get("semantic", 0.0),
        ):
            grouped[level].append(item)

    input_residual = label_has_residual_marker(source_value) if source_value else False
    exact_by_level = {level: [] for level in _SHALLOW_LEVELS}
    for level, items in grouped.items():
        for item in items:
            evidence = item.get("evidence") or {}
            if not evidence.get("token_exact"):
                continue
            # Partial overlap never qualifies as exact (token_exact is full set equality).
            title = item.get("title") or (item.get("doc") or {}).get("title") or ""
            if title_is_residual(title) and not input_residual:
                continue
            exact_by_level[level].append(item)

    for level in _SHALLOW_LEVELS:
        if exact_by_level[level]:
            exact_by_level[level].sort(key=lambda item: item["score"], reverse=True)
            return level, exact_by_level[level]

    # No token-exact candidate: deepest-first among supported levels.
    for level in _LEVELS:
        if grouped[level]:
            grouped[level].sort(key=lambda item: item["score"], reverse=True)
            return level, grouped[level]
    return None, []


def _status_for_group(level, group):
    best = group[0]
    second = group[1]["score"] if len(group) > 1 else 0.0
    margin = best["score"] - second
    token_exact = best["evidence"]["token_exact"]
    separated = margin >= _MARGIN
    if level == "occupation":
        if best["score"] >= _AUTO_SCORE and separated:
            return "auto_matched", _LEVEL_REASON["occupation"]
        if token_exact and separated and best["score"] >= 0.80:
            return "auto_matched", _LEVEL_REASON["occupation"]
        return "needs_review", "More than one occupation is plausible, so the code is not assigned automatically."
    if token_exact and separated and best["score"] >= 0.60:
        return "auto_matched", _LEVEL_REASON[level]
    if best["score"] >= _LEVEL_AUTO[level] and separated:
        return "auto_matched", _LEVEL_REASON[level]
    return (
        "needs_review",
        f"The {level} is the most specific classification with independent evidence, but it is not separated enough to assign automatically.",
    )


def _weak_occupation(item) -> bool:
    """A shortlist row with no lexical, fuzzy, or semantic support."""
    return (
        item["lexical"] < _UNMATCHED_LEXICAL
        and item["semantic"] < 0.55
        and item["score"] < _REVIEW_SCORE
        and item["fuzzy"] < 0.55
    )


def _exact_hierarchy_node(index, normalized, recipe, source_value=None):
    """Return a unique exact hierarchy (or NIC leaf) title hit.

    NCO: prefer the shallowest unique level (unchanged).
    NIC: gather all eligible same-title hits, drop Section, collapse dominated
    ancestors, merge occupation-index leaves; return only when a single
    survivor remains. Multiple incomparable survivors → None (fall through).
    """
    from app.services.classification.nic_scoring import filter_nic_match_candidates

    hierarchy = index.get("hierarchy") or {}
    ids = list(dict.fromkeys((hierarchy.get("by_title") or {}).get(normalized, ())))
    nodes = [hierarchy["docs"][idx] for idx in ids] if ids else []
    input_residual = label_has_residual_marker(source_value or normalized)

    def _title_ok(node) -> bool:
        return input_residual or not title_is_residual(node.get("title") or "")

    if recipe.nic_filters:
        eligible = [node for node in nodes if _title_ok(node)]
        # Merge occupation-index leaves with the same normalized title.
        occ_ids = list(dict.fromkeys((index.get("by_title") or {}).get(normalized, ())))
        for idx in occ_ids:
            doc = index["docs"][idx]
            if _title_ok(doc):
                eligible.append(doc)
        if not eligible:
            return None
        survivors = filter_nic_match_candidates(
            eligible, standard_id=recipe.config_key, recipe=recipe,
        )
        if len(survivors) == 1:
            return survivors[0]
        # 0 or many incomparable → fall through to pools / ambiguity.
        return None

    if not nodes:
        return None
    # Shallowest first among identical titles (e.g. 54 before 541, 631 before 6310).
    for level in ("division", "subdivision", "group", "family"):
        found = [
            node for node in nodes
            if node["level"] == level and _title_ok(node)
        ]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            return None
    return None


def _ensure_hierarchy_embeddings(hierarchy):
    """Lazy-fill hierarchy vectors when a local model is configured after index build."""
    if hierarchy is None or hierarchy.get("embeddings") is not None:
        return
    docs = hierarchy.get("docs") or []
    if not docs:
        return
    try:
        from app.services.classification.nco_embedder import (
            load_prebuilt_hierarchy_embeddings,
        )

        keys = [f"{d.get('level')}:{d.get('code')}" for d in docs]
        prebuilt = load_prebuilt_hierarchy_embeddings(
            keys,
            fingerprint=hierarchy.get("fingerprint"),
            standard_key=hierarchy.get("standard_key") or _cache_standard_key(),
        )
        if prebuilt is not None:
            hierarchy["embeddings"] = prebuilt
            freeze_catalogue_embeddings({"hierarchy": hierarchy})
            return
    except Exception:
        pass
    embedder = _load_embedder()
    if embedder is None:
        return
    try:
        from app.services.classification.nco_embedder import (
            persist_prebuilt_hierarchy_embeddings,
            touch_embedder_used,
        )

        keys = [f"{d.get('level')}:{d.get('code')}" for d in docs]
        texts = [d.get("search_text") or d.get("title") or "" for d in docs]
        hierarchy["embeddings"] = embedder.encode(
            texts, normalize_embeddings=True, show_progress_bar=False,
        )
        touch_embedder_used()
        persist_prebuilt_hierarchy_embeddings(
            keys,
            hierarchy["embeddings"],
            standard_key=hierarchy.get("standard_key") or _cache_standard_key(),
            fingerprint=hierarchy.get("fingerprint"),
        )
        freeze_catalogue_embeddings({"hierarchy": hierarchy})
    except Exception:
        hierarchy["embeddings"] = None


def _hierarchy_level_code_map(hierarchy):
    mapping = hierarchy.get("by_level_code")
    if mapping is not None:
        return mapping
    mapping = {
        (doc["level"], doc["code"]): idx
        for idx, doc in enumerate(hierarchy.get("docs") or [])
    }
    hierarchy["by_level_code"] = mapping
    return mapping


def _parent_hierarchy_idxs(occupation_scored, hierarchy):
    """Parents of the top occupation hits. Wrong tops still contribute several paths."""
    lookup = _hierarchy_level_code_map(hierarchy)
    idxs = []
    for item in occupation_scored[:_REVIEW_OCC_PARENTS]:
        row = (item.get("doc") or {}).get("row") or {}
        for level in ("family", "group", "subdivision", "division"):
            code = str(row.get(f"{level}_code") or "").strip()
            if not code:
                continue
            idx = lookup.get((level, code))
            if idx is not None:
                idxs.append(idx)
    return idxs


def _hierarchy_review_idxs(occupation_scored, hierarchy_scored, hierarchy, normalized, query_tokens):
    """Mixed hierarchy pool for medium/low confidence: parents + shortlist + neighbours."""
    lookup = _hierarchy_level_code_map(hierarchy)
    idxs = []
    idxs.extend(_parent_hierarchy_idxs(occupation_scored, hierarchy))
    for item in hierarchy_scored:
        idx = lookup.get((item["level"], item["code"]))
        if idx is not None:
            idxs.append(idx)
    _ensure_hierarchy_embeddings(hierarchy)
    semantic_hits, _name = _semantic_hits(
        hierarchy, normalized, query_tokens, _REVIEW_HIERARCHY_K,
    )
    for idx, _score in semantic_hits:
        idxs.append(idx)
    return list(dict.fromkeys(idxs))[:_REVIEW_HIERARCHY_K]


def _hierarchy_review_refresh(
    hierarchy,
    normalized,
    query_tokens,
    qset,
    occupation_scored,
    hierarchy_scored,
    context_tokens,
    use_context,
    recipe,
):
    """Rescore a mixed hierarchy pool with embeddings (or TF-IDF) for review rows."""
    if not hierarchy or not hierarchy.get("docs"):
        return hierarchy_scored
    idxs = _hierarchy_review_idxs(
        occupation_scored, hierarchy_scored, hierarchy, normalized, query_tokens,
    )
    if not idxs:
        return hierarchy_scored

    _ensure_hierarchy_embeddings(hierarchy)
    semantic_scores = {}
    semantic_name = "tfidf"
    embeddings = hierarchy.get("embeddings")
    embedder = _load_embedder()
    if embeddings is not None and embedder is not None:
        try:
            query = _cached_query_embedding(hierarchy, embedder, normalized)
            for idx, score in _dense_selected(query, embeddings, idxs):
                semantic_scores[idx] = score
            semantic_name = "embedding"
        except Exception:
            semantic_scores = {}
    if not semantic_scores:
        query = _cached_query_tfidf(hierarchy, query_tokens, normalized)
        for idx in idxs:
            semantic_scores[idx] = max(0.0, _cosine_sparse(query, hierarchy["tfidf"][idx]))
        semantic_name = "tfidf"

    shortlist = []
    for rank, idx in enumerate(idxs, start=1):
        shortlist.append((
            idx,
            [{
                "method": "hierarchy_review",
                "rank": rank,
                "score": float(semantic_scores.get(idx, 0.0)),
            }],
        ))

    bm25_raw = hierarchy["bm25"].scores(query_tokens)
    max_bm25 = max((bm25_raw.get(idx, 0.0) for idx in idxs), default=0.0)
    phrase_raw = {}
    max_phrase = 0.0
    phrase_index = hierarchy.get("phrase_bm25")
    phrase_query = _phrase_features(query_tokens)
    if phrase_index is not None and phrase_query:
        phrase_raw = phrase_index.scores(phrase_query)
        max_phrase = max((phrase_raw.get(idx, 0.0) for idx in idxs), default=0.0)

    refreshed = _score_pool(
        hierarchy, normalized, qset, shortlist, bm25_raw, max_bm25, semantic_scores,
        context_tokens, use_context, recipe, phrase_raw, max_phrase,
    )
    for item in refreshed:
        if semantic_name not in item["methods"]:
            item["methods"].append(semantic_name)
        if "hierarchy_review" not in item["methods"]:
            item["methods"].append("hierarchy_review")
        # A strong hierarchy embedding is review evidence even when lexical overlap is thin.
        sem = item.get("semantic", 0.0)
        if sem >= _REVIEW_EMBED_FLOOR:
            item["score"] = max(item["score"], min(0.89, 0.45 + 0.5 * sem))

    by_key = {}
    for item in hierarchy_scored + refreshed:
        key = (item["level"], item["code"])
        prev = by_key.get(key)
        if prev is None or item["score"] > prev["score"]:
            by_key[key] = item
    return sorted(by_key.values(), key=lambda item: item["score"], reverse=True)


def _apply_residual_policy(result, source_value):
    """Cap residual Other/NEC titles at needs_review unless the label is residual.

    Exact-titled residual inputs (e.g. ``Other Sales Workers``) may still
    auto_fill when status is exact_match / alias_match. NEC-style residual
    markers on the input keep residual candidates eligible but at most
    needs_review unless the official title itself is an exact residual match.
    """
    if not result or not result.get("code"):
        return result
    title = result.get("title") or ""
    if not title_is_residual(title):
        return result
    input_residual = label_has_residual_marker(source_value)
    if not input_residual:
        out = dict(result)
        out["status"] = "needs_review"
        out["auto_fill"] = False
        out["needs_manual_review"] = True
        out["confidence"] = "medium"
        out["needs_llm"] = True
        out["reason"] = (
            (out.get("reason") or "")
            + " Residual Other/NEC titles are not auto-assigned unless the label itself is residual."
        ).strip()
        return out
    # Input has residual marker. Exact title match of "Other …" may auto_fill;
    # NEC-tagged inputs stay review-only.
    norm = expand_abbreviations(normalize_text(source_value))
    tokens = set((norm or "").split())
    nec_style = ("nec" in tokens) or ("elsewhere" in tokens and "classified" in tokens)
    if nec_style and result.get("status") not in ("exact_match", "alias_match"):
        out = dict(result)
        out["status"] = "needs_review"
        out["auto_fill"] = False
        out["needs_manual_review"] = True
        out["confidence"] = "medium"
        out["needs_llm"] = True
        return out
    return result


def _decide_from_pools(
    occupation_scored,
    hierarchy_scored,
    recipe,
    *,
    normalized,
    source_value,
):
    """Pick a result from scored occupation and hierarchy pools."""
    from app.services.classification.nic_scoring import filter_nic_match_candidates

    nic_active = recipe.nic_filters
    occ = list(occupation_scored or [])
    hier = list(hierarchy_scored or [])
    # NIC: keep full scored items (doc/row); filter Section + collapse lineages.
    if nic_active:
        combined_filtered = filter_nic_match_candidates(
            occ + hier, standard_id=recipe.config_key, recipe=recipe,
        )
        occ = [it for it in combined_filtered if it.get("level") == "occupation"]
        hier = [it for it in combined_filtered if it.get("level") != "occupation"]

    combined = occ + hier
    level, group = _supported_groups(
        occ, hier, recipe, source_value=source_value,
    )
    if level is not None:
        best = group[0]
        status, reason = _status_for_group(level, group)
        result = _result_from_doc(
            best["doc"],
            status=status,
            score=best["score"],
            methods=best["methods"],
            reason=reason,
            normalized=normalized,
            source_value=source_value,
            alternatives=_mixed_alternatives(combined, best, recipe),
        )
        result = _apply_residual_policy(result, source_value)
        if result.get("status") == "needs_review":
            result["needs_llm"] = True
        return result

    if not occ and not hier:
        return _unmatched(
            normalized,
            source_value,
            "No classification in the registry shares terms with this value.",
        )

    best_occ = next(
        (
            item for item in occ
            if not _weak_occupation(item) and not _nic_activity_conflicts(item, nic_active)
        ),
        None,
    )
    phrase_hierarchy = [
        item for item in hier
        if not _nic_activity_conflicts(item, nic_active)
        and _phrase_alignment_score(normalized, item["doc"].get("norm_title") or "") >= 0.85
    ]
    alternatives = _mixed_alternatives(combined, None, recipe)
    if phrase_hierarchy and (best_occ is None or phrase_hierarchy[0]["score"] >= best_occ["score"]):
        best = phrase_hierarchy[0]
        result = _result_from_doc(
            best["doc"],
            status="needs_review",
            score=best["score"],
            methods=best["methods"],
            reason="The input appears in order inside this title, but the title adds words the input does not name, so the code is not assigned automatically.",
            normalized=normalized,
            source_value=source_value,
            alternatives=_mixed_alternatives(combined, best, recipe),
        )
        result["needs_llm"] = True
        return result

    strong_hierarchy = [
        item for item in hier
        if not _nic_activity_conflicts(item, nic_active)
        and item.get("semantic", 0.0) >= _REVIEW_EMBED_FLOOR
    ]
    # Prefer the deepest level when embedding scores are tied.
    _depth = {level: i for i, level in enumerate(_LEVELS)}
    strong_hierarchy.sort(
        key=lambda item: (
            item.get("semantic", 0.0),
            item["score"],
            -_depth.get(item["level"], 99),
        ),
        reverse=True,
    )
    occupation_has_strong_semantic = (
        best_occ is not None
        and best_occ.get("semantic", 0.0) >= _REVIEW_EMBED_FLOOR
        and not _weak_occupation(best_occ)
    )
    # Hierarchy embedding may win only when the occupation hit is weak or absent.
    if strong_hierarchy and not occupation_has_strong_semantic and (
        best_occ is None
        or _weak_occupation(best_occ)
        or (
            strong_hierarchy[0].get("semantic", 0.0) >= best_occ.get("semantic", 0.0) + 0.08
            and strong_hierarchy[0]["score"] >= best_occ["score"]
        )
    ):
        best = strong_hierarchy[0]
        result = _result_from_doc(
            best["doc"],
            status="needs_review",
            score=best["score"],
            methods=best["methods"],
            reason="A broader classification is a closer semantic match than any occupation, but it is not assigned automatically.",
            normalized=normalized,
            source_value=source_value,
            alternatives=_mixed_alternatives(combined, best, recipe),
        )
        result["needs_llm"] = True
        return result

    if best_occ is None:
        return _unmatched(
            normalized,
            source_value,
            "No classification in the registry is close enough to assign a code.",
            alternatives=alternatives,
        )

    result = _result_from_doc(
        best_occ["doc"],
        status="needs_review",
        score=best_occ["score"],
        methods=best_occ["methods"],
        reason="The closest occupation is below the evidence bar for automatic assignment, and no broader title is independently supported.",
        normalized=normalized,
        source_value=source_value,
        alternatives=_mixed_alternatives(combined, best_occ, recipe),
    )
    result["needs_llm"] = True
    return result


def _unmatched(normalized, source_value, reason, alternatives=None):
    return {
        "level": None,
        "nco_code": None,
        "occupation_code": None,
        "code": None,
        "title": None,
        "occupation_title": None,
        "family_code": None,
        "family_title": None,
        "group_code": None,
        "group_title": None,
        "subdivision_code": None,
        "subdivision_title": None,
        "division_code": None,
        "division_title": None,
        "score": 0.0,
        "confidence_score": 0.0,
        "confidence": "low",
        "auto_fill": False,
        "needs_manual_review": True,
        "source": "nco_pipeline",
        "status": "unmatched",
        "matching_method": [],
        "reason": reason,
        "normalized_value": normalized,
        "source_value": source_value,
        "alternatives": alternatives or [],
        "needs_llm": False,
    }


def classify_occupation(text, index, context=None, recipe=None):
    """Assign the most specific NCO level that the input itself supports."""
    if recipe is None:
        from app.services.classification.match_recipe import capture_match_recipe

        recipe = capture_match_recipe()
    source_value = str(text or "").strip()
    normalized = expand_abbreviations(normalize_text(source_value))
    if not normalized or not index or not index.get("docs"):
        return None

    exact_ids = list(dict.fromkeys(index["by_title"].get(normalized, ())))
    if len(exact_ids) == 1:
        doc = index["docs"][exact_ids[0]]
        result = _result_from_doc(
            doc,
            status="exact_match",
            score=1.0,
            methods=["exact"],
            reason="Normalized text matches one official occupation title.",
            normalized=normalized,
            source_value=source_value,
            alternatives=[],
        )
        return _apply_residual_policy(result, source_value)

    alias_ids = list(dict.fromkeys(index["alias_to_idx"].get(normalized, ())))
    if len(alias_ids) == 1 and not exact_ids:
        doc = index["docs"][alias_ids[0]]
        result = _result_from_doc(
            doc,
            status="alias_match",
            score=0.98,
            methods=["alias"],
            reason="Normalized text matches one approved occupation alias.",
            normalized=normalized,
            source_value=source_value,
            alternatives=[],
        )
        return _apply_residual_policy(result, source_value)

    hierarchy_exact = _exact_hierarchy_node(index, normalized, recipe, source_value=source_value)
    if hierarchy_exact is not None:
        level = hierarchy_exact["level"]
        result = _result_from_doc(
            hierarchy_exact,
            status="exact_match",
            score=1.0,
            methods=["exact"],
            reason=f"Normalized text matches one official {level} title.",
            normalized=normalized,
            source_value=source_value,
            alternatives=[],
        )
        return _apply_residual_policy(result, source_value)

    query_tokens = _tokens(normalized)
    qset = set(query_tokens)
    context_text = " ".join(
        str((context or {}).get(key) or "")
        for key in ("column", "table_heading", "table_title")
    )
    context_tokens = set(_tokens(
        expand_abbreviations(normalize_text(context_text)),
        classification_sensitive=False,
    ))
    use_context = bool(context_tokens)

    shortlist, bm25_raw, max_bm25, semantic_scores, _semantic_name, phrase_raw, max_phrase = _retrieve(
        index, normalized, query_tokens, recipe,
    )
    occupation_scored = _score_pool(
        index, normalized, qset, shortlist, bm25_raw, max_bm25, semantic_scores,
        context_tokens, use_context, recipe, phrase_raw, max_phrase,
    )
    hierarchy = index.get("hierarchy")
    hierarchy_scored = []
    if hierarchy and hierarchy.get("docs"):
        h_short, h_bm25, h_max, h_semantic, _h_name, h_phrase, h_max_phrase = _retrieve(
            hierarchy, normalized, query_tokens, recipe,
        )
        hierarchy_scored = _score_pool(
            hierarchy, normalized, qset, h_short, h_bm25, h_max, h_semantic,
            context_tokens, use_context, recipe, h_phrase, h_max_phrase,
        )

    result = _decide_from_pools(
        occupation_scored,
        hierarchy_scored,
        recipe,
        normalized=normalized,
        source_value=source_value,
    )
    from app.services.classification.nic_scoring import filter_nic_match_candidates

    scored_pool = list(occupation_scored) + list(hierarchy_scored)
    if recipe.nic_filters:
        scored_pool = filter_nic_match_candidates(
            scored_pool, standard_id=recipe.config_key, recipe=recipe,
        )
    # Medium/low confidence: refresh hierarchy from parents of the top
    # occupations and embedding neighbours, then decide again.
    if (
        result
        and result.get("status") in ("needs_review", "unmatched")
        and hierarchy
        and hierarchy.get("docs")
        and (occupation_scored or hierarchy_scored)
    ):
        refreshed = _hierarchy_review_refresh(
            hierarchy,
            normalized,
            query_tokens,
            qset,
            occupation_scored,
            hierarchy_scored,
            context_tokens,
            use_context,
            recipe,
        )
        if refreshed is not hierarchy_scored:
            reviewed = _decide_from_pools(
                occupation_scored,
                refreshed,
                recipe,
                normalized=normalized,
                source_value=source_value,
            )
            keep_occupation_embedding = (
                result.get("level") == "occupation"
                and reviewed
                and reviewed.get("level") not in (None, "occupation")
                and "embedding" in (result.get("matching_method") or [])
            )
            if reviewed and not keep_occupation_embedding and (
                reviewed.get("status") == "auto_matched"
                or (
                    reviewed.get("status") == "needs_review"
                    and reviewed.get("score", 0.0) >= result.get("score", 0.0)
                )
                or (
                    result.get("status") == "unmatched"
                    and reviewed.get("status") != "unmatched"
                )
            ):
                result = reviewed
                scored_pool = list(occupation_scored) + list(refreshed)
                if recipe.nic_filters:
                    scored_pool = filter_nic_match_candidates(
                        scored_pool, standard_id=recipe.config_key, recipe=recipe,
                    )
            elif reviewed and result.get("status") in ("needs_review", "unmatched"):
                # Keep the first choice, but surface refreshed hierarchy alternatives.
                result = dict(result)
                refresh_pool = list(occupation_scored) + list(refreshed)
                if recipe.nic_filters:
                    from app.services.classification.suggest_display import (
                        filter_scored_for_suggest,
                    )

                    refresh_pool = filter_nic_match_candidates(
                        refresh_pool, standard_id=recipe.config_key, recipe=recipe,
                    )
                    # Full pool → floors → cap (do not pre-truncate to top-5).
                    merged = filter_scored_for_suggest(
                        refresh_pool,
                        chosen={
                            "level": result.get("level"),
                            "code": result.get("code"),
                            "title": result.get("title") or result.get("occupation_title"),
                            "score": result.get("score"),
                        },
                        primary=_primary_pick_from_result(result),
                        recipe=recipe,
                    )
                    result["alternatives"] = merged[1:] if len(merged) > 1 else []
                else:
                    merged = _mixed_alternatives(
                        refresh_pool,
                        {
                            "level": result.get("level"),
                            "code": result.get("code"),
                        },
                        recipe,
                        limit=_REVIEW_ALT_LIMIT,
                    )
                    result["alternatives"] = merged
                if result.get("status") == "needs_review":
                    result["needs_llm"] = True
                scored_pool = list(occupation_scored) + list(refreshed)
                if recipe.nic_filters:
                    scored_pool = filter_nic_match_candidates(
                        scored_pool, standard_id=recipe.config_key, recipe=recipe,
                    )
    # Medium/low review: expose primary + runners-up as multi-pick chips
    # (retrieval path; does not depend on deleted legacy crosswalk).
    return finalize_review_pick_list(result, scored_pool=scored_pool, recipe=recipe)


def rank_occupation(text, index, context=None, recipe=None):
    """Score one label. Returns the deepest supported NCO level."""
    return classify_occupation(text, index, context=context, recipe=recipe)


def ensure_enrichment_table(conn):
    """Approved alias rows. Empty until a steward validates them."""
    if conn is None:
        return
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS nco_occupation_aliases (
                    normalized_alias TEXT NOT NULL,
                    nco_code TEXT NOT NULL,
                    alias_text TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'alias',
                    source TEXT NOT NULL DEFAULT 'curated',
                    PRIMARY KEY (normalized_alias, nco_code)
                )
                """
            )
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass


def load_enrichment_aliases(conn):
    if conn is None:
        return []
    ensure_enrichment_table(conn)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT normalized_alias, nco_code, alias_text, kind, source
                  FROM nco_occupation_aliases
                """
            )
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return []
