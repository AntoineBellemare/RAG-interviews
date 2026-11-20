"""Hardware detection and the model set for each hardware tier.

Tiers follow the memory available to the GPU: dedicated memory on NVIDIA cards, or about
70% of unified memory on Apple Silicon (what macOS lets the GPU use). Without either, the
CPU tier picks small models.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
import time

APPLE_GPU_SHARE = 0.70

# Ordered from the largest memory tier down.
TIERS = [
    {
        "key": "gpu-24",
        "min_vram_mb": 22_000,
        "label": "24 GB or more",
        "generator": "gemma4:26b",
        "alternatives": ["qwen3.6:35b", "gemma4:31b", "gpt-oss:20b"],
        "reranker": "BAAI/bge-reranker-v2-m3",
        "note": "gemma4:26b fits entirely in the GPU's memory, with room for long interviews.",
    },
    {
        "key": "gpu-16",
        "min_vram_mb": 14_000,
        "label": "16 GB",
        "generator": "gemma4:12b",
        "alternatives": ["gemma4:26b", "gpt-oss:20b", "qwen3:14b"],
        "reranker": "BAAI/bge-reranker-v2-m3",
        "note": (
            "gemma4:12b fits entirely in the GPU's memory. gemma4:26b writes richer summaries and runs here "
            "more slowly, with part of it on the processor."
        ),
    },
    {
        "key": "gpu-8",
        "min_vram_mb": 7_000,
        "label": "8 to 12 GB",
        "generator": "gemma4:e4b",
        "alternatives": ["qwen3:8b", "gemma4:12b"],
        "reranker": "BAAI/bge-reranker-v2-m3",
        "note": "gemma4:e4b fits in the GPU's memory. It answers well from passages, and its summaries across many interviews are shorter.",
    },
    {
        "key": "cpu",
        "min_vram_mb": 0,
        "label": "No dedicated GPU",
        "generator": "gemma4:e4b",
        "alternatives": ["qwen3:4b"],
        "reranker": "cross-encoder/ms-marco-MiniLM-L6-v2",
        "note": "Models run on the processor, at minutes per answer. A small reranker keeps search fast.",
    },
]

# Memory a model needs beyond its file size: the context cache at 32K tokens and the runtime.
FIT_FACTOR = 1.1
FIT_EXTRA_MB = 1_500
FIT_LABELS = {
    "gpu": "fits in the GPU's memory",
    "partial": "part of it runs on the processor, so it is slower",
    "cpu": "runs on the processor, at minutes per answer",
    "too-large": "too large for this computer's memory",
}

# Embedders run inside the app (sentence-transformers, Hugging Face models). 0.6B runs well everywhere.
EMBEDDER = "Qwen/Qwen3-Embedding-0.6B"
RERANKER = TIERS[0]["reranker"]


def _run(cmd: list[str], timeout: float = 10) -> str | None:
    exe = shutil.which(cmd[0])
    if not exe:
        return None
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        out = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=timeout, creationflags=flags)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


_gpu_cache: dict = {}
GPU_CACHE_S = 300
GPU_RETRY_S = 30  # after a failed check, look again soon, so a recovered GPU shows up
LAST_GPU_FILE = "hardware.json"  # in the data folder: the last NVIDIA GPU seen, per computer
GPU_PROBLEM = (
    "The NVIDIA driver stopped answering, so the app keeps the models chosen for this computer's GPU. "
    "Restart the computer to bring the GPU back. Until then, the models run slowly or fail."
)


def detect_gpus() -> list[dict]:
    """NVIDIA GPUs (nvidia-smi), or the Apple Silicon GPU with its share of unified memory.
    The result is kept for a few minutes, since settings read it on every request.

    When nvidia-smi is installed and fails, the driver has lost the GPU (it says "GPU is lost,
    reboot"). The last GPU seen on this computer then stands in, marked "unresponsive", so the
    automatic models stay the same and the app can say what happened."""
    if _gpu_cache and time.time() - _gpu_cache["at"] < _gpu_cache["ttl"]:
        return [dict(g) for g in _gpu_cache["gpus"]]
    gpus, failed = _probe_gpus()
    ttl = GPU_CACHE_S
    if gpus and gpus[0]["vendor"] == "nvidia":
        _remember(gpus)
    elif failed:
        gpus = [g | {"unresponsive": True} for g in _recall()]
        ttl = GPU_RETRY_S
    _gpu_cache.update(at=time.time(), ttl=ttl, gpus=gpus)
    return [dict(g) for g in gpus]


def _probe_gpus() -> tuple[list[dict], bool]:
    """The GPUs found, and whether nvidia-smi is installed yet gave no GPU."""
    gpus = []
    has_smi = shutil.which("nvidia-smi") is not None
    out = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    for line in (out or "").splitlines():
        name, _, mem = line.rpartition(",")
        try:
            gpus.append({"vendor": "nvidia", "name": name.strip(), "vram_mb": int(mem.strip()), "shared": False})
        except ValueError:
            continue
    failed = has_smi and not gpus
    if not gpus and sys.platform == "darwin" and platform.machine() == "arm64":
        total = ram_mb()
        chip = _run(["sysctl", "-n", "machdep.cpu.brand_string"]) or "Apple Silicon"
        gpus.append({"vendor": "apple", "name": chip, "vram_mb": total, "shared": True})
    return gpus, failed


def _last_gpu_path():
    from .. import config

    return config.DATA_DIR / LAST_GPU_FILE


def _remember(gpus: list[dict]) -> None:
    record = {"computer": platform.node(), "gpus": gpus}
    path = _last_gpu_path()
    try:
        if path.exists() and json.loads(path.read_text(encoding="utf-8")) == record:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        pass


def _recall() -> list[dict]:
    """The last NVIDIA GPU seen on this computer. A data folder copied from another computer
    carries that computer's GPU, which is left out."""
    try:
        record = json.loads(_last_gpu_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(record, dict) or record.get("computer") != platform.node():
        return []
    return [g for g in record.get("gpus", []) if isinstance(g, dict) and isinstance(g.get("vram_mb"), int)]


def _windows_memory() -> tuple[int, int]:
    """Total and available physical memory in MB."""

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))  # type: ignore[attr-defined]
    return int(status.ullTotalPhys // 2**20), int(status.ullAvailPhys // 2**20)


def system_disk_free_gb() -> float | None:
    """Free space on the drive that holds the system page file (Windows) or the home folder."""
    root = (os.environ.get("SystemDrive", "C:") + "\\") if sys.platform == "win32" else os.path.expanduser("~")
    try:
        return shutil.disk_usage(root).free / 2**30
    except OSError:
        return None


def free_memory_mb() -> dict:
    """Memory free right now: {"ram": MB or None, "gpu": MB or None} (GPU on NVIDIA only)."""
    ram = None
    try:
        if sys.platform == "win32":
            ram = _windows_memory()[1]
        elif sys.platform.startswith("linux"):
            with open("/proc/meminfo") as f:
                info = dict(line.split(":", 1) for line in f if ":" in line)
            ram = int(info["MemAvailable"].split()[0]) // 1024
    except (OSError, KeyError, ValueError):
        ram = None
    out = _run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"])
    gpu = None
    if out:
        try:
            gpu = max(int(v.strip()) for v in out.splitlines() if v.strip())
        except ValueError:
            gpu = None
    return {"ram": ram, "gpu": gpu}


def ram_mb() -> int:
    if sys.platform == "win32":
        return _windows_memory()[0]
    if sys.platform == "darwin":
        value = _run(["sysctl", "-n", "hw.memsize"])
        return int(value) // 2**20 if value and value.isdigit() else 0
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // 2**20)
    except (ValueError, OSError, AttributeError):
        return 0


def usable_vram_mb(gpus: list[dict]) -> int:
    best = 0
    for g in gpus:
        best = max(best, int(g["vram_mb"] * APPLE_GPU_SHARE) if g.get("shared") else g["vram_mb"])
    return best


def detect() -> dict:
    gpus = detect_gpus()
    return {
        "os": f"{platform.system()} {platform.release()}",
        "arch": platform.machine(),
        "ram_mb": ram_mb(),
        "gpus": gpus,
        "accelerator": gpus[0]["vendor"] if gpus else "cpu",
        "usable_vram_mb": usable_vram_mb(gpus),
        "gpu_problem": GPU_PROBLEM if any(g.get("unresponsive") for g in gpus) else None,
    }


def recommend(vram_mb: int) -> dict:
    tier = next(t for t in TIERS if vram_mb >= t["min_vram_mb"])
    return {**tier, "embedder": EMBEDDER}


def recommend_for(hw: dict) -> dict:
    return recommend(hw["usable_vram_mb"] if hw["accelerator"] != "cpu" else 0)


def describe(hw: dict) -> str:
    """The GPU in words, such as "NVIDIA GeForce RTX 4090 Laptop GPU with 16 GB of memory"."""
    if not hw["gpus"]:
        return "no supported GPU, so models run on the processor"
    g = hw["gpus"][0]
    if g.get("shared"):
        return (f"{g['name']} with {g['vram_mb'] / 1024:.0f} GB of memory, "
                f"about {hw['usable_vram_mb'] / 1024:.0f} GB of it usable by models")
    return f"{g['name']} with {g['vram_mb'] / 1024:.0f} GB of memory"


def fit(size_bytes: int | None, hw: dict) -> str | None:
    """Where a model of this size runs on this computer: "gpu", "partial" (split between the
    GPU and the processor), "cpu" or "too-large". None when the size is unknown."""
    if not size_bytes:
        return None
    need = size_bytes / 2**20 * FIT_FACTOR + FIT_EXTRA_MB
    ram_share = hw.get("ram_mb", 0) * 0.6  # what the processor side can hold next to everything else
    if hw.get("accelerator", "cpu") == "cpu":
        return "cpu" if need <= ram_share else "too-large"
    if need <= hw["usable_vram_mb"]:
        return "gpu"
    shared = any(g.get("shared") for g in hw["gpus"])
    if not shared and need <= hw["usable_vram_mb"] + ram_share:
        return "partial"
    return "too-large"
