"""Interview sweep: the model reads every interview in full, then writes one answer across them.

For questions about all interviews (main themes, comparisons), top-k retrieval can miss
material. The sweep reads each transcript whole (long ones in two parts), reports up to six
points per interview with an exact quote and its turn number, verifies each quote against
that turn, caches the findings per question and interview, and synthesises.

sweep() yields the same events as ask() plus:
  {"type": "sweep_start", "interviews": [{"interview_id", "code", "title"}]}
  {"type": "finding", "interview_id", "code", "relevant", "points", "cached"}
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import AsyncIterator

from fastapi.concurrency import run_in_threadpool
from rapidfuzz import fuzz

from .. import projects
from ..retrieval.fold import fold
from . import llm
from .ask import _save, status
from .verify import verify

SPLIT_WORDS = 11000  # about 15K tokens, so each part fits the context with room for the reply
MAX_POINTS = 6
MATCH = 90

FINDINGS_SCHEMA = {
    "type": "object",
    "properties": {
        "relevant": {"type": "boolean"},
        "points": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "speaker": {"type": "string"},
                    "summary": {"type": "string"},
                    "quote": {"type": "string"},
                    "turn": {"type": "integer"},
                },
                "required": ["speaker", "summary", "quote", "turn"],
            },
        },
    },
    "required": ["relevant", "points"],
}

READ_SYSTEM = """You read one research interview about the linguistic aspects of Lakota symbols and report what it
says about the researcher's question. Turns are numbered like [t12]. For each relevant point give the pseudonym of the
speaker, a one-sentence summary, a quote of 5 to 30 words copied exactly from that turn, and the turn number.
Report what participants say. Include an interviewer turn only when the participant confirms it. Give at most six
points, the most informative first. If the interview says nothing relevant, set relevant to false and give no points.
Refer to people by pseudonym or as "they". Reply with JSON only."""

SYNTH_SYSTEM = """You write a synthesis for a researcher, across interviews about the linguistic aspects of Lakota
symbols. The numbered items are findings from reading each interview in full: who spoke, a summary and an exact quote.

Rules:
- Base every statement on the findings. Cite them right after the statement, as [1] or [2][5].
- Name speakers with pseudonym and interview code, for example "P3 (I-03)". Use "they" when a pronoun is needed.
- Quote only words that appear in the quotes given, inside double quotes.
- Describe patterns across interviews, where participants agree and where they differ, and say which interviews
  had nothing on the question (listed below the findings).
