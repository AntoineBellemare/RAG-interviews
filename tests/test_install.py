from __future__ import annotations

from pathlib import Path

import pytest

from backend import config, install, settings, setup
from backend.runtime import hardware, local_models


def _hw(accelerator: str, mb: int, shared: bool = False) -> dict:
    gpus = [] if accelerator == "cpu" else [{"vendor": accelerator, "name": "GPU", "vram_mb": mb, "shared": shared}]
    return {"os": "Test", "arch": "x86_64", "ram_mb": 32768, "gpus": gpus, "accelerator": accelerator,
            "usable_vram_mb": hardware.usable_vram_mb(gpus)}


@pytest.mark.parametrize(
    ("hw", "generator", "reranker"),
    [
        (_hw("nvidia", 24564), "gemma4:26b", "BAAI/bge-reranker-v2-m3"),   # desktop RTX 4090
        (_hw("nvidia", 16376), "gemma4:12b", "BAAI/bge-reranker-v2-m3"),   # laptop RTX 4090
        (_hw("nvidia", 8192), "gemma4:e4b", "BAAI/bge-reranker-v2-m3"),
        (_hw("cpu", 0), "gemma4:e4b", "cross-encoder/ms-marco-MiniLM-L6-v2"),
        (_hw("apple", 36864, shared=True), "gemma4:26b", "BAAI/bge-reranker-v2-m3"),  # 36 GB Mac
        (_hw("apple", 16384, shared=True), "gemma4:e4b", "BAAI/bge-reranker-v2-m3"),  # 16 GB Mac
    ],
)
def test_tier_models(hw, generator, reranker):
    rec = hardware.recommend_for(hw)
    assert (rec["generator"], rec["reranker"], rec["embedder"]) == (generator, reranker, "Qwen/Qwen3-Embedding-0.6B")


@pytest.fixture()
def fake_world(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "projects")
    monkeypatch.setattr(hardware, "detect_gpus", lambda: [{"vendor": "nvidia", "name": "GPU", "vram_mb": 24564, "shared": False}])
    hardware._gpu_cache.clear()
    installed = {"gemma4:26b": 18_700_000_000, "llama3.1:8b": 4_900_000_000}
    monkeypatch.setattr(setup, "ollama_installed", lambda: installed)
    monkeypatch.setattr(setup, "ollama_usable", lambda name: name in installed)
    monkeypatch.setattr(setup, "ollama_remote_size", lambda name: 8_000_000_000)
    monkeypatch.setattr(setup, "hf_remote_size", lambda repo: 1_200_000_000)
    present = {"Qwen/Qwen3-Embedding-0.6B": tmp_path}
    monkeypatch.setattr(local_models, "local_path", lambda repo: present.get(repo))
    monkeypatch.setattr(local_models, "size_bytes", lambda path: 1_100_000_000)
    return installed


def test_plan_recommends_and_keeps_saved_choices(fake_world):
    hw = hardware.detect()
    items = {it["role"]: it for it in install.plan(hw, reset=False, answer_model=None)}
    assert items["generator"]["name"] == "gemma4:26b" and items["generator"]["present"]
    assert items["generator"]["auto"] and items["generator"]["fit"] == "gpu"
    assert items["embedder"]["present"] and not items["reranker"]["present"]
    assert items["reranker"]["size"] == 1_200_000_000

    # A model chosen in Settings stays chosen, unless --reset.
    settings.save({"generator": "llama3.1:8b"})
    kept = install.plan(hw, reset=False, answer_model=None)[0]
    assert kept["name"] == "llama3.1:8b" and kept["reason"] == "chosen in Settings" and not kept["auto"]
    assert install.plan(hw, reset=True, answer_model=None)[0]["name"] == "gemma4:26b"
    override = install.plan(hw, reset=False, answer_model="qwen3.6:35b")[0]
    assert override["name"] == "qwen3.6:35b" and not override["present"] and override["size"] == 8_000_000_000


def test_dry_run_prints_plan_and_changes_nothing(fake_world, monkeypatch, capsys):
    monkeypatch.setattr(install, "ollama_version", lambda: "0.40.16")
    monkeypatch.setattr(setup, "free_bytes", lambda path: 500_000_000_000)
    assert install.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "gemma4:26b" in out and "BAAI/bge-reranker-v2-m3" in out and "to download" in out
    assert "Dry run" in out
    assert not (config.DATA_DIR / "settings.json").exists()


def test_not_enough_disk_stops_before_downloading(fake_world, monkeypatch, capsys):
    monkeypatch.setattr(install, "ollama_version", lambda: "0.40.16")
    monkeypatch.setattr(setup, "free_bytes", lambda path: 100_000_000)
    monkeypatch.setattr(install, "pull_hf", lambda repo: pytest.fail("must not download"))
    assert install.main(["--yes"]) == 1
    assert "Not enough free disk space" in capsys.readouterr().out
