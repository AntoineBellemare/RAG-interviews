"""How the app copes when Ollama's model server stops, when the GPU stops answering, and when
Ollama lists a model whose files are gone."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from backend import config
from backend.answer import llm
from backend.runtime import hardware, ollama

CRASH = {
    "error": "an error was encountered while running the model: error: task id = 591, error: got exception: "
    "std::bad_alloc\nGGML_ASSERT(batch.slot_batched || batch.size() == 0) failed"
}


def mock_ollama(monkeypatch, handler) -> list[str]:
    """Route every Ollama request to `handler`. Returns the request paths, in order."""
    paths: list[str] = []
    real = httpx.AsyncClient

    def record(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return handler(request, paths)

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(record)
        return real(*args, **kwargs)

    async def no_sleep(seconds):
        return None

    monkeypatch.setattr(httpx, "AsyncClient", client)
    monkeypatch.setattr(llm.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(llm, "memory_message", lambda model: f"The answer model {model} did not fit in memory.")
    return paths


# The model server stops while answering -------------------------------------------------------


def test_a_crashed_model_server_gets_one_more_request(monkeypatch):
    def handler(request, paths):
        if len(paths) == 1:
            return httpx.Response(500, json=CRASH)
        return httpx.Response(200, json={"message": {"content": '{"passages": []}'}})

    paths = mock_ollama(monkeypatch, handler)
    assert asyncio.run(llm.chat_json("gemma4:12b", [], {})) == {"passages": []}
    assert paths == ["/api/chat", "/api/chat"]


def test_a_second_crash_reports_memory_in_plain_words(monkeypatch):
    paths = mock_ollama(monkeypatch, lambda request, paths: httpx.Response(500, json=CRASH))
    with pytest.raises(llm.LLMError) as err:
        asyncio.run(llm.chat_json("gemma4:12b", [], {}))
    assert err.value.memory and err.value.crashed
    assert "did not fit in memory" in str(err.value) and "bad_alloc" not in str(err.value)
    assert paths == ["/api/chat", "/api/chat"]


def test_other_errors_get_no_second_request(monkeypatch):
    paths = mock_ollama(monkeypatch, lambda request, paths: httpx.Response(404, json={"error": "model 'x' not found"}))
    with pytest.raises(llm.LLMError) as err:
        asyncio.run(llm.chat_json("x", [], {}))
    assert "Open Setup" in str(err.value) and not err.value.crashed
    assert paths == ["/api/chat"]


def test_a_streamed_answer_starts_over_after_a_crash(monkeypatch):
    stream = b'{"message": {"content": "Ready."}}\n{"done": true, "eval_count": 2, "eval_duration": 1000000000}\n'

    def handler(request, paths):
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"]})
        if paths.count("/api/chat") == 1:
            return httpx.Response(500, json=CRASH)
        return httpx.Response(200, content=stream)

    paths = mock_ollama(monkeypatch, handler)

    async def collect():
        return [event async for event in llm.chat_stream("gemma4:12b", [])]

    events = asyncio.run(collect())
    assert [e["text"] for e in events if "text" in e] == ["Ready."]
    assert events[-1]["done"] and paths.count("/api/chat") == 2


def test_a_model_that_stops_replying_gets_a_plain_message(monkeypatch):
    def handler(request, paths):
        raise httpx.ReadTimeout("no reply", request=request)

    mock_ollama(monkeypatch, handler)
    with pytest.raises(llm.LLMError) as err:
        asyncio.run(llm.chat_json("gemma4:12b", [], {}))
    assert "stopped replying" in str(err.value) and "unreachable" not in str(err.value)


def test_an_ollama_started_by_the_app_keeps_no_prompt_copies(monkeypatch):
    from backend import setup

    monkeypatch.delenv("LLAMA_ARG_CACHE_RAM", raising=False)
    assert setup.ollama_env()["LLAMA_ARG_CACHE_RAM"] == "0"
    monkeypatch.setenv("LLAMA_ARG_CACHE_RAM", "1024")  # a value the user chose stays
    assert setup.ollama_env()["LLAMA_ARG_CACHE_RAM"] == "1024"


def test_an_ollama_started_by_the_app_runs_from_its_own_folder(tmp_path, monkeypatch):
    from backend import setup

    exe = tmp_path / "Ollama" / "ollama.exe"
    exe.parent.mkdir()
    exe.touch()
    started = {}
    monkeypatch.setattr(setup, "_ollama_candidates", lambda: [str(exe)])
    monkeypatch.setattr(setup.subprocess, "Popen", lambda args, **kw: started.update(args=args, **kw))
    monkeypatch.setattr(setup, "ollama_version", lambda: "0.40.16")
    monkeypatch.setattr(setup.time, "sleep", lambda s: None)
    assert setup.start_ollama() == "0.40.16"
    assert started["args"] == [str(exe), "serve"] and started["cwd"] == exe.parent
    assert started["env"]["LLAMA_ARG_CACHE_RAM"]


# Themes stays off until RAG_THEMES=1 ----------------------------------------------------------


def test_themes_is_off_unless_switched_on(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend import api

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "projects")
    client = TestClient(api.app)
    pid = client.post("/api/projects", json={"name": "Switch"}).json()["id"]
    monkeypatch.setattr(config, "THEMES", False)
    assert client.get("/api/features").json() == {"themes": False}
    assert client.get(f"/api/projects/{pid}/themes").status_code == 404
    assert client.post(f"/api/projects/{pid}/themes/propose").status_code == 404
    assert client.post(f"/api/projects/{pid}/codes", json={"name": "x"}).status_code == 404
    monkeypatch.setattr(config, "THEMES", True)
    assert client.get("/api/features").json() == {"themes": True}
    assert client.get(f"/api/projects/{pid}/themes").status_code == 200


# Ollama lists a model whose files are gone ---------------------------------------------------


def test_ollama_status_marks_models_without_their_files(monkeypatch):
    def handler(request, paths):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.16"})
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "gemma4:12b", "size": 8}, {"name": "gemma3:12b", "size": 8}]})
        name = json.loads(request.content)["model"]
        return httpx.Response(200 if name == "gemma4:12b" else 500, json={})

    mock_ollama(monkeypatch, handler)
    status = asyncio.run(ollama.status())
    assert {m["name"]: m["usable"] for m in status["models"]} == {"gemma3:12b": False, "gemma4:12b": True}


# The GPU stops answering ---------------------------------------------------------------------


@pytest.fixture()
def gpu_world(tmp_path, monkeypatch):
    """A laptop with an NVIDIA GPU. world["out"] = None makes nvidia-smi fail, as when the driver
    loses the GPU; world["smi"] = False removes nvidia-smi."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "projects")
    world = {"smi": True, "out": "NVIDIA GeForce RTX 4090 Laptop GPU, 16376"}
    real_which = hardware.shutil.which
    monkeypatch.setattr(
        hardware.shutil, "which",
        lambda cmd: ("nvidia-smi" if world["smi"] else None) if cmd == "nvidia-smi" else real_which(cmd),
    )
    monkeypatch.setattr(hardware, "_run", lambda cmd, timeout=10: (world["out"] if world["smi"] else None) if cmd[0] == "nvidia-smi" else None)
    monkeypatch.setattr(hardware.platform, "node", lambda: "laptop")
    monkeypatch.setattr(hardware.platform, "machine", lambda: "x86_64")
    hardware._gpu_cache.clear()
    yield world
    hardware._gpu_cache.clear()


