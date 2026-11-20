from __future__ import annotations

import json
import time

import pytest

from backend import config, settings, setup
from backend.runtime import hardware, local_models, ollama

LAPTOP = [{"vendor": "nvidia", "name": "Laptop GPU", "vram_mb": 16376, "shared": False}]


def _hw(gpus: list[dict], ram_mb: int = 32768) -> dict:
    return {"os": "Test", "arch": "x86_64", "ram_mb": ram_mb, "gpus": gpus,
            "accelerator": gpus[0]["vendor"] if gpus else "cpu", "usable_vram_mb": hardware.usable_vram_mb(gpus)}


@pytest.fixture()
def laptop(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "projects")
    monkeypatch.setattr(hardware, "detect_gpus", lambda: [dict(g) for g in LAPTOP])
    monkeypatch.setattr(hardware, "ram_mb", lambda: 32768)
    return tmp_path


def test_settings_follow_the_hardware_until_a_model_is_chosen(laptop):
    assert settings.load()["models"]["generator"] == "gemma4:12b"
    assert settings.load()["chosen"] == {}

    # Files from before automatic choice saved every role. They read as automatic.
    config.DATA_DIR.mkdir(parents=True)
    (config.DATA_DIR / "settings.json").write_text(json.dumps({"models": {"generator": "gemma4:26b"}}))
    assert settings.load()["models"]["generator"] == "gemma4:12b"

    current = settings.save({"generator": "gemma4:26b", "embedder": None})
    assert current["models"]["generator"] == "gemma4:26b" and current["chosen"] == {"generator": "gemma4:26b"}
    assert current["recommended"]["generator"] == "gemma4:12b"
    assert settings.save({"generator": "gemma4:12b"})["chosen"] == {}  # the recommended model means automatic
    settings.save({"generator": "gemma4:26b"})
    assert settings.save({"generator": ""})["chosen"] == {}
    settings.save({"reranker": "BAAI/bge-reranker-base"})
    assert settings.reset()["chosen"] == {}


@pytest.mark.parametrize(
    ("gpus", "size", "where"),
    [
        (LAPTOP, 8.0e9, "gpu"),          # gemma4:12b on the 16 GB laptop
        (LAPTOP, 18.7e9, "partial"),     # gemma4:26b on the 16 GB laptop
        ([{"vendor": "nvidia", "name": "Desktop", "vram_mb": 24564, "shared": False}], 18.7e9, "gpu"),
        ([{"vendor": "apple", "name": "M2", "vram_mb": 16384, "shared": True}], 18.7e9, "too-large"),
        ([], 6.6e9, "cpu"),
        (LAPTOP, None, None),
    ],
)
def test_where_a_model_runs(gpus, size, where):
    assert hardware.fit(size, _hw(gpus)) == where


@pytest.fixture()
def fresh_computer(laptop, monkeypatch):
    """Nothing downloaded yet. Downloads and tests succeed at once."""
    world = {"ollama": {}, "hf": set(), "pulled": []}
    monkeypatch.setattr(setup, "ollama_version", lambda: "0.40.16")
    monkeypatch.setattr(setup, "ollama_installed", lambda: dict(world["ollama"]))
    monkeypatch.setattr(setup, "ollama_usable", lambda name: name in world["ollama"])
    monkeypatch.setattr(setup, "ollama_remote_size", lambda name: 8_000_000_000)
    monkeypatch.setattr(setup, "hf_remote_size", lambda repo: 1_000_000_000)
    monkeypatch.setattr(setup, "model_dirs", lambda: {"ollama": laptop / "ollama", "hf": laptop / "hf"})
    monkeypatch.setattr(setup, "free_bytes", lambda path: 500_000_000_000)
    monkeypatch.setattr(local_models, "local_path", lambda repo: laptop if repo in world["hf"] else None)
    monkeypatch.setattr(local_models, "size_bytes", lambda path: 1_000_000_000)

    def pull_ollama(it):
        world["pulled"].append(it["name"])
        it["done"] = it["total"]
        world["ollama"][it["name"]] = it["total"]

    def pull_hf(it):
        world["pulled"].append(it["name"])
        world["hf"].add(it["name"])

    async def test_generate(name):
        return {"ok": True, "load_s": 4.2, "tokens_per_s": 61.0}

    monkeypatch.setattr(setup, "_pull_ollama", pull_ollama)
    monkeypatch.setattr(setup, "_pull_hf", pull_hf)
    monkeypatch.setattr(local_models, "test", lambda repo, role: {"ok": True, "per_second": 900, "device": "cuda"})
    monkeypatch.setattr(ollama, "test_generate", test_generate)
    monkeypatch.setattr(setup, "JOB", None)
    return world


def _finish() -> dict:
    for _ in range(100):
        state = setup.job()
        if state and state["state"] != "running":
            return state
        time.sleep(0.05)
    pytest.fail("the setup job did not finish")


def test_setup_downloads_the_recommended_models_then_tests_them(fresh_computer):
    assert setup.status() == {"ready": False, "ollama": True, "gpu_problem": None, "missing": [
        "gemma4:12b", "Qwen/Qwen3-Embedding-0.6B", "BAAI/bge-reranker-v2-m3"]}
    items = setup.plan()
    assert [it["reason"] for it in items] == ["recommended for this computer"] * 3
    assert items[0]["fit"] == "gpu"

    setup.start()
    state = _finish()
    assert state["state"] == "done" and state["ok"], state
    assert fresh_computer["pulled"] == ["gemma4:12b", "Qwen/Qwen3-Embedding-0.6B", "BAAI/bge-reranker-v2-m3"]
    assert [t["role"] for t in state["tests"]] == ["embedder", "reranker", "generator"]
    assert state["total_bytes"] == 10_000_000_000
    assert setup.status()["ready"]
    assert settings.chosen() == {}  # the models stay automatic


def test_a_listed_answer_model_without_its_files_counts_as_missing(fresh_computer, monkeypatch):
    fresh_computer["ollama"]["gemma4:12b"] = 8_000_000_000
    fresh_computer["hf"].update({"Qwen/Qwen3-Embedding-0.6B", "BAAI/bge-reranker-v2-m3"})
    assert setup.status()["ready"]
    monkeypatch.setattr(setup, "ollama_usable", lambda name: False)  # listed by Ollama, files deleted
    assert setup.status()["missing"] == ["gemma4:12b"]


def test_setup_keeps_an_answer_model_chosen_on_the_page(fresh_computer):
    fresh_computer["ollama"]["gemma4:26b"] = 18_700_000_000
    setup.start(answer_model="gemma4:26b")
    state = _finish()
    assert state["ok"] and "gemma4:26b" not in fresh_computer["pulled"]
    assert settings.chosen() == {"generator": "gemma4:26b"}
    assert setup.plan()[0]["fit"] == "partial"


def test_setup_stops_before_downloading_when_the_disk_is_short(fresh_computer, monkeypatch):
    monkeypatch.setattr(setup, "free_bytes", lambda path: 2_500_000_000)
    setup.start()
    state = _finish()
    assert state["state"] == "error" and "Free some space" in state["error"]
    assert fresh_computer["pulled"] == []


def test_a_failed_download_reports_and_keeps_going_on_retry(fresh_computer, monkeypatch):
    def offline(it):
        raise ConnectionError("network unreachable")

    monkeypatch.setattr(setup, "_pull_hf", offline)
    setup.start()
    state = _finish()
    assert state["state"] == "error" and "internet connection" in state["error"]
    assert [i["status"] for i in state["items"]] == ["done", "error", "waiting"]