- For the meaning of a Lakota word, use only the glosses in the lexicon list.
- Write clear paragraphs in English, with no headings, under 450 words."""


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", fold(text)))


def _qhash(question: str) -> str:
    return hashlib.sha256(" ".join(question.lower().split()).encode()).hexdigest()


def _load_interview(conn, interview_id: int) -> dict:
    iv = dict(conn.execute("SELECT id, code, title FROM interviews WHERE id = ?", (interview_id,)).fetchone())
    speakers = {r["label"]: dict(r) for r in conn.execute("SELECT label, role, pseudonym FROM speakers WHERE interview_id = ?", (interview_id,))}
    turns = [dict(t) for t in conn.execute(
        "SELECT id, idx, speaker_label, start_s, end_s, text, words FROM turns WHERE interview_id = ? ORDER BY idx", (interview_id,)
    )]
    for t in turns:
        sp = speakers.get(t["speaker_label"], {})
        t["pseudonym"] = sp.get("pseudonym", t["speaker_label"])
        t["role"] = sp.get("role", "participant")
    iv["turns"] = turns
    iv["content_hash"] = hashlib.sha256(
        json.dumps([[t["pseudonym"], t["role"], t["text"]] for t in turns], ensure_ascii=False).encode()
    ).hexdigest()
    return iv


def split_words(num_ctx: int) -> int:
    """Words per part: SPLIT_WORDS, or fewer when the model runs with a smaller context window."""
    return max(2000, min(SPLIT_WORDS, int((num_ctx - 5000) * 0.7)))


def _parts(turns: list[dict], limit: int = SPLIT_WORDS) -> list[list[dict]]:
    parts, current, words = [], [], 0
    for t in turns:
        if current and words + t["words"] > limit:
            parts.append(current)
            current, words = [], 0
        current.append(t)
        words += t["words"]
    if current:
        parts.append(current)
    return parts


def _check_point(point: dict, turns_by_idx: dict[int, dict], turns: list[dict]) -> dict | None:
    """Attach the transcript turn to a point; keep it only if its quote is found verbatim."""
    quote = " ".join(str(point.get("quote", "")).split()).strip("\"“” ")
    if len(quote.split()) < 3:
        return None
    q = _norm(quote)
    candidates = [turns_by_idx[point["turn"]]] if point.get("turn") in turns_by_idx else []
    best, where = 0.0, None
    for t in candidates + turns:
        score = fuzz.partial_ratio(q, _norm(t["text"]))
        if score > best:
            best, where = score, t
        if best >= 99:
            break
    if where is None or best < MATCH:
        return None
    return {
        "summary": " ".join(str(point.get("summary", "")).split()),
        "quote": quote,
        "turn_id": where["id"],
        "start_s": where["start_s"],
        "pseudonym": where["pseudonym"],
        "role": where["role"],
        "turn_text": where["text"],
        "score": round(best),
    }


async def _read(model: str, question: str, iv: dict) -> dict:
    turns_by_idx = {t["idx"]: t for t in iv["turns"]}
    points: list[dict] = []
    dropped = 0
    for part in _parts(iv["turns"], split_words(llm.ctx_for(model))):
        transcript = "\n".join(f"[t{t['idx']}] {t['pseudonym']}: {t['text']}" for t in part)
        messages = [
            {"role": "system", "content": READ_SYSTEM},
            {"role": "user", "content": f"Interview {iv['code']}:\n\n{transcript}\n\nQuestion: {question}"},
        ]
        result = await llm.chat_json(model, messages, FINDINGS_SCHEMA, timeout=900)
        for p in (result.get("points") or [])[:MAX_POINTS]:
            checked = _check_point(p, turns_by_idx, iv["turns"])
            if checked:
                points.append(checked)
            else:
                dropped += 1
    return {"relevant": bool(points), "points": points[:MAX_POINTS], "dropped": dropped}


def _cached(project_id: str, qhash: str, iv: dict, model: str) -> dict | None:
    conn = projects.open_project(project_id)
    try:
        row = conn.execute(
            "SELECT result FROM findings WHERE question_hash = ? AND interview_id = ? AND content_hash = ? AND model = ?",
            (qhash, iv["id"], iv["content_hash"], model),
        ).fetchone()
        return json.loads(row[0]) if row else None
    finally:
        conn.close()


def _store(project_id: str, qhash: str, iv: dict, model: str, result: dict) -> None:
    conn = projects.open_project(project_id)
    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO findings (question_hash, interview_id, content_hash, model, result) VALUES (?, ?, ?, ?, ?)",
                (qhash, iv["id"], iv["content_hash"], model, json.dumps(result, ensure_ascii=False)),
            )
    finally:
        conn.close()


def _setup(project_id: str, interview_ids: list[int] | None) -> tuple[list[dict], list[dict]]:
    conn = projects.open_project(project_id)
    try:
        ids = [r[0] for r in conn.execute("SELECT id FROM interviews ORDER BY number")]
        ids = [i for i in ids if not interview_ids or i in interview_ids]
        interviews = [_load_interview(conn, i) for i in ids]
        glosses = [
            {"canonical": r["canonical"], "variants": json.loads(r["variants"]), "gloss": r["gloss"]}
            for r in conn.execute("SELECT canonical, variants, gloss FROM lexicon WHERE gloss != ''")
        ]
        return interviews, glosses
    finally:
        conn.close()


def _synth_messages(question: str, items: list[dict], silent: list[str], glosses: list[dict]) -> list[dict]:
    lines = ["Findings:", ""]
    for it in items:
        lines.append(f"[{it['n']}] {it['pseudonym']} ({it['code']}): {it['summary']} Quote: \"{it['quote']}\"")
    lines.append("")
    lines.append(f"Interviews with nothing on the question: {', '.join(silent) if silent else 'none'}.")
    # Only glosses for terms the findings mention keep the prompt short.
    text = _norm(" ".join(it["quote"] + " " + it["summary"] for it in items))
    used = [g for g in glosses if any(_norm(s) and _norm(s) in text for s in [g["canonical"], *g["variants"]])]
    if used:
        lines += ["", "Lexicon (researcher's glosses):"]
        lines += [f"- {', '.join([g['canonical'], *g['variants']])}: {g['gloss']}" for g in used]
    lines += ["", f"Question: {question}"]
    return [{"role": "system", "content": SYNTH_SYSTEM}, {"role": "user", "content": "\n".join(lines)}]


async def sweep(project_id: str, question: str, *, model: str, interview_ids: list[int] | None = None) -> AsyncIterator[dict]:
    started = time.perf_counter()
    interviews, glosses = await run_in_threadpool(_setup, project_id, interview_ids)
    if not interviews:
        yield {"type": "error", "message": "This project has no interviews to read."}
        return
    yield {"type": "sweep_start", "interviews": [{"interview_id": iv["id"], "code": iv["code"], "title": iv["title"]} for iv in interviews]}

    qhash = _qhash(question)
    results: dict[int, dict] = {}
    loaded = False
    for i, iv in enumerate(interviews):
        cached = await run_in_threadpool(_cached, project_id, qhash, iv, model)
        if cached is None and not loaded:
            if not await llm.is_ready(model):
                yield status("load", f"Loading {model} into memory")
                try:
                    await llm.ensure_loaded(model)
                except llm.LLMError as exc:
                    yield {"type": "error", "message": str(exc)}
                    return
            loaded = True
        yield status("read", f"Reading {iv['code']}", code=iv["code"], done=i, total=len(interviews))
        try:
            result = cached or await _read(model, question, iv)
        except llm.LLMError as exc:
            yield {"type": "error", "message": f"{iv['code']}: {exc}"}
            return
        if cached is None:
            await run_in_threadpool(_store, project_id, qhash, iv, model, result)
        results[iv["id"]] = result
        yield {
            "type": "finding",
            "interview_id": iv["id"],
            "code": iv["code"],
            "relevant": result["relevant"],
            "points": [{k: p[k] for k in ("summary", "quote", "pseudonym", "turn_id", "start_s")} for p in result["points"]],
            "cached": cached is not None,
        }
    read_s = time.perf_counter() - started

    items, n = [], 0
    for iv in interviews:
        for p in results[iv["id"]]["points"]:
            n += 1
            items.append({
                "n": n, "interview_id": iv["id"], "code": iv["code"], "title": iv["title"], "pseudonym": p["pseudonym"],
                "role": p["role"], "turn_first": p["turn_id"], "turn_last": p["turn_id"], "start_s": p["start_s"],
                "question": None, "summary": p["summary"], "quote": p["quote"], "text": p["turn_text"],
            })
    coverage = [
        {"interview_id": iv["id"], "code": iv["code"], "title": iv["title"],
         "results": len(results[iv["id"]]["points"]), "candidates": len(results[iv["id"]]["points"])}
        for iv in interviews
    ]
    silent = [iv["code"] for iv in interviews if not results[iv["id"]]["points"]]
    yield {"type": "sources", "passages": items, "coverage": coverage, "expansions": [], "candidates": len(items), "warnings": []}
    if not items:
        yield {"type": "error", "message": "No interview says anything on this question."}
        return

    if not await llm.is_ready(model):
        yield status("load", f"Loading {model} into memory")
        try:
            await llm.ensure_loaded(model)
        except llm.LLMError as exc:
            yield {"type": "error", "message": str(exc)}
            return
    yield status("answer", "Writing the synthesis")
    t0 = time.perf_counter()
    chunks, stats = [], {}
    try:
        async for event in llm.chat_stream(model, _synth_messages(question, items, silent, glosses)):
            if "text" in event:
                chunks.append(event["text"])
                yield {"type": "token", "text": event["text"]}
            else:
                stats = event["stats"]
    except llm.LLMError as exc:
        yield {"type": "error", "message": str(exc)}
        return
    answer = "".join(chunks).strip()
    check = verify(answer, [it["text"] for it in items])
    stats |= {"seconds": {"read": round(read_s, 1), "answer": round(time.perf_counter() - t0, 1),
                          "total": round(time.perf_counter() - started, 1)}}
    plan = {"queries": [], "question_type": "sweep",
            "interviews": [{"code": iv["code"], "points": len(results[iv["id"]]["points"]),
                            "dropped": results[iv["id"]].get("dropped", 0)} for iv in interviews]}
    query_id = await run_in_threadpool(
        _save, project_id,
        {"question": question, "mode": "sweep", "model": model,
         "filters": {"interview_ids": interview_ids}, "plan": plan, "passages": items, "coverage": coverage,
         "answer": answer, "verification": check, "stats": stats},
    )
    yield {"type": "done", "query_id": query_id, "verification": check, "stats": stats}