def _detect_again() -> dict:
    hardware._gpu_cache.clear()
    return hardware.detect()


def test_a_lost_gpu_keeps_the_models_chosen_for_it(gpu_world):
    assert hardware.recommend_for(hardware.detect())["generator"] == "gemma4:12b"
    assert hardware.detect()["gpu_problem"] is None

    gpu_world["out"] = None  # "GPU is lost. Reboot the system to recover this GPU"
    hw = _detect_again()
    assert hardware.recommend_for(hw)["generator"] == "gemma4:12b"
    assert hw["gpus"][0]["unresponsive"] and "Restart the computer" in hw["gpu_problem"]
    assert _detect_again()["gpu_problem"]  # the app restarted, the GPU is still lost

    gpu_world["out"] = "NVIDIA GeForce RTX 4090 Laptop GPU, 16376"  # after the restart
    assert _detect_again()["gpu_problem"] is None


def test_a_computer_without_nvidia_smi_uses_the_processor_tier(gpu_world):
    hardware.detect()
    gpu_world["smi"] = False
    hw = _detect_again()
    assert hw["gpus"] == [] and hw["gpu_problem"] is None
    assert hardware.recommend_for(hw)["generator"] == "gemma4:e4b"


def test_a_data_folder_from_another_computer_brings_no_gpu(gpu_world, monkeypatch):
    hardware.detect()
    monkeypatch.setattr(hardware.platform, "node", lambda: "another-computer")
    gpu_world["out"] = None
    hw = _detect_again()
    assert hw["gpus"] == [] and hw["gpu_problem"] is None
