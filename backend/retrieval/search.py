"""Hybrid search: folded BM25 with lexicon expansion, dense vectors, rank fusion, reranking."""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from ..runtime import local_models
from . import index as index_mod
from . import lexicon
from .bm25 import STOPWORDS, _stemmer, analyze, analyze_terms
from .fold import _WORD, tokens

FIRST_STAGE = 50   # candidates kept from BM25 and from dense search
FUSED = 40         # candidates sent to the reranker
RRF_K = 60


@dataclass
class Pool:
    """First-stage candidates for one query, before reranking."""

    fused: list[int]
    bm25_rank: dict[int, int]
    dense_rank: dict[int, int]
    bm25_scores: np.ndarray
    dense_scores: np.ndarray
    query_terms: list[str]
    expansions: list[dict]
    bridges: dict[str, list[str]]
    timings: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _top(scores: np.ndarray, mask: np.ndarray, n: int, positive_only: bool) -> list[int]:
    allowed = np.where(mask & (scores > 0) if positive_only else mask)[0]
    if not len(allowed):
        return []
    order = allowed[np.argsort(-scores[allowed], kind="stable")]
    return order[:n].tolist()


def _highlight_spans(text: str, stems: set[str]) -> list[tuple[int, int]]:
    spans = []
    for match in _WORD.finditer(text):
        folded = tokens(match.group())
        if folded and any(t not in STOPWORDS and _stemmer.stemWord(t) in stems for t in folded):
            spans.append((match.start(), match.end()))
    return spans


def _mask(idx, interview_ids: list[int] | None, roles: tuple[str, ...]) -> np.ndarray:
    mask = np.isin(idx.roles, list(roles))
    if interview_ids:
        mask &= np.isin(idx.interview_ids, interview_ids)
    return mask


def pool(conn, idx, query: str, mask: np.ndarray, use_dense: bool = True) -> Pool:
    """Keyword and meaning-based candidates for one query, merged by reciprocal rank fusion."""
    timings: dict[str, float] = {}
    warnings: list[str] = []

    # Lexical stage, with every spelling of the Lakota terms the question names.
    t0 = time.perf_counter()
    expansions = lexicon.expansion_forms(conn, lexicon.expand_query(lexicon.list_entries(conn), query))
    bridges = idx.bm25.spelling_bridges(query)
    query_terms = (
        analyze(query)
        + analyze_terms([f for e in expansions for f in e["forms"]])
        + [t for terms in bridges.values() for t in terms]
    )
    bm25_scores = idx.bm25.scores(query_terms)
    bm25_top = _top(bm25_scores, mask, FIRST_STAGE, positive_only=True)
    timings["bm25"] = time.perf_counter() - t0

    # Dense stage.
    dense_top: list[int] = []
    dense_scores = np.zeros(idx.size, dtype=np.float32)
    if use_dense and idx.vectors is not None and idx.embedder:
        t0 = time.perf_counter()
        try:
            dense_scores = idx.vectors @ local_models.encode_query(idx.embedder, query)
            dense_top = _top(dense_scores, mask, FIRST_STAGE, positive_only=False)
        except local_models.ModelMissing as exc:
            warnings.append(str(exc))
        timings["dense"] = time.perf_counter() - t0
    elif use_dense:
        warnings.append("Meaning-based search is unavailable until the index is rebuilt with an embedding model.")

    bm25_rank = {i: r + 1 for r, i in enumerate(bm25_top)}
    dense_rank = {i: r + 1 for r, i in enumerate(dense_top)}
    fused_score: Counter = Counter()
    for ranks in (bm25_rank, dense_rank):
        for i, r in ranks.items():
            fused_score[i] += 1.0 / (RRF_K + r)
    fused = [i for i, _ in fused_score.most_common(FUSED)]
    return Pool(fused, bm25_rank, dense_rank, bm25_scores, dense_scores, query_terms, expansions, bridges, timings, warnings)


def _rerank(idx, query: str, positions: list[int], reranker: str | None, warnings: list[str]) -> tuple[list[int], dict[int, float]]:
    if not reranker or not positions:
        return positions, {}
    try:
        scores = local_models.rerank(reranker, query, [idx.texts[i] for i in positions])
    except local_models.ModelMissing as exc:
        warnings.append(str(exc))
        return positions, {}
    score = {i: float(s) for i, s in zip(positions, scores)}
    return sorted(positions, key=lambda i: -score[i]), score


def _cap(idx, ordered: list[int], k: int, per_interview: int) -> list[int]:
    """Keep at most `per_interview` passages from one interview."""
    final, per = [], Counter()
    for i in ordered:
        iid = int(idx.interview_ids[i])
        if per[iid] < per_interview:
            final.append(i)
            per[iid] += 1
        if len(final) == k:
            break
    return final


