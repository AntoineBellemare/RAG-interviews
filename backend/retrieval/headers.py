"""Contextual headers: one model-written sentence per passage, situating it in its interview.

The answer model reads the whole interview, then writes a header for each passage
(who speaks, which question, which topic or Lakota word). Headers are cached by passage
text, so index rebuilds reuse them and only new or changed passages cost model time.
After writing, the index is rebuilt so BM25 and the embeddings include the headers.
"""

from __future__ import annotations

import asyncio
import hashlib
import threading
import time

from .. import projects
from ..answer import llm
from . import index

BATCH = 30
SCHEMA = {
    "type": "object",
    "properties": {
        "headers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"n": {"type": "integer"}, "header": {"type": "string"}},
                "required": ["n", "header"],
            },
        }
    },
    "required": ["headers"],
}
SYSTEM = """You help index a research interview about the linguistic aspects of Lakota symbols.
You receive the full transcript, then numbered passages taken from it. For each passage, write one sentence of at
most 35 words that situates it: who speaks (use the pseudonym), what they are answering or discussing, and which
topic, symbol or Lakota word it concerns. Describe, without interpreting or judging. Refer to people by pseudonym,
or as "they". Reply with JSON only."""


def text_hash(question: str | None, text: str) -> str:
    return hashlib.sha256(f"{question or ''}\n{text}".encode()).hexdigest()


def apply_cached(conn) -> int:
    """Copy cached headers onto the current passages. Returns how many passages have one."""
    rows = conn.execute("SELECT id, question, text FROM passages").fetchall()
    cache = dict(conn.execute("SELECT text_hash, header FROM header_cache").fetchall())
    updates = [(cache[h], r["id"]) for r in rows if (h := text_hash(r["question"], r["text"])) in cache]
    with conn:
        conn.executemany("UPDATE passages SET header = ? WHERE id = ?", updates)
    return len(updates)


def _transcript(conn, interview_id: int) -> str:
    names = dict(conn.execute("SELECT label, pseudonym FROM speakers WHERE interview_id = ?", (interview_id,)).fetchall())
    turns = conn.execute("SELECT speaker_label, text FROM turns WHERE interview_id = ? ORDER BY idx", (interview_id,))
    return "\n".join(f"{names.get(t['speaker_label'], t['speaker_label'])}: {t['text']}" for t in turns)


async def _write(project_id: str, model: str, progress: dict) -> None:
    conn = projects.open_project(project_id)
    try:
        cached = {r[0] for r in conn.execute("SELECT text_hash FROM header_cache")}
        interviews = conn.execute("SELECT id, code FROM interviews ORDER BY number").fetchall()
        todo = []
        for iv in interviews:
            rows = conn.execute(
                """SELECT p.id, p.question, p.text, COALESCE(s.pseudonym, p.speaker_label) AS pseudonym
                   FROM passages p LEFT JOIN speakers s ON s.interview_id = p.interview_id AND s.label = p.speaker_label
                   WHERE p.interview_id = ? ORDER BY p.id""",
                (iv["id"],),
            ).fetchall()
            missing = [r for r in rows if text_hash(r["question"], r["text"]) not in cached]
            if missing:
                todo.append((iv, missing))
        total = sum(len(m) for _, m in todo)
        done = 0
        if todo:
            progress.update(step=f"Loading {model} into memory", done=0, total=0)
            await llm.ensure_loaded(model)
        progress.update(step="Writing passage context", done=0, total=total)
        for iv, missing in todo:
            transcript = _transcript(conn, iv["id"])
            for start in range(0, len(missing), BATCH):
                batch = missing[start : start + BATCH]
                listing = "\n\n".join(
                    f"[{n}] {r['pseudonym']}: {' '.join(r['text'].split()[:90])}" for n, r in enumerate(batch, start=1)
                )
                messages = [
                    {"role": "system", "content": SYSTEM},
                    {"role": "user", "content": f"Interview {iv['code']} transcript:\n\n{transcript}\n\nPassages:\n\n{listing}"},
                ]
                result = await llm.chat_json(model, messages, SCHEMA, timeout=900)
                headers = {h["n"]: " ".join(str(h["header"]).split()) for h in result.get("headers", []) if isinstance(h, dict)}
                with conn:
                    for n, r in enumerate(batch, start=1):
                        if headers.get(n):
                            conn.execute(
                                "INSERT OR REPLACE INTO header_cache (text_hash, model, header) VALUES (?, ?, ?)",
                                (text_hash(r["question"], r["text"]), model, headers[n][:400]),
                            )
                done += len(batch)
                progress.update(step=f"Writing passage context · {iv['code']}", done=done, total=total)
    finally:
        conn.close()


def start(project_id: str, model: str, embedder: str) -> dict:
    current = index.JOBS.get(project_id)
    if current and current["state"] == "running":
        return current
    progress = {"state": "running", "step": "Starting", "done": 0, "total": 0, "error": None, "started": time.time()}
    index.JOBS[project_id] = progress

    def run() -> None:
        try:
            asyncio.run(_write(project_id, model, progress))
        except Exception as exc:  # surface model errors in the interface
            progress.update(state="error", error=str(exc) if isinstance(exc, llm.LLMError) else f"{exc.__class__.__name__}: {exc}")
            return
        index.build(project_id, embedder)  # re-embed with headers

    threading.Thread(target=run, daemon=True).start()
    return progress
