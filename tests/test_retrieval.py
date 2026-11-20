from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pytest

from backend import config, db, projects
from backend.ingest import store
from backend.retrieval import index, lexicon, search
from backend.retrieval.bm25 import BM25, analyze
from backend.retrieval.fold import fold, is_lakota_word, key, tokens
from backend.retrieval.passages import build_passages, split_sentences
from backend.runtime import local_models

FIXTURES = Path(__file__).parent / "fixtures"


def test_fold_and_key_lakota_spellings():
    assert fold("Wakȟáŋ Tȟáŋka") == "wakhan thanka"
    assert key(fold("Wakȟáŋ Tȟáŋka")) == key(fold("Wakan Tanka")) == "wakan tanka"
    assert fold("mitákuye oyás'iŋ") == fold("Mitákuye Oyásʼiŋ") == "mitakuye oyasin"
    assert key(fold("čhaŋnúŋpa")) == key(fold("chanunpa")) == key(fold("canunpa")) == "canunpa"
    assert tokens("Thank you, Wakȟáŋ Tȟáŋka!") == ["thank", "you", "wakhan", "thanka"]


def test_lakota_word_detection():
    assert is_lakota_word("Wakȟáŋ") and is_lakota_word("oyás'iŋ") and is_lakota_word("k'eya")
    assert not any(is_lakota_word(w) for w in ["It's", "don't", "you're", "they'll", "I'm", "we've", "she'd", "wakan", "ȟ"])


def test_spelling_bridges_only_around_lakota_words():
    bm = BM25(["She said Wakȟáŋ Tȟáŋka in prayers.", "We planted a tree near three houses."])
    assert bm.spelling_bridges("What about Wakan Tanka?") == {"Wakan": ["wakhan"], "Tanka": ["thanka"]}
    assert bm.spelling_bridges("the three trees") == {}


def _turns(*items):
    return [
        {"id": i + 1, "speaker_label": spk, "start_s": float(i * 10), "end_s": float(i * 10 + 9), "text": text}
        for i, (spk, text) in enumerate(items)
    ]


def test_passages_link_questions_and_skip_backchannels():
    turns = _turns(
        ("INT", "Which words did you hear at home as a child?"),
        ("P1", "My grandmother used Lakota words for the family."),
        ("INT", "Mm-hmm."),
        ("P1", "She also used them for the seasons."),
        ("P2", "In my house it was mostly English."),
        ("INT", "Thank you. Now I would like to ask you both about how these words were written down at school?"),
        ("P1", "We wrote them without the marks."),
    )
    roles = {"INT": "interviewer", "P1": "participant", "P2": "participant"}
    passages = build_passages(turns, roles)
    answers = [p for p in passages if p.role == "participant"]
    assert [p.speaker_label for p in answers] == ["P1", "P2", "P1"]
    assert answers[0].text == "My grandmother used Lakota words for the family. She also used them for the seasons."
    assert (answers[0].sentences[0].turn_id, answers[0].sentences[-1].turn_id) == (2, 4)
    assert answers[0].question == answers[1].question == "Which words did you hear at home as a child?"
    assert answers[2].question.startswith("Thank you. Now I would like")
    # The long interviewer turn is searchable as its own passage.
    assert [p.role for p in passages].count("interviewer") == 1


def test_participant_backchannel_keeps_the_question_whole():
    turns = _turns(
        ("INT", "I would like to hear about the words your family used for the sacred pipe,"),
        ("P1", "Mm-hmm."),
        ("INT", "and where did you first hear them?"),
        ("P1", "From my grandmother, at home."),
        ("INT", "Did she speak Lakota?"),
        ("P1", "Yes."),
        ("INT", "And your grandfather? Did he speak it as well?"),
        ("P1", "He did, mostly at ceremonies."),
    )
    passages = build_passages(turns, {"INT": "interviewer", "P1": "participant"})
    answers = [p for p in passages if p.role == "participant"]
    assert [p.text for p in answers] == ["From my grandmother, at home.", "Yes.", "He did, mostly at ceremonies."]
    assert answers[0].question == (
        "I would like to hear about the words your family used for the sacred pipe, and where did you first hear them?"
    )
    # A short reply right after a question is an answer, and stays.
    assert answers[1].question == "Did she speak Lakota?"
    interviewer = [p for p in passages if p.role == "interviewer"]
    assert len(interviewer) == 1 and interviewer[0].text == answers[0].question


def test_long_answers_split_with_overlap():
    sentence = "This sentence has exactly eight words in it."
    turns = _turns(("P1", " ".join([sentence] * 120)))
    passages = build_passages(turns, {"P1": "participant"})
    assert len(passages) >= 3
    assert all(p.words <= 420 for p in passages)
    assert passages[0].sentences[-1].text == passages[1].sentences[0].text


def test_split_sentences():
    assert split_sentences("One. Two? Three! four") == ["One.", "Two?", "Three! four"]


def test_bm25_prefers_matching_documents():
    bm = BM25(["the eagle feather in ceremony", "colours of the four directions", "eagle eagle eagle"])
    scores = bm.scores(analyze("eagle feathers"))
    assert scores.argmax() == 0  # feather matches through stemming
    assert scores[1] == 0


# Project-level tests with stand-in models ---------------------------------------


