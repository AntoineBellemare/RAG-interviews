from __future__ import annotations

import asyncio
import json

import numpy as np

from backend import projects
from backend.answer import ask as ask_mod
from backend.answer import llm
from backend.answer.verify import verify
from backend.retrieval import index
from backend.runtime import local_models
from tests.test_retrieval import FIXTURES, _fake_vector  # noqa: F401  (fixtures reused)
from backend import config
from backend.ingest import store
from backend.retrieval.bm25 import analyze

PASSAGES = [
    "In my family people wrote it Wakan Tanka, without the marks, on the cards we kept.",
    "It mattered more to the teachers than to the elders, I would say.",
]


def test_verify_markers_and_quotes():
    answer = (
        'P1b says the family wrote "Wakan Tanka, without the marks" [1]. '
        'Teachers cared more than elders [2][3]. One participant said "the elders never wrote anything down" [2].'
    )
    check = verify(answer, PASSAGES)
    assert check["cited"] == [1, 2]
    assert check["invalid_markers"] == [3]
    assert [q["ok"] for q in check["quotes"]] == [True, False]
    assert check["quotes_failed"] == 1


def test_verify_keeps_quote_marks_paired_after_short_quotes():
    answer = (
        'P1b calls it "closer" than other words, and says the family wrote '
        '"Wakan Tanka, without the marks, on the cards" [1].'
    )
    check = verify(answer, PASSAGES)
    assert [q["text"] for q in check["quotes"]] == ["Wakan Tanka, without the marks, on the cards"]
    assert check["quotes_failed"] == 0


def test_verify_quote_cited_to_wrong_passage_and_ranges():
    answer = 'They said "mattered more to the teachers than to the elders" [1]. See also [1-2] and [1, 2].'
    check = verify(answer, PASSAGES)
    assert check["quotes"][0]["ok"] and check["quotes"][0]["cited_elsewhere"]
    assert check["cited"] == [1, 2] and check["invalid_markers"] == []


QUESTIONS = ["So the cards your grandmother kept had no marks at all, is that right?", None]


def test_verify_marks_quotes_taken_from_the_interviewer_turn():
    answer = (
        'P1b says the cards "your grandmother kept had no marks" [1], '
        'and that the family wrote "Wakan Tanka, without the marks" [1]. '
        'They add "the elders never wrote anything down" [2].'
    )
    check = verify(answer, PASSAGES, QUESTIONS)
    assert [(q["ok"], q["interviewer"]) for q in check["quotes"]] == [(False, True), (True, False), (False, False)]
    assert check["quotes"][0]["passage"] == 1 and not check["quotes"][0]["cited_elsewhere"]
    assert check["quotes_failed"] == 2 and check["quotes_interviewer"] == 1
    assert verify(answer, PASSAGES)["quotes_interviewer"] == 0  # sweeps give no interviewer turn


def test_the_answer_prompt_keeps_the_interviewer_line_apart():
    from backend.answer import prompts

    p = {"pseudonym": "P1b", "code": "I-01", "start_s": 75, "question": QUESTIONS[0], "text": PASSAGES[0]}
    messages = prompts.answer_messages("How was the name written?", [p], [])
    assert "Interviewer asked: So the cards" in messages[1]["content"] and "P1b said: In my family" in messages[1]["content"]
    assert 'Never quote it' in messages[0]["content"] and '"said:" line' in messages[0]["content"]


def test_a_saved_answer_gets_the_current_quote_check(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "projects")
    p = projects.create_project("Saved")
    passages = [{"n": 1, "text": PASSAGES[0], "question": QUESTIONS[0]}]
    old = {"cited": [1], "uncited": [], "invalid_markers": [], "quotes": [], "quotes_ok": 0, "quotes_failed": 1}
    qid = ask_mod._save(p["id"], {
        "question": "q", "mode": "ask", "model": "m", "filters": {}, "plan": {}, "passages": passages, "coverage": [],
        "answer": 'P1b says the cards "your grandmother kept had no marks" [1].', "verification": old, "stats": {},
    })
    conn = projects.open_project(p["id"])
    assert ask_mod.get_query(conn, qid)["verification"]["quotes_interviewer"] == 1
    conn.close()


