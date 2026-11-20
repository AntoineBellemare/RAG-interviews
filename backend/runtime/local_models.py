"""Embedding and reranking models that run inside the app (sentence-transformers).

Models load from the local Hugging Face cache only. A download happens when the user
asks for one in Settings, never during indexing or search.
"""

from __future__ import annotations

import fnmatch
import os
import threading
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

import numpy as np
from huggingface_hub import snapshot_download
from huggingface_hub.constants import HF_HUB_CACHE

EMBEDDERS = [
    "Qwen/Qwen3-Embedding-0.6B",
    "BAAI/bge-large-en-v1.5",
    "sentence-transformers/all-mpnet-base-v2",
]
RERANKERS = [
    "BAAI/bge-reranker-v2-m3",
    "BAAI/bge-reranker-base",
    "cross-encoder/ms-marco-MiniLM-L6-v2",
]
ALLOW = ["*.json", "*.safetensors", "*.txt", "*.model", "*.py"]
QUERY_TASK = "Given a question about interview transcripts, retrieve passages in which a participant answers it"


class ModelMissing(LookupError):
    """The model is not in the local cache."""


_lock = threading.Lock()
_loaded: dict[tuple[str, str], object] = {}
_downloads: dict[str, dict] = {}


def device() -> str:
    import torch

    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def _cached_snapshot(repo: str) -> Path | None:
    """Snapshot folder read straight from the cache layout (refs/main, else the newest snapshot)."""
    base = Path(HF_HUB_CACHE) / f"models--{repo.replace('/', '--')}"
    ref = base / "refs" / "main"
    if ref.exists():
        path = base / "snapshots" / ref.read_text().strip()
        if path.exists():
            return path
    snapshots = sorted((base / "snapshots").glob("*"), key=lambda p: p.stat().st_mtime) if base.exists() else []
    return snapshots[-1] if snapshots else None


def local_path(repo: str) -> Path | None:
    """Snapshot folder of a cached model that contains a config and weights, or None."""
    try:
        path: Path | None = Path(snapshot_download(repo, local_files_only=True, allow_patterns=ALLOW))
    except Exception:  # absent, or an incomplete snapshot (optional files missing) that still loads
        path = _cached_snapshot(repo)
    if path is None or not (path / "config.json").exists():
        return None
    if any(path.rglob("*.safetensors")) or any(path.rglob("*.bin")):
        return path
    return None


def size_bytes(path: Path) -> int:
    total = 0
    for f in path.rglob("*"):
        try:
            total += f.resolve().stat().st_size if f.is_file() else 0
        except OSError:
            pass
    return total


def _model_kwargs() -> dict:
    if device() == "cuda":
        import torch

        return {"model_kwargs": {"dtype": torch.float16}}
    return {}


def _load(kind: str, repo: str):
    key = (kind, repo)
    with _lock:
        if key not in _loaded:
            path = local_path(repo)
            if path is None:
                raise ModelMissing(f"{repo} is not downloaded yet. Open Setup in the app to download it.")
            from sentence_transformers import CrossEncoder, SentenceTransformer

            cls = SentenceTransformer if kind == "embed" else CrossEncoder
            _loaded[key] = cls(str(path), device=device(), **_model_kwargs())
        return _loaded[key]


def warm(embedder: str, reranker: str) -> None:
    """Load the search models ahead of the first question. Missing models are skipped."""
    for kind, repo in (("embed", embedder), ("rerank", reranker)):
        try:
            _load(kind, repo)
        except Exception:  # a missing or broken model shows up in Settings and in search warnings
            pass


def release() -> None:
    """Free GPU memory held by loaded models (before a large generator loads)."""
    with _lock:
        _loaded.clear()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


def _query_prompt(repo: str) -> str | None:
    name = repo.lower()
    if "qwen3-embedding" in name:
        return f"Instruct: {QUERY_TASK}\nQuery: "
    if "bge-" in name and "-en" in name:
        return "Represent this sentence for searching relevant passages: "
    if "embeddinggemma" in name:
        return "task: search result | query: "
    return None


def _document_prompt(repo: str) -> str | None:
    return "title: none | text: " if "embeddinggemma" in repo.lower() else None


