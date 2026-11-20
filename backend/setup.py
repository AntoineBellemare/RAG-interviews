"""First-run setup, shared by the Setup page and the console installer (backend.install).

plan() lists the model used for each role, whether it is on this computer and what it
costs to download. start() downloads what is missing and tests every model in the
background, and job() reports the progress.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from . import config, settings
from .runtime import hardware, local_models, ollama

REGISTRY = "https://registry.ollama.ai"
ROLE_LABELS = {"generator": "Answer model", "embedder": "Embedding model", "reranker": "Reranking model"}
DISK_MARGIN = 1.1  # downloads need a little more room than their size while they unpack
EMBED_PATTERN = re.compile(r"embed|bge|e5-|gte|minilm|nomic", re.I)
SIZE_RETRY_S = 60  # an unknown size (offline) is asked again after this long


class SetupError(RuntimeError):
    """A setup step failed, with a message for the user."""


def gb(n: int | float | None) -> str:
    return f"{n / 1e9:.1f} GB" if n else "size unknown"


# Ollama -----------------------------------------------------------------------------------


def ollama_version() -> str | None:
    try:
        return httpx.get(f"{config.OLLAMA_URL}/api/version", timeout=3).json().get("version")
    except (httpx.HTTPError, ValueError):
        return None


def _ollama_candidates() -> list[str]:
    found = [shutil.which("ollama") or ""]
    if sys.platform == "win32":
        found.append(str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"))
    if sys.platform == "darwin":
        for apps in (Path("/Applications"), Path.home() / "Applications"):
            found.append(str(apps / "Ollama.app" / "Contents" / "Resources" / "ollama"))
    return [c for c in found if c and Path(c).exists()]


# Ollama's model server (llama.cpp) keeps copies of recent prompts in system memory, about 1 GB
# each for gemma4:12b and up to 8 GB per loaded model, outside Ollama's own memory accounting.
# Interview Explorer's requests rarely repeat, so the copies only fill memory. 0 turns them off.
# The installers set this for the user account; a server the app starts gets it here.
OLLAMA_ENV = {"LLAMA_ARG_CACHE_RAM": "0"}


def ollama_env() -> dict[str, str]:
    env = dict(os.environ)
    for key, value in OLLAMA_ENV.items():
        env.setdefault(key, value)
    return env


def start_ollama() -> str | None:
    """Start the Ollama server if it is installed but stopped. Returns its version once it answers."""
    candidates = _ollama_candidates()
    if not candidates:
        return None
    exe = candidates[0]
    app = exe.split("/Contents/")[0] if exe.endswith("/Contents/Resources/ollama") else None
    if app:
        subprocess.Popen(["open", "-g", app], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # detached, new process group
        home = Path(exe).parent  # Ollama outlives the app, so it runs from its own folder, not the app folder
        subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
                         start_new_session=sys.platform != "win32", env=ollama_env(),
                         cwd=home if home.is_dir() else None)
    for _ in range(30):
        time.sleep(1)
        if version := ollama_version():
            return version
    return None


def ollama_installed() -> dict[str, int]:
    try:
        models = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=5).json().get("models", [])
    except (httpx.HTTPError, ValueError):
        return {}
    return {m["name"].removesuffix(":latest"): m.get("size", 0) for m in models}


def ollama_usable(name: str) -> bool:
    """Listed models can lack their weight files on disk. /api/show fails for those."""
    try:
        return httpx.post(f"{config.OLLAMA_URL}/api/show", json={"model": name}, timeout=30).status_code == 200
    except httpx.HTTPError:
        return False


_sizes: dict[str, tuple[int | None, float]] = {}


def _cached_size(key: str, fetch) -> int | None:
    hit = _sizes.get(key)
    if hit and (hit[0] is not None or time.time() - hit[1] < SIZE_RETRY_S):
        return hit[0]
    size = fetch()
    _sizes[key] = (size, time.time())
    return size


def ollama_remote_size(name: str) -> int | None:
    """Download size of an Ollama library model, from its registry manifest, or None offline."""
    if "/" in name:
        return None
    model, _, tag = name.partition(":")

    def fetch() -> int | None:
        try:
            resp = httpx.get(
                f"{REGISTRY}/v2/library/{model}/manifests/{tag or 'latest'}",
                headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"},
                timeout=15,
            )
            resp.raise_for_status()
            return sum(layer.get("size", 0) for layer in resp.json().get("layers", []))
        except (httpx.HTTPError, ValueError):
            return None

    return _cached_size(f"ollama:{name}", fetch)


def hf_remote_size(repo: str) -> int | None:
    return _cached_size(f"hf:{repo}", lambda: local_models.remote_size(repo))


# Plan ---------------------------------------------------------------------------------------


def model_dirs() -> dict[str, Path]:
    from huggingface_hub.constants import HF_HUB_CACHE

    ollama_dir = Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")
    return {"ollama": ollama_dir, "hf": Path(HF_HUB_CACHE)}


def _existing(path: Path) -> Path:
    while not path.exists() and path.parent != path:
        path = path.parent
    return path


def free_bytes(path: Path) -> int:
    return shutil.disk_usage(_existing(path)).free


def plan(hw: dict | None = None, *, reset: bool = False, answer_model: str | None = None,
         check_remote: bool = True) -> list[dict]:
    """One item per role: the model to use, why, whether it is present, and its size."""
    hw = hw or hardware.detect()
    current = settings.load()
    picked = {} if reset else current["chosen"]
    installed = ollama_installed()
    items = []
    for role in settings.ROLES:
        if role == "generator" and answer_model:
            name, reason = answer_model, "chosen for this setup"
        elif role in picked:
            name, reason = picked[role], "chosen in Settings"
        else:
            name, reason = current["recommended"][role], "recommended for this computer"
        if role == "generator":
            kind = "ollama"
            present = name in installed and ollama_usable(name)
            size = installed.get(name) if present else (ollama_remote_size(name) if check_remote else None)
        else:
            kind = "hf"
            path = local_models.local_path(name)
            present = path is not None
            size = local_models.size_bytes(path) if path else (hf_remote_size(name) if check_remote else None)
        items.append({
            "role": role, "label": ROLE_LABELS[role], "kind": kind, "name": name, "present": present,
            "size": size, "reason": reason, "auto": reason == "recommended for this computer",
            "fit": hardware.fit(size, hw) if role == "generator" else None,
        })
    return items


def disk_needs(items: list[dict]) -> list[dict]:
    """Space the missing downloads need on each drive, and the space free there."""
    drives: dict[int, dict] = {}
    for kind, path in model_dirs().items():
        need = sum(it["size"] or 0 for it in items if it["kind"] == kind and not it["present"])
        if not need:
            continue
        existing = _existing(path)
        drive = drives.setdefault(os.stat(existing).st_dev, {"paths": [], "need": 0, "free": free_bytes(path)})
        drive["paths"].append(str(path))
        drive["need"] += need
    return [d | {"short": d["need"] * DISK_MARGIN > d["free"]} for d in drives.values()]


def status() -> dict:
    """Whether every model in use is on this computer. Local checks only, so it is quick."""
    models = settings.load()["models"]
    running = ollama_version() is not None
    generator = models["generator"]
    # Ollama can list a model whose files are gone. Those count as missing.
    present = running and generator in ollama_installed() and ollama_usable(generator)
    missing = [] if present else [generator]
    missing += [models[r] for r in ("embedder", "reranker") if local_models.local_path(models[r]) is None]
    return {
        "ready": running and not missing, "ollama": running, "missing": missing,
        "gpu_problem": hardware.detect().get("gpu_problem"),
    }


def overview() -> dict:
    """Everything the Setup page shows: the computer, the models, the choices and the job."""
    hw = hardware.detect()
    rec = hardware.recommend_for(hw)
    version = ollama_version()
    installed = ollama_installed() if version else {}
    names = [rec["generator"], *rec["alternatives"]]
    chat = [n for n in installed if not EMBED_PATTERN.search(n)]
    with ThreadPoolExecutor(6) as pool:  # warm the size cache and check the listed models in parallel
        list(pool.map(ollama_remote_size, [n for n in names if n not in installed]))
        # Ollama can list a model whose files are gone. Those count as not downloaded.
        usable = {n for n, ok in zip(chat, pool.map(ollama_usable, chat)) if ok}
    items = plan(hw)
    choices = []
    for name in dict.fromkeys([rec["generator"], *rec["alternatives"], items[0]["name"], *sorted(usable)]):
        size = installed.get(name) if name in usable else ollama_remote_size(name)
        fit = hardware.fit(size, hw)
        choices.append({
            "name": name, "size": size, "installed": name in usable, "recommended": name == rec["generator"],
            "fit": fit, "fit_label": hardware.FIT_LABELS.get(fit or ""),
        })
    disk = hardware.system_disk_free_gb()
    return {
        "computer": {
            "gpu": hardware.describe(hw),
            "ram_gb": round(hw["ram_mb"] / 1024),
            "os": hw["os"],
            "tier": rec["label"],
            "note": rec["note"],
            "system_disk_free_gb": round(disk, 1) if disk is not None else None,
            "gpu_problem": hw.get("gpu_problem"),
        },
        "ollama": {"running": bool(version), "version": version},
        "items": items,
        "choices": choices,
        "disk": disk_needs(items),
        "job": job(),
    }


# Downloads and tests in the background ----------------------------------------------------------

JOB: dict | None = None
_lock = threading.Lock()


def job() -> dict | None:
    """Progress of the setup run, with live byte counts for running downloads."""
    if JOB is None:
        return None
    items = []
    for it in JOB["items"]:
        item = {k: v for k, v in it.items() if k != "base"}
        if it["kind"] == "hf" and it["status"] == "downloading":
            item["done"] = max(0, local_models.cached_bytes(it["name"]) - it["base"])
        items.append(item)
    downloads = [i for i in items if i["download"]]
    return {
        **{k: v for k, v in JOB.items() if k != "items"},
        "items": items,
        "done_bytes": sum(min(i["done"] or 0, i["total"] or 0) for i in downloads),
        "total_bytes": sum(i["total"] or 0 for i in downloads),
        "ok": JOB["state"] == "done" and all(t["ok"] for t in JOB["tests"]),
    }


def start(answer_model: str | None = None) -> dict:
    """Download the missing models and test them all. answer_model, when given, is saved first
    (an empty string returns the answer model to automatic)."""
    global JOB
    with _lock:
        if JOB and JOB["state"] == "running":
            return job()  # type: ignore[return-value]
        if answer_model is not None:
            settings.save({"generator": answer_model})
        items = plan()
        JOB = {
            "state": "running", "step": "Checking disk space", "error": None,
            "started": time.time(), "finished": None, "tests": [],
            "items": [
                {"role": it["role"], "label": it["label"], "kind": it["kind"], "name": it["name"],
                 "download": not it["present"], "status": "done" if it["present"] else "waiting",
                 "done": 0, "total": None if it["present"] else it["size"], "base": 0}
                for it in items
            ],
        }
        threading.Thread(target=_run, args=(items,), daemon=True).start()
    return job()  # type: ignore[return-value]


def _brief(exc: Exception) -> str:
    text = str(exc).strip().splitlines()[0][:160] if str(exc).strip() else ""
    return f"{exc.__class__.__name__}: {text}" if text else exc.__class__.__name__


def _run(items: list[dict]) -> None:
    assert JOB is not None
    try:
        for drive in disk_needs(items):
            if drive["short"]:
                raise SetupError(
                    f"The downloads need {gb(drive['need'])} and the drive that holds {drive['paths'][0]} has "
                    f"{gb(drive['free'])} free. Free some space there, or choose a smaller answer model, then try again."
                )
        for it in JOB["items"]:
            if it["status"] == "done":
                continue
            it["status"] = "downloading"
            JOB["step"] = f"Downloading {it['name']}"
            try:
                _pull_ollama(it) if it["kind"] == "ollama" else _pull_hf(it)
            except Exception as exc:  # network, disk and registry errors come in many types
                it["status"] = "error"
                raise SetupError(
                    f"The download of {it['name']} stopped ({_brief(exc)}). Check the internet connection and "
                    "press Try again. The parts already downloaded are kept."
                ) from exc
            it["status"] = "done"
            if it["total"]:
                it["done"] = it["total"]
        _test_all()
        JOB.update(state="done", step="Ready", finished=time.time())
    except SetupError as exc:
        JOB.update(state="error", error=str(exc), finished=time.time())
    except Exception as exc:  # report anything unexpected on the page
        JOB.update(state="error", error=f"Setup stopped ({_brief(exc)}).", finished=time.time())


def _pull_ollama(it: dict) -> None:
    layers: dict[str, tuple[int, int]] = {}
    with httpx.stream("POST", f"{config.OLLAMA_URL}/api/pull", json={"model": it["name"], "stream": True},
                      timeout=httpx.Timeout(10, read=None)) as resp:
        if resp.status_code != 200:
            raise SetupError(f"Ollama answered HTTP {resp.status_code}")
        for line in resp.iter_lines():
            if not line.strip():
                continue
            event = json.loads(line)
            if "error" in event:
                raise RuntimeError(event["error"])
            if event.get("digest") and event.get("total"):
                layers[event["digest"]] = (event.get("completed", 0), event["total"])
                it["done"] = sum(c for c, _ in layers.values())
                it["total"] = max(it["total"] or 0, sum(t for _, t in layers.values()))
    if it["name"] not in ollama_installed():
        raise RuntimeError("Ollama does not list the model after the download")


def _pull_hf(it: dict) -> None:
    from huggingface_hub import snapshot_download

    it["base"] = local_models.cached_bytes(it["name"])
    it["total"] = it["total"] or hf_remote_size(it["name"])
    snapshot_download(it["name"], allow_patterns=local_models.ALLOW)
    if local_models.local_path(it["name"]) is None:
        raise RuntimeError("the downloaded files are incomplete")


def _test_all() -> None:
    assert JOB is not None
    models = settings.load()["models"]
    for role in ("embedder", "reranker"):
        JOB["step"] = f"Testing the {ROLE_LABELS[role].lower()}"
        result = local_models.test(models[role], role)
        where = "the GPU" if result.get("device") in ("cuda", "mps") else "the processor"
        JOB["tests"].append({
            "role": role, "label": ROLE_LABELS[role], "name": models[role], "ok": result.get("ok", False),
            "detail": f"{result['per_second']} passages per second on {where}" if result.get("ok") else None,
            "error": result.get("error"),
        })
    JOB["step"] = f"Loading {models['generator']} into memory and timing it"
    result = asyncio.run(ollama.test_generate(models["generator"]))
    JOB["tests"].append({
        "role": "generator", "label": ROLE_LABELS["generator"], "name": models["generator"], "ok": result.get("ok", False),
        "detail": (f"loaded in {result.get('load_s')} s, {result.get('tokens_per_s')} tokens per second"
                   + (f", with a {result['context'] // 1024}K context window to fit the free memory"
                      if result.get("context") and result["context"] < config.NUM_CTX else "")
                   if result.get("ok") else None),
        "error": result.get("error"),
    })