def test_loading_retries_then_fits_a_smaller_context(monkeypatch):
    tries = []

    async def load(model, num_ctx):
        tries.append(num_ctx)
        if num_ctx > llm.SMALLER_CTX:
            raise llm.LLMError("no room", memory=True)

    async def no_sleep(seconds):
        return None

    monkeypatch.setattr(llm, "_load", load)
    monkeypatch.setattr(llm.asyncio, "sleep", no_sleep)
    asyncio.run(llm.ensure_loaded("big"))
    assert tries == [llm.NUM_CTX, llm.NUM_CTX, llm.SMALLER_CTX]
    assert llm.ctx_for("big") == llm.SMALLER_CTX and llm.ctx_for("other") == llm.NUM_CTX

    async def never(model, num_ctx):
        raise llm.LLMError("no room", memory=True)

    monkeypatch.setattr(llm, "_load", never)
    try:
        asyncio.run(llm.ensure_loaded("huge"))
    except llm.LLMError as exc:
        assert exc.memory
    else:
        raise AssertionError("expected a memory error")
    assert llm.is_memory_error("llama-server reported out-of-memory during startup")
    assert not llm.is_memory_error("model 'x' not found")


def test_passage_context_headers_are_cached_and_applied(tmp_path, monkeypatch):
    from backend.retrieval import headers

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "projects")
    monkeypatch.setattr(local_models, "encode_documents", lambda repo, texts, progress=None: np.vstack([_fake_vector(t) for t in texts]))
    calls = []

    async def fake_json(model, messages, schema, **kw):
        calls.append(messages[1]["content"])
        n = messages[1]["content"].count("\n\n[")
        return {"headers": [{"n": i, "header": f"Context sentence {i}."} for i in range(1, n + 1)]}

    monkeypatch.setattr(llm, "chat_json", fake_json)
    p = projects.create_project("Headers")
    conn = projects.open_project(p["id"])
    store.import_transcript(conn, projects.uploads_dir(p["id"]), "a.json", (FIXTURES / "synthetic_whisperx.json").read_bytes())
    index.JOBS[p["id"]] = {"state": "running"}
    index.build(p["id"], "fake/embedder")
    assert index.state(conn)["with_context"] == 0

    progress: dict = {}
    asyncio.run(headers._write(p["id"], "fake", progress))
    assert len(calls) == 1 and "transcript" in calls[0] and "INT:" in calls[0]
    assert progress["done"] == progress["total"] > 0

    index.build(p["id"], "fake/embedder")  # a rebuild reuses cached headers
    state = index.state(conn)
    assert state["with_context"] == state["passages"]
    asyncio.run(headers._write(p["id"], "fake", {}))
    assert len(calls) == 1  # nothing left to write
    conn.close()