def _coverage(conn, idx, candidates: list[int], final: list[int], interview_ids: list[int] | None) -> list[dict]:
    candidates_per_interview = Counter(int(idx.interview_ids[i]) for i in candidates)
    results_per_interview = Counter(int(idx.interview_ids[i]) for i in final)
    rows = conn.execute("SELECT id, code, title FROM interviews ORDER BY number").fetchall()
    return [
        {
            "interview_id": row["id"],
            "code": row["code"],
            "title": row["title"],
            "results": results_per_interview.get(row["id"], 0),
            "candidates": candidates_per_interview.get(row["id"], 0),
        }
        for row in rows
        if not interview_ids or row["id"] in interview_ids
    ]


def _empty(query: str) -> dict:
    return {"query": query, "results": [], "expansions": [], "spelling_bridges": {}, "coverage": [], "timings": {},
            "counts": {}, "warnings": ["The search index is empty. Build it from the Library page."]}


def search(
    conn,
    project_id: str,
    query: str,
    *,
    interview_ids: list[int] | None = None,
    roles: tuple[str, ...] = ("participant", "other"),
    k: int = 12,
    per_interview: int = 4,
    use_dense: bool = True,
    use_rerank: bool = True,
    reranker: str | None = None,
) -> dict:
    idx = index_mod.load(project_id, conn)
    if not idx.size:
        return _empty(query)
    mask = _mask(idx, interview_ids, roles)
    p = pool(conn, idx, query, mask, use_dense)
    t0 = time.perf_counter()
    ordered, rerank_score = _rerank(idx, query, p.fused, reranker if use_rerank else None, p.warnings)
    if rerank_score:
        p.timings["rerank"] = time.perf_counter() - t0
    final = _cap(idx, ordered, k, per_interview)
    fused_rank = {i: r + 1 for r, i in enumerate(p.fused)}

    results = describe(conn, idx, final, p.query_terms)
    for r, i in zip(results, final):
        r["ranks"] = {
            "bm25": p.bm25_rank.get(i),
            "dense": p.dense_rank.get(i),
            "fused": fused_rank.get(i),
            "bm25_score": round(float(p.bm25_scores[i]), 3),
            "dense_score": round(float(p.dense_scores[i]), 3) if p.dense_rank else None,
            "rerank_score": round(rerank_score[i], 3) if i in rerank_score else None,
        }
    return {
        "query": query,
        "results": results,
        "expansions": p.expansions,
        "spelling_bridges": p.bridges,
        "coverage": _coverage(conn, idx, p.fused, final, interview_ids),
        "counts": {"passages": int(mask.sum()), "bm25": len(p.bm25_rank), "dense": len(p.dense_rank), "fused": len(p.fused)},
        "timings": {k_: round(v * 1000) for k_, v in p.timings.items()},
        "warnings": p.warnings,
    }


def gather(
    conn,
    project_id: str,
    question: str,
    queries: list[str],
    *,
    interview_ids: list[int] | None = None,
    roles: tuple[str, ...] = ("participant", "other"),
    k: int = 14,
    per_interview: int = 3,
    reranker: str | None = None,
) -> dict:
    """Passages for an answer: candidates from the question and each sub-query, reranked against the question."""
    idx = index_mod.load(project_id, conn)
    if not idx.size:
        return _empty(question)
    mask = _mask(idx, interview_ids, roles)
    pools = [pool(conn, idx, q, mask) for q in dict.fromkeys([question, *queries])]
    candidates = list(dict.fromkeys(i for p in pools for i in p.fused))
    warnings = list(dict.fromkeys(w for p in pools for w in p.warnings))
    ordered, scores = _rerank(idx, question, candidates, reranker, warnings)
    final = _cap(idx, ordered, k, per_interview)
    terms = [t for p in pools for t in p.query_terms]
    results = describe(conn, idx, final, terms)
    for r, i in zip(results, final):
        r["rerank_score"] = round(scores[i], 3) if i in scores else None
    expansions = {e["id"]: e for p in pools for e in p.expansions}
    return {
        "results": results,
        "coverage": _coverage(conn, idx, candidates, final, interview_ids),
        "expansions": list(expansions.values()),
        "candidates": len(candidates),
        "warnings": warnings,
    }


def describe(conn, idx, positions: list[int], query_terms: list[str]) -> list[dict]:
    if not positions:
        return []
    ids = [int(idx.ids[i]) for i in positions]
    marks = ",".join("?" * len(ids))
    rows = {
        r["id"]: dict(r)
        for r in conn.execute(
            f"""SELECT p.id, p.interview_id, p.speaker_label, p.role, p.turn_first, p.turn_last, p.start_s, p.end_s,
                       p.question, p.text, p.header, i.code, i.title, s.pseudonym
                FROM passages p JOIN interviews i ON i.id = p.interview_id
                LEFT JOIN speakers s ON s.interview_id = p.interview_id AND s.label = p.speaker_label
                WHERE p.id IN ({marks})""",
            ids,
        )
    }
    stems = set(query_terms)
    out = []
    for rank, pid in enumerate(ids, start=1):
        row = rows[pid]
        row["rank"] = rank
        row["pseudonym"] = row["pseudonym"] or row["speaker_label"]
        row["highlights"] = _highlight_spans(row["text"], stems)
        out.append(row)
    return out
