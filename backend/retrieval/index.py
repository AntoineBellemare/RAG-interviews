"""Build a project's search index in the background and keep it cached in memory."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import numpy as np

from .. import db, projects
from ..runtime import local_models
from . import lexicon
from .bm25 import BM25
from .passages import build_passages, index_text

JOBS: dict[str, dict] = {}
_cache: dict[str, "ProjectIndex"] = {}
_cache_lock = threading.Lock()


@dataclass
class ProjectIndex:
    built_at: str
    embedder: str | None
    ids: np.ndarray          # passage ids, in index order
    interview_ids: np.ndarray
    roles: np.ndarray
    texts: list[str]         # text given to BM25, embedder and reranker
    bm25: BM25
    vectors: np.ndarray | None

    @property
    def size(self) -> int:
        return len(self.ids)


def state(conn) -> dict:
    return {
        "built_at": db.get_meta(conn, "index_built_at"),
        "embedder": db.get_meta(conn, "index_embedder"),
        "passages": int(db.get_meta(conn, "index_passages", "0") or 0),
        "with_context": conn.execute("SELECT COUNT(*) FROM passages WHERE header IS NOT NULL").fetchone()[0],
        "stale": db.get_meta(conn, "index_stale", "1") == "1",
    }


def job(project_id: str) -> dict | None:
    return JOBS.get(project_id)


def start(project_id: str, embedder: str) -> dict:
    current = JOBS.get(project_id)
    if current and current["state"] == "running":
        return current
    JOBS[project_id] = {"state": "running", "step": "Starting", "done": 0, "total": 0, "error": None, "started": time.time()}
    threading.Thread(target=build, args=(project_id, embedder), daemon=True).start()
    return JOBS[project_id]


def build(project_id: str, embedder: str) -> None:
    progress = JOBS.setdefault(project_id, {"state": "running", "error": None})
    conn = projects.open_project(project_id)
    try:
        progress.update(step="Building passages", done=0, total=0)
        rows = []
        for (interview_id,) in conn.execute("SELECT id FROM interviews ORDER BY number").fetchall():
            roles = dict(conn.execute("SELECT label, role FROM speakers WHERE interview_id = ?", (interview_id,)).fetchall())
            turns = [
                dict(t)
                for t in conn.execute(
                    "SELECT id, speaker_label, start_s, end_s, text FROM turns WHERE interview_id = ? ORDER BY idx",
                    (interview_id,),
                )
            ]
            rows.extend(p.row(interview_id) for p in build_passages(turns, roles))
        with conn:
            conn.execute("DELETE FROM passages")
            conn.executemany(
                """INSERT INTO passages (interview_id, speaker_label, role, turn_first, turn_last, start_s, end_s,
                                         question, text, words)
                   VALUES (:interview_id, :speaker_label, :role, :turn_first, :turn_last, :start_s, :end_s,
                           :question, :text, :words)""",
                rows,
            )

        progress.update(step="Matching lexicon terms")
        lexicon.compute_hits(conn)
        from .headers import apply_cached  # local import: headers imports this module

        apply_cached(conn)

        passages = conn.execute("SELECT id, question, text, header FROM passages ORDER BY id").fetchall()
        texts = [index_text(p["question"], p["text"], p["header"]) for p in passages]
        progress.update(step="Embedding passages", done=0, total=len(texts))
        vectors = local_models.encode_documents(
            embedder, texts, progress=lambda done, total: progress.update(done=done, total=total)
        )
        with conn:
            conn.execute("DELETE FROM passage_vectors")
            conn.executemany(
                "INSERT INTO passage_vectors (passage_id, model, vector) VALUES (?, ?, ?)",
                [(p["id"], embedder, v.astype(np.float16).tobytes()) for p, v in zip(passages, vectors)],
            )
            db.set_meta(conn, "index_built_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
            db.set_meta(conn, "index_embedder", embedder)
            db.set_meta(conn, "index_passages", str(len(passages)))
            db.set_meta(conn, "index_stale", "0")
        with _cache_lock:
            _cache.pop(project_id, None)
        progress.update(state="done", step="Done", done=len(texts), total=len(texts))
    except Exception as exc:  # surface any failure in the interface
        progress.update(state="error", error=f"{exc.__class__.__name__}: {exc}")
    finally:
        conn.close()


def load(project_id: str, conn) -> ProjectIndex:
    built_at = db.get_meta(conn, "index_built_at") or ""
    with _cache_lock:
        cached = _cache.get(project_id)
        if cached and cached.built_at == built_at:
            return cached
    rows = conn.execute("SELECT id, interview_id, role, question, text, header FROM passages ORDER BY id").fetchall()
    texts = [index_text(r["question"], r["text"], r["header"]) for r in rows]
    embedder = db.get_meta(conn, "index_embedder")
    vectors = None
    if embedder and rows:
        blobs = dict(
            conn.execute("SELECT passage_id, vector FROM passage_vectors WHERE model = ?", (embedder,)).fetchall()
        )
        if len(blobs) == len(rows):
            vectors = np.vstack([np.frombuffer(blobs[r["id"]], dtype=np.float16) for r in rows]).astype(np.float32)
    index = ProjectIndex(
        built_at=built_at,
        embedder=embedder,
        ids=np.array([r["id"] for r in rows], dtype=np.int64),
        interview_ids=np.array([r["interview_id"] for r in rows], dtype=np.int64),
        roles=np.array([r["role"] for r in rows], dtype=object),
        texts=texts,
        bm25=BM25(texts),
        vectors=vectors,
    )
    with _cache_lock:
        _cache[project_id] = index
    return index
