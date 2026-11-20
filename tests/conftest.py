from __future__ import annotations

import pytest

from backend.answer import llm


@pytest.fixture(autouse=True)
def no_ollama_loading(monkeypatch):
    """Tests stub the chat calls. Loading the answer model never reaches Ollama."""

    async def not_loaded(model):
        return None

    async def load(model, num_ctx):
        return None

    monkeypatch.setattr(llm, "loaded_ctx", not_loaded)
    monkeypatch.setattr(llm, "_load", load)
    monkeypatch.setattr(llm, "_fitted", {})
