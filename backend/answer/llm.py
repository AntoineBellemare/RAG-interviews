"""Calls to the answer model served by Ollama on this computer.

Loading the model is a step of its own (ensure_loaded), so the interface can show it.
When the model does not fit in the memory free at that moment, loading retries once,
then tries a smaller context window, and otherwise reports the free memory.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator

import httpx

from .. import config

NUM_CTX = config.NUM_CTX
SMALLER_CTX = 16_384
KEEP_ALIVE = "30m"
LOW_DISK_GB = 20  # below this, the page file on the system drive cannot grow to back large models
MEMORY_MARKERS = (
    "out of memory", "out-of-memory", "failed to allocate", "unable to allocate", "requires more system memory",
    "cudamalloc failed", "insufficient memory", "not enough memory", "alloc_buffer", "bad_alloc",
)
# Ollama's model server stopped while answering. Ollama starts a new one on the next request.
CRASH_MARKERS = ("bad_alloc", "runner process has terminated", "error was encountered while running the model")
CRASH_PAUSE_S = 3

_fitted: dict[str, int] = {}  # model -> context window that fitted after a memory error


class LLMError(RuntimeError):
    def __init__(self, message: str, *, memory: bool = False, crashed: bool = False) -> None:
        super().__init__(message)
        self.memory = memory
        self.crashed = crashed


def ctx_for(model: str) -> int:
    """Context window used for this model: the configured one, or the smaller one that fitted."""
    return _fitted.get(model, NUM_CTX)


def is_memory_error(message: str) -> bool:
    lower = message.lower()
    return any(marker in lower for marker in MEMORY_MARKERS)


def _gb(mb: float | None) -> str:
    return f"{mb / 1024:.1f} GB" if mb is not None else "an unknown amount"


def memory_message(model: str) -> str:
    from ..runtime import hardware

    free = hardware.free_memory_mb()
    size = None
    try:
        tags = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=5).json().get("models", [])
        size = next((m.get("size") for m in tags if m.get("name") == model or m.get("model") == model), None)
    except (httpx.HTTPError, ValueError):
        pass
    needs = f"needs about {size / 1e9:.0f} GB" if size else "needs more memory than is free"
    gpu = f"the GPU has {_gb(free['gpu'])} free and " if free["gpu"] is not None else ""
    message = (
        f"The answer model {model} did not fit in memory. It {needs}, and right now {gpu}"
        f"the computer has {_gb(free['ram'])} of free memory. Close other programs and try again, "
        "or choose a smaller answer model in Settings."
    )
    disk = hardware.system_disk_free_gb()
    if disk is not None and disk < LOW_DISK_GB:
        message += (
            f" The system drive has only {disk:.1f} GB free, so the computer cannot extend its memory onto disk"
            f" (the page file). Freeing {LOW_DISK_GB} GB or more there also helps."
        )
    return message


def is_crash(message: str) -> bool:
    lower = message.lower()
    return any(marker in lower for marker in CRASH_MARKERS)


def _error(model: str, status: int, body: str) -> LLMError:
    try:
        message = json.loads(body).get("error") or body
    except ValueError:
        message = body
    crashed = is_crash(message)
    if is_memory_error(message):
        return LLMError(memory_message(model), memory=True, crashed=crashed)
    if crashed:
        return LLMError(
            f"The answer model {model} stopped while working. Close other programs, restart Ollama, then try again.",
            crashed=True,
        )
    if "not found" in message or "pull" in message:
        message += ". Open Setup in the app to download the answer model."
    return LLMError(message.strip()[:400] or f"Ollama returned HTTP {status}")


def _unreachable(exc: Exception) -> LLMError:
    if isinstance(exc, httpx.ReadTimeout):
        return LLMError(
            "The answer model stopped replying. This happens when the computer runs short of memory. "
            "Close other programs, restart Ollama, then try again. Finished work is kept.",
            crashed=True,
        )
    return LLMError(f"Ollama unreachable ({exc.__class__.__name__}). Start Ollama and try again.")


# Loading -------------------------------------------------------------------------------


async def loaded_ctx(model: str) -> int | None:
    """Context window of the model as Ollama holds it in memory, or None when it is not loaded."""
    try:
        async with httpx.AsyncClient(base_url=config.OLLAMA_URL, timeout=5) as client:
            models = (await client.get("/api/ps")).json().get("models") or []
    except (httpx.HTTPError, ValueError):
        return None
    for m in models:
        if model in (m.get("name"), m.get("model")):
            return int(m.get("context_length") or 0)
    return None


async def is_ready(model: str) -> bool:
    return await loaded_ctx(model) == ctx_for(model)


async def _load(model: str, num_ctx: int) -> None:
    payload = {"model": model, "prompt": "", "keep_alive": KEEP_ALIVE, "options": {"num_ctx": num_ctx}}
    try:
        async with httpx.AsyncClient(base_url=config.OLLAMA_URL, timeout=httpx.Timeout(10.0, read=900.0)) as client:
            resp = await client.post("/api/generate", json=payload)
    except httpx.HTTPError as exc:
        raise _unreachable(exc) from exc
    if resp.status_code != 200:
        raise _error(model, resp.status_code, resp.text)


async def ensure_loaded(model: str) -> None:
    """Load the model with the app's context window. A memory error gets a second try after
    a pause, then a try with a smaller window, which later calls keep using."""
    if await is_ready(model):
        return
    attempts = [ctx_for(model), ctx_for(model)]
    if ctx_for(model) > SMALLER_CTX:
        attempts.append(SMALLER_CTX)
    last: LLMError | None = None
    for i, num_ctx in enumerate(attempts):
        if i:
            await asyncio.sleep(3)  # the failed runner releases its memory
        try:
            await _load(model, num_ctx)
        except LLMError as exc:
            if not exc.memory:
                raise
            last = exc
            continue
        if num_ctx != NUM_CTX:
            _fitted[model] = num_ctx
        return
    assert last is not None
    raise last


# Background loading for the Ask page ---------------------------------------------------

LOADING: dict = {"model": None, "state": "idle", "error": None, "started": None}


async def _preload(model: str) -> None:
    try:
        await ensure_loaded(model)
        LOADING.update(state="ready", error=None)
    except LLMError as exc:
        LOADING.update(state="error", error=str(exc))


async def preload(model: str) -> dict:
    """Start loading the model in the background unless it is loaded or loading."""
    if LOADING["model"] == model and LOADING["state"] == "loading":
        return await load_state(model)
    if await is_ready(model):
        LOADING.update(model=model, state="ready", error=None)
        return await load_state(model)
    LOADING.update(model=model, state="loading", error=None, started=time.time())
    asyncio.get_running_loop().create_task(_preload(model))
    return await load_state(model)


async def load_state(model: str) -> dict:
    if LOADING["model"] == model and LOADING["state"] in ("loading", "error"):
        state = LOADING["state"]
    else:
        state = "ready" if await is_ready(model) else "idle"
    return {
        "model": model,
        "state": state,
        "error": LOADING["error"] if state == "error" else None,
        "elapsed": round(time.time() - LOADING["started"], 1) if state == "loading" and LOADING["started"] else None,
        "context": ctx_for(model),
    }


# Chat ------------------------------------------------------------------------------------


def _payload(model: str, messages: list[dict], *, stream: bool, schema: dict | None, temperature: float, num_ctx: int) -> dict:
    payload = {
        "model": model,
        "messages": messages,
        "stream": stream,
        "think": False,
        "keep_alive": KEEP_ALIVE,
        "options": {"temperature": temperature, "num_ctx": num_ctx},
    }
    if schema is not None:
        payload["format"] = schema
    return payload


async def chat_json(model: str, messages: list[dict], schema: dict, *, num_ctx: int | None = None, timeout: float = 600) -> dict:
    """One structured reply, constrained by a JSON schema. When Ollama's model server stops
    while answering, the request is sent once more to the fresh server Ollama starts."""
    payload = _payload(model, messages, stream=False, schema=schema, temperature=0.0, num_ctx=num_ctx or ctx_for(model))
    for attempt in (1, 2):
        try:
            async with httpx.AsyncClient(base_url=config.OLLAMA_URL, timeout=httpx.Timeout(10.0, read=timeout)) as client:
                resp = await client.post("/api/chat", json=payload)
                if resp.status_code == 400 and "think" in resp.text:  # models without a thinking mode
                    payload.pop("think")
                    resp = await client.post("/api/chat", json=payload)
        except httpx.HTTPError as exc:
            raise _unreachable(exc) from exc
        if resp.status_code == 200:
            break
        if attempt == 1 and is_crash(resp.text):
            await asyncio.sleep(CRASH_PAUSE_S)
            continue
        raise _error(model, resp.status_code, resp.text)
    content = resp.json().get("message", {}).get("content", "")
    try:
        return json.loads(content)
    except ValueError as exc:
        raise LLMError(f"The model returned malformed JSON: {content[:200]}") from exc


async def chat_stream(model: str, messages: list[dict], *, temperature: float = 0.2, num_ctx: int | None = None) -> AsyncIterator[dict]:
    """Stream text: yields {"text": chunk} events, then {"done": True, "stats": {...}}."""
    payload = _payload(model, messages, stream=True, schema=None, temperature=temperature, num_ctx=num_ctx or ctx_for(model))
    try:
        async with httpx.AsyncClient(base_url=config.OLLAMA_URL, timeout=httpx.Timeout(10.0, read=600.0)) as client:
            probe = await client.post("/api/show", json={"model": model})
            if probe.status_code == 200 and "thinking" not in (probe.json().get("capabilities") or []):
                payload.pop("think")  # models without a thinking mode reject the field
            for attempt in (1, 2):
                async with client.stream("POST", "/api/chat", json=payload) as resp:
                    if resp.status_code != 200:
                        body = (await resp.aread()).decode(errors="replace")
                        if attempt == 1 and is_crash(body):  # nothing streamed yet, so a fresh server can start over
                            await asyncio.sleep(CRASH_PAUSE_S)
                            continue
                        raise _error(model, resp.status_code, body)
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        event = json.loads(line)
                        if "error" in event:
                            raise _error(model, 500, json.dumps({"error": event["error"]}))
                        chunk = event.get("message", {}).get("content", "")
                        if chunk:
                            yield {"text": chunk}
                        if event.get("done"):
                            eval_s = (event.get("eval_duration") or 0) / 1e9
                            yield {
                                "done": True,
                                "stats": {
                                    "prompt_tokens": event.get("prompt_eval_count"),
                                    "output_tokens": event.get("eval_count"),
                                    "tokens_per_s": round(event.get("eval_count", 0) / eval_s, 1) if eval_s else None,
                                    "load_s": round((event.get("load_duration") or 0) / 1e9, 1),
                                },
                            }
                    return
    except httpx.HTTPError as exc:
        raise _unreachable(exc) from exc
