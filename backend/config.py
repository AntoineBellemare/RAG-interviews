"""Paths and network settings. Everything binds to the local machine by default."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("RAG_DATA_DIR", ROOT / "projects"))
FRONTEND_DIST = ROOT / "frontend" / "dist"

HOST = os.environ.get("RAG_HOST", "127.0.0.1")
PORT = int(os.environ.get("RAG_PORT", "8000"))
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
# One context size for every call: Ollama reloads the model whenever it changes.
NUM_CTX = int(os.environ.get("RAG_NUM_CTX", "32768"))
# Themes (model-proposed codes, codebook, heatmap) is still in testing and off by default.
# RAG_THEMES=1 turns it on.
THEMES = os.environ.get("RAG_THEMES", "").strip().lower() in ("1", "true", "yes", "on")