def encode_documents(repo: str, texts: list[str], progress=None, batch: int = 64) -> np.ndarray:
    model = _load("embed", repo)
    prompt = _document_prompt(repo)
    out = []
    for start in range(0, len(texts), batch):
        out.append(
            model.encode(texts[start : start + batch], prompt=prompt, normalize_embeddings=True, convert_to_numpy=True)
        )
        if progress:
            progress(min(start + batch, len(texts)), len(texts))
    return np.vstack(out).astype(np.float32) if out else np.zeros((0, 0), dtype=np.float32)


def encode_query(repo: str, text: str) -> np.ndarray:
    model = _load("embed", repo)
    vec = model.encode([text], prompt=_query_prompt(repo), normalize_embeddings=True, convert_to_numpy=True)
    return vec[0].astype(np.float32)


def rerank(repo: str, query: str, docs: list[str]) -> np.ndarray:
    if not docs:
        return np.zeros(0, dtype=np.float32)
    model = _load("rerank", repo)
    scores = model.predict([(query, d) for d in docs], batch_size=16, convert_to_numpy=True, show_progress_bar=False)
    return np.asarray(scores, dtype=np.float32).reshape(-1)


# Catalog, downloads and tests ------------------------------------------------------


def catalog(extra: list[str] = ()) -> dict:
    def describe(repo: str) -> dict:
        path = local_path(repo)
        state = _downloads.get(repo, {})
        running = state.get("state") == "running"
        return {
            "repo": repo,
            "installed": path is not None,
            "size": size_bytes(path) if path else None,
            "download": state.get("state"),
            "error": state.get("error"),
            # Progress of a running download: bytes fetched so far and the total, when known.
            "downloaded": max(0, cached_bytes(repo) - state.get("base", 0)) if running else None,
            "download_total": state.get("total") if running else None,
        }

    embedders = list(dict.fromkeys([*EMBEDDERS, *[e for e in extra if e not in RERANKERS]]))
    return {
        "device": device(),
        "embedders": [describe(r) for r in embedders],
        "rerankers": [describe(r) for r in RERANKERS],
    }


def remote_size(repo: str) -> int | None:
    """Bytes the download fetches, from the Hugging Face model card, or None offline."""
    try:
        from huggingface_hub import HfApi

        info = HfApi().model_info(repo, files_metadata=True)
    except Exception:  # offline or unknown model: the size stays unknown
        return None
    return sum(s.size or 0 for s in info.siblings or [] if any(fnmatch.fnmatch(s.rfilename, p) for p in ALLOW))


def cached_bytes(repo: str) -> int:
    """Bytes in the cache folder of a model, partial downloads included."""
    base = Path(HF_HUB_CACHE) / f"models--{repo.replace('/', '--')}" / "blobs"
    total = 0
    for f in base.glob("*") if base.exists() else []:
        try:
            total += f.stat().st_size
        except OSError:
            pass
    return total


def start_download(repo: str) -> dict:
    current = _downloads.get(repo)
    if current and current["state"] == "running":
        return current
    state = {"state": "running", "error": None, "started": time.time(), "total": None, "base": cached_bytes(repo)}
    _downloads[repo] = state

    def run() -> None:
        try:
            state["total"] = remote_size(repo)
            snapshot_download(repo, allow_patterns=ALLOW)
            state["state"] = "done"
        except Exception as exc:  # network and hub errors come in many types
            state.update(state="error", error=f"{exc.__class__.__name__}: {str(exc)[:240]}")

    threading.Thread(target=run, daemon=True).start()
    return state


def test(repo: str, role: str) -> dict:
    try:
        t0 = time.time()
        _load("embed" if role == "embedder" else "rerank", repo)
        load_s = time.time() - t0
        docs = [f"Passage {i}. My grandmother used Lakota words for the family and the seasons." for i in range(64)]
        t0 = time.time()
        if role == "embedder":
            dims = encode_documents(repo, docs).shape[1]
            rate = len(docs) / (time.time() - t0)
            return {"ok": True, "load_s": round(load_s, 1), "per_second": round(rate), "dimensions": int(dims), "device": device()}
        rerank(repo, "Which words did the grandmother use?", docs)
        rate = len(docs) / (time.time() - t0)
        return {"ok": True, "load_s": round(load_s, 1), "per_second": round(rate), "device": device()}
    except Exception as exc:  # report any loading failure to the user
        return {"ok": False, "error": f"{exc.__class__.__name__}: {str(exc)[:300]}"}
