"""Answer a question: plan searches, gather passages, stream a cited answer, verify it.

ask() yields events for the browser:
  {"type": "status", "stage", "text"}             progress: stage is one of STAGES
  {"type": "plan", "queries", "question_type"}    the search plan
  {"type": "sources", "passages", "coverage", ...} the numbered passages given to the model
  {"type": "token", "text"}                       answer text as it is written
  {"type": "done", "query_id", "verification", "stats"}
  {"type": "error", "message"}
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator

from fastapi.concurrency import run_in_threadpool

from .. import projects
from ..retrieval import search
from . import llm, prompts
from .verify import verify

# Passages given to the model, and the cap per interview, by question type.
BUDGET = {"local": (10, 4), "comparative": (14, 3), "global": (16, 2)}
STAGES = ("load", "plan", "search", "answer")


def status(stage: str, text: str, **extra) -> dict:
    return {"type": "status", "stage": stage, "text": text} | extra


SNAPSHOT_FIELDS = (
    "id", "interview_id", "code", "title", "pseudonym", "role", "speaker_label",
    "turn_first", "turn_last", "start_s", "end_s", "question", "text",
)


def _gather(project_id: str, question: str, queries: list[str], interview_ids, roles, reranker, budget) -> tuple[dict, list[dict]]:
    conn = projects.open_project(project_id)
    try:
        k, per = budget
        found = search.gather(
            conn, project_id, question, queries,
            interview_ids=interview_ids, roles=roles, k=k, per_interview=per, reranker=reranker,
        )
        ids = [r["id"] for r in found["results"]]
        glosses = []
        if ids:
            marks = ",".join("?" * len(ids))
            rows = conn.execute(
                f"""SELECT DISTINCT l.canonical, l.variants, l.gloss FROM lexicon l
                    JOIN term_hits h ON h.term_id = l.id WHERE h.passage_id IN ({marks})""",
                ids,
            ).fetchall()
            glosses = [{"canonical": r["canonical"], "variants": json.loads(r["variants"]), "gloss": r["gloss"]} for r in rows]
        return found, glosses
    finally:
        conn.close()


def _check(answer: str, passages: list[dict]) -> dict:
    return verify(answer, [p["text"] for p in passages], [p.get("question") for p in passages])


def _save(project_id: str, record: dict) -> int:
    conn = projects.open_project(project_id)
    try:
        with conn:
            cur = conn.execute(
                """INSERT INTO queries (question, mode, model, filters, plan, passages, coverage, answer, verification, stats)
                   VALUES (:question, :mode, :model, :filters, :plan, :passages, :coverage, :answer, :verification, :stats)""",
                {k: (v if isinstance(v, str) or v is None else json.dumps(v, ensure_ascii=False)) for k, v in record.items()},
            )
        return cur.lastrowid
    finally:
        conn.close()


async def ask(
    project_id: str,
    question: str,
    *,
    model: str,
    reranker: str | None,
    interview_ids: list[int] | None = None,
    include_interviewer: bool = False,
) -> AsyncIterator[dict]:
    started = time.perf_counter()
    timings: dict[str, float] = {}
    roles = ("participant", "other", "interviewer") if include_interviewer else ("participant", "other")

    if not await llm.is_ready(model):
        yield status("load", f"Loading {model} into memory")
        t0 = time.perf_counter()
        try:
            await llm.ensure_loaded(model)
        except llm.LLMError as exc:
            yield {"type": "error", "message": str(exc)}
            return
        timings["load"] = time.perf_counter() - t0

    yield status("plan", "Planning the searches")
    t0 = time.perf_counter()
    try:
        plan = await llm.chat_json(model, prompts.plan_messages(question), prompts.PLAN_SCHEMA, timeout=300)
    except llm.LLMError as exc:
        yield {"type": "error", "message": str(exc)}
        return
    timings["plan"] = time.perf_counter() - t0
    queries = list(dict.fromkeys(q.strip() for q in plan.get("queries", []) if isinstance(q, str) and q.strip()))[:4]
    qtype = plan.get("question_type") if plan.get("question_type") in BUDGET else "local"
    yield {"type": "plan", "queries": queries, "question_type": qtype}

    yield status("search", "Searching the interviews")
    t0 = time.perf_counter()
    found, glosses = await run_in_threadpool(
        _gather, project_id, question, queries, interview_ids, roles, reranker, BUDGET[qtype]
    )
    timings["search"] = time.perf_counter() - t0
    passages = [{f: r.get(f) for f in SNAPSHOT_FIELDS} | {"n": n} for n, r in enumerate(found["results"], start=1)]
    yield {
        "type": "sources",
        "passages": passages,
        "coverage": found["coverage"],
        "expansions": found["expansions"],
        "candidates": found["candidates"],
        "warnings": found["warnings"],
    }
    if not passages:
        yield {"type": "error", "message": "No passage matched this question. Check that the search index is built."}
        return

    yield status("answer", "Writing the answer")
    t0 = time.perf_counter()
    chunks: list[str] = []
    stats: dict = {}
    try:
        async for event in llm.chat_stream(model, prompts.answer_messages(question, passages, glosses)):
            if "text" in event:
                chunks.append(event["text"])
                yield {"type": "token", "text": event["text"]}
            else:
                stats = event["stats"]
    except llm.LLMError as exc:
        yield {"type": "error", "message": str(exc)}
        return
    timings["answer"] = time.perf_counter() - t0
    answer = "".join(chunks).strip()
    check = _check(answer, passages)
    stats |= {"seconds": {k: round(v, 1) for k, v in timings.items()} | {"total": round(time.perf_counter() - started, 1)}}

    query_id = await run_in_threadpool(
        _save,
        project_id,
        {
            "question": question,
            "mode": "ask",
            "model": model,
            "filters": {"interview_ids": interview_ids, "include_interviewer": include_interviewer},
            "plan": {"queries": queries, "question_type": qtype},
            "passages": passages,
            "coverage": found["coverage"],
            "answer": answer,
            "verification": check,
            "stats": stats,
        },
    )
    yield {"type": "done", "query_id": query_id, "verification": check, "stats": stats}


# History -------------------------------------------------------------------------------


def _decode(row) -> dict:
    item = dict(row)
    for key in ("filters", "plan", "passages", "coverage", "verification", "stats"):
        if item.get(key):
            item[key] = json.loads(item[key])
    return item


def history(conn, limit: int = 100) -> list[dict]:
    rows = conn.execute(
        "SELECT id, created_at, question, mode, model, pinned FROM queries ORDER BY pinned DESC, id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_query(conn, query_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM queries WHERE id = ?", (query_id,)).fetchone()
    if not row:
        return None
    item = _decode(row)
    if item.get("mode") == "ask" and item.get("answer") and item.get("passages"):
        item["verification"] = _check(item["answer"], item["passages"])  # answers saved earlier get today's check
    return item