def _fake_vector(text: str) -> np.ndarray:
    vec = np.zeros(64, dtype=np.float32)
    for tok in analyze(text):
        vec[int(hashlib.md5(tok.encode()).hexdigest(), 16) % 64] += 1
    norm = np.linalg.norm(vec)
    return vec / norm if norm else vec


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "projects")
    monkeypatch.setattr(local_models, "encode_documents", lambda repo, texts, progress=None: np.vstack([_fake_vector(t) for t in texts]))
    monkeypatch.setattr(local_models, "encode_query", lambda repo, text: _fake_vector(text))
    monkeypatch.setattr(local_models, "rerank", lambda repo, q, docs: np.array([float(len(set(analyze(q)) & set(analyze(d)))) for d in docs]))
    p = projects.create_project("Test")
    conn = projects.open_project(p["id"])
    uploads = projects.uploads_dir(p["id"])
    for name in ("synthetic_whisperx.json", "synthetic_colon.txt"):
        store.import_transcript(conn, uploads, name, (FIXTURES / name).read_bytes())
    yield p["id"], conn
    conn.close()


def test_index_build_and_search(project):
    pid, conn = project
    assert index.state(conn)["stale"] is True
    index.JOBS[pid] = {"state": "running"}
    index.build(pid, "fake/embedder")
    assert index.JOBS[pid]["state"] == "done", index.JOBS[pid]
    state = index.state(conn)
    assert state["stale"] is False and state["passages"] > 0

    out = search.search(conn, pid, "How did the spelling change?", reranker="fake/reranker")
    assert out["results"], out
    top = out["results"][0]
    assert "spelling changed" in top["text"]
    assert top["pseudonym"] == "P1b" and top["code"] == "I-01"
    assert top["ranks"]["bm25"] is not None
    assert any(top["text"][a:b].lower().startswith("spelling") for a, b in top["highlights"])
    assert {c["code"] for c in out["coverage"]} == {"I-01", "I-02"}

    # Interviewer turns stay out unless asked for.
    assert all(r["role"] != "interviewer" for r in out["results"])
    only_second = search.search(conn, pid, "spelling", interview_ids=[2], reranker=None, use_rerank=False)
    assert all(r["code"] == "I-02" for r in only_second["results"])

    # A speaker change marks the index stale.
    detail = store.get_interview(conn, 1)
    store.reassign_turn(conn, 1, detail["turns"][1]["id"], "SPEAKER_02")
    assert index.state(conn)["stale"] is True


def test_lexicon_hits_expansion_and_variants(project):
    pid, conn = project
    index.JOBS[pid] = {"state": "running"}
    index.build(pid, "fake/embedder")

    lexicon.save_entry(conn, {"canonical": "Wakȟáŋ Tȟáŋka", "variants": ["wakan tanka", "Wakantanka"], "gloss": "Great Spirit; Great Mystery"})
    entries = lexicon.list_entries(conn)
    assert entries[0]["variants"] == ["wakan tanka", "Wakantanka"]  # typed spellings are kept for display
    assert entries[0]["hits"] == 2
    assert sorted(s for s, _ in entries[0]["seen"]) == ["Wakan Tanka", "Wakȟáŋ Tȟáŋka"]
    counts = lexicon.term_counts(conn, entries[0]["id"])
    assert dict(counts["surfaces"]) == {"Wakȟáŋ Tȟáŋka": 1, "Wakan Tanka": 1}

    assert [e["canonical"] for e in lexicon.expand_query(entries, "What do people say about the Great Spirit?")] == ["Wakȟáŋ Tȟáŋka"]
    out = search.search(conn, pid, "What do people say about the Great Spirit?", reranker=None, use_rerank=False)
    assert out["expansions"] and any("Wakan Tanka" in r["text"] or "Wakȟáŋ" in r["text"] for r in out["results"][:2])

    variants = lexicon.find_variants(conn, "mitakuye oyasin")
    assert any(v["exact"] and "mitákuye oyás'iŋ" in v["surfaces"] for v in variants)
    cands = lexicon.candidates(conn)
    assert all(c["folded"] not in ("wakan", "tanka") for c in cands)

    with pytest.raises(ValueError, match="already"):
        lexicon.save_entry(conn, {"canonical": "Wakȟáŋ Tȟáŋka"})

    kwic = lexicon.concordance(conn, entry_id=entries[0]["id"], width=3)
    assert kwic["total"] == 2
    assert {l["match"] for l in kwic["lines"]} == {"Wakȟáŋ Tȟáŋka", "Wakan Tanka"}
    assert any(l["left"] == "wrote it" or l["left"].endswith("people wrote it") for l in kwic["lines"])
    assert lexicon.concordance(conn, term="spelling")["total"] == 1

    # A short word keeps its own spelling: tȟó (blue, green) must not count the English "to" or "too".
    lexicon.save_entry(conn, {"canonical": "tȟó", "gloss": "blue; green"})
    tho = next(e for e in lexicon.list_entries(conn) if e["canonical"] == "tȟó")
    assert tho["hits"] == 0
    assert all(e["canonical"] != "tȟó" for e in lexicon.expand_query(lexicon.list_entries(conn), "How to say it, too?"))
    assert [e["canonical"] for e in lexicon.expand_query(lexicon.list_entries(conn), "What does tȟó mean?")] == ["tȟó"]
