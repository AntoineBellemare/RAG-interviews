"""Client for the local Ollama runtime (localhost only)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator

import httpx

from .. import config


def _client(read_timeout: float | None = 30.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=config.OLLAMA_URL, timeout=httpx.Timeout(5.0, read=read_timeout))


async def status() -> dict:
    try:
        async with _client(5.0) as client:
            version = (await client.get("/api/version")).json().get("version")
            tags = (await client.get("/api/tags")).json()
            names = [m.get("name") for m in tags.get("models", [])]
            # Ollama can list a model whose files are gone from disk. /api/show fails for those.
            usable = await asyncio.gather(*(_usable(client, n) for n in names))
    except (httpx.HTTPError, ValueError):
        return {"running": False, "version": None, "url": config.OLLAMA_URL, "models": []}
    models = []
    for m, ok in zip(tags.get("models", []), usable):
        details = m.get("details") or {}
        models.append(
            {
                "name": m.get("name"),
                "size": m.get("size"),
                "usable": ok,
                "family": details.get("family"),
                "parameters": details.get("parameter_size"),
                "quantization": details.get("quantization_level"),
            }
        )
    models.sort(key=lambda m: m["name"] or "")
    return {"running": True, "version": version, "url": config.OLLAMA_URL, "models": models}


async def _usable(client: httpx.AsyncClient, name: str | None) -> bool:
    if not name:
        return False
    try:
        return (await client.post("/api/show", json={"model": name})).status_code == 200
    except httpx.HTTPError:
        return False


async def pull(name: str) -> AsyncIterator[dict]:
    """Stream download progress events: {status, total?, completed?} or {error}."""
    try:
        async with _client(None) as client:
            async with client.stream("POST", "/api/pull", json={"model": name, "stream": True}) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode(errors="replace")
                    yield {"error": _error_text(body) or f"HTTP {resp.status_code}"}
                    return
                async for line in resp.aiter_lines():
                    if line.strip():
                        event = json.loads(line)
                        yield event
                        if "error" in event:
                            return
    except httpx.HTTPError as exc:
        yield {"error": f"Ollama unreachable ({exc.__class__.__name__})"}


async def test_generate(name: str) -> dict:
    """Load the model the way questions do (with the retry and the smaller context window when
    memory is short), then time a short reply."""
    from ..answer import llm

    t0 = time.time()
    try:
        await llm.ensure_loaded(name)
    except llm.LLMError as exc:
        return {"ok": False, "error": str(exc)}
    load_s = time.time() - t0
    payload = {
        "model": name,
        "prompt": "Reply with one short sentence saying you are ready.",
        "stream": False,
        "think": False,
        "keep_alive": llm.KEEP_ALIVE,
        "options": {"num_predict": 64, "num_ctx": llm.ctx_for(name)},
    }
    try:
        async with _client(300.0) as client:
            resp = await client.post("/api/generate", json=payload)
            if resp.status_code == 400 and "think" in resp.text:  # models without a thinking mode
                payload.pop("think")
                resp = await client.post("/api/generate", json=payload)
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"Ollama unreachable ({exc.__class__.__name__})"}
    if resp.status_code != 200:
        text = _error_text(resp.text) or f"HTTP {resp.status_code}"
        return {"ok": False, "error": llm.memory_message(name) if llm.is_memory_error(text) else text}
    data = resp.json()
    eval_s = (data.get("eval_duration") or 0) / 1e9
    return {
        "ok": True,
        "reply": (data.get("response") or data.get("thinking") or "").strip()[:300],
        "load_s": round(max(load_s, (data.get("load_duration") or 0) / 1e9), 1),
        "tokens_per_s": round(data.get("eval_count", 0) / eval_s, 1) if eval_s else None,
        "context": llm.ctx_for(name),
    }


async def test_embed(name: str) -> dict:
    try:
        async with _client(300.0) as client:
            resp = await client.post("/api/embed", json={"model": name, "input": ["A short test sentence."]})
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"Ollama unreachable ({exc.__class__.__name__})"}
    if resp.status_code != 200:
        return {"ok": False, "error": _error_text(resp.text) or f"HTTP {resp.status_code}"}
    data = resp.json()
    vectors = data.get("embeddings") or []
    return {
        "ok": bool(vectors),
        "dimensions": len(vectors[0]) if vectors else None,
        "load_s": round((data.get("load_duration") or 0) / 1e9, 1),
        "error": None if vectors else "The model returned no embedding",
    }


def _error_text(body: str) -> str | None:
    try:
        return json.loads(body).get("error")
    except (ValueError, AttributeError):
        return body.strip()[:300] or None
