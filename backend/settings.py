"""Application settings shared by all projects, stored as JSON in the data folder.

Each model role follows the hardware (automatic) unless someone picks a model by hand.
Only hand-picked models are saved, so the same folder on another computer gets the models
that suit that computer. Files written before version 2 saved every role, so they read as
automatic.
"""

from __future__ import annotations

import json

from . import config
from .runtime import hardware

ROLES = ("generator", "embedder", "reranker")
VERSION = 2
AUTOMATIC = ("", "auto", "automatic")


def _path():
    return config.DATA_DIR / "settings.json"


def recommended() -> dict:
    rec = hardware.recommend_for(hardware.detect())
    return {role: rec[role] for role in ROLES}


def _valid(role: str, value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    # Embedders and rerankers are Hugging Face repositories (owner/name), generators are Ollama names.
    return role == "generator" or "/" in value


def chosen() -> dict:
    """Models picked by hand, by role."""
    try:
        saved = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict) or saved.get("version") != VERSION:
        return {}
    return {k: v for k, v in (saved.get("chosen") or {}).items() if k in ROLES and _valid(k, v)}


def load() -> dict:
    """{"models": the model used for each role, "chosen": the hand-picked ones, "recommended": the hardware's}."""
    rec = recommended()
    picked = chosen()
    return {"models": {**rec, **picked}, "chosen": picked, "recommended": rec}


def save(models: dict) -> dict:
    """Pick models by role. An empty value, "auto" or the recommended model returns the role to
    automatic. Roles left out, or set to None, keep their current setting."""
    rec = recommended()
    picked = chosen()
    for role, value in models.items():
        if role not in ROLES or value is None:
            continue
        value = value.strip()
        if value.lower() in AUTOMATIC or value == rec[role]:
            picked.pop(role, None)
        elif _valid(role, value):
            picked[role] = value
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    _path().write_text(json.dumps({"version": VERSION, "chosen": picked}, indent=2), encoding="utf-8")
    return load()


def reset() -> dict:
    """Return every role to automatic."""
    return save({role: "" for role in ROLES})