def test_sweep_reads_each_interview_verifies_quotes_and_caches(tmp_path, monkeypatch):
    from backend.answer import sweep as sweep_mod

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "projects")
    reads = []

    async def fake_json(model, messages, schema, **kw):
        reads.append(messages[1]["content"][:20])
        if "I-01" in messages[1]["content"]:
            return {"relevant": True, "points": [
                {"speaker": "P1b", "summary": "Family wrote it without marks.", "quote": "people wrote it Wakan Tanka, without the marks", "turn": 3},
                {"speaker": "P1", "summary": "Invented.", "quote": "the elders forbade all writing of sacred words", "turn": 1},
            ]}
        return {"relevant": False, "points": []}

    async def fake_stream(model, messages, **kw):
        assert "Interviews with nothing on the question: I-02" in messages[1]["content"]
        yield {"text": 'In I-01, P1b says people "wrote it Wakan Tanka, without the marks" [1].'}
        yield {"done": True, "stats": {}}

    monkeypatch.setattr(llm, "chat_json", fake_json)
    monkeypatch.setattr(llm, "chat_stream", fake_stream)
    p = projects.create_project("Sweep")
    conn = projects.open_project(p["id"])
    for name in ("synthetic_whisperx.json", "synthetic_colon.txt"):
        store.import_transcript(conn, projects.uploads_dir(p["id"]), name, (FIXTURES / name).read_bytes())

    async def collect():
        return [e async for e in sweep_mod.sweep(p["id"], "How was the name written?", model="fake")]

    events = asyncio.run(collect())
    reading = [(e["stage"], e.get("done"), e.get("total")) for e in events if e["type"] == "status"]
    assert reading == [("load", None, None), ("read", 0, 2), ("read", 1, 2), ("load", None, None), ("answer", None, None)]
    findings = [e for e in events if e["type"] == "finding"]
    assert [(f["code"], f["relevant"], len(f["points"])) for f in findings] == [("I-01", True, 1), ("I-02", False, 0)]
    point = findings[0]["points"][0]
    assert point["pseudonym"] == "P1b" and "Wakan Tanka" in point["quote"]
    done = events[-1]
    assert done["type"] == "done" and done["verification"]["quotes_ok"] == 1
    saved = ask_mod.get_query(conn, done["query_id"])
    assert saved["mode"] == "sweep" and saved["plan"]["interviews"][0]["dropped"] == 1

    reads.clear()
    events = asyncio.run(collect())
    assert reads == [] and all(e["cached"] for e in events if e["type"] == "finding")
    conn.close()


def test_ask_streams_plan_sources_answer_and_saves(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "projects")
    monkeypatch.setattr(local_models, "encode_documents", lambda repo, texts, progress=None: np.vstack([_fake_vector(t) for t in texts]))
    monkeypatch.setattr(local_models, "encode_query", lambda repo, text: _fake_vector(text))
    monkeypatch.setattr(local_models, "rerank", lambda repo, q, docs: np.array([float(len(set(analyze(q)) & set(analyze(d)))) for d in docs]))

    async def fake_json(model, messages, schema, **kw):
        assert "Lakota" in messages[0]["content"]
        return {"queries": ["spelling of the name", "written form at school"], "question_type": "comparative"}

    async def fake_stream(model, messages, **kw):
        prompt = messages[1]["content"]
        assert "[1]" in prompt and "Question: How was the name spelled?" in prompt
        for chunk in ['P1b (I-01) says people wrote it ', '"Wakan Tanka, without the marks" [1].']:
            yield {"text": chunk}
        yield {"done": True, "stats": {"output_tokens": 20}}

    monkeypatch.setattr(llm, "chat_json", fake_json)
    monkeypatch.setattr(llm, "chat_stream", fake_stream)

    p = projects.create_project("Ask test")
    conn = projects.open_project(p["id"])
    store.import_transcript(conn, projects.uploads_dir(p["id"]), "a.json", (FIXTURES / "synthetic_whisperx.json").read_bytes())
    index.JOBS[p["id"]] = {"state": "running"}
    index.build(p["id"], "fake/embedder")

    async def collect():
        return [e async for e in ask_mod.ask(p["id"], "How was the name spelled?", model="fake", reranker="fake/reranker")]

    events = asyncio.run(collect())
    kinds = [e["type"] for e in events]
    assert kinds[0] == "status" and "plan" in kinds and "sources" in kinds and kinds[-1] == "done", kinds
    assert [e["stage"] for e in events if e["type"] == "status"] == ["load", "plan", "search", "answer"]
    sources = next(e for e in events if e["type"] == "sources")
    assert sources["passages"][0]["n"] == 1 and "Wakan Tanka" in sources["passages"][0]["text"]
    done = events[-1]
    assert done["verification"]["quotes_ok"] == 1 and done["verification"]["cited"] == [1]

    saved = ask_mod.get_query(conn, done["query_id"])
    assert saved["answer"].startswith("P1b (I-01)") and saved["plan"]["question_type"] == "comparative"
    assert json.dumps(saved["passages"])  # stored as a snapshot
    assert ask_mod.history(conn)[0]["question"] == "How was the name spelled?"
    conn.close()
