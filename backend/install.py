"""Set up Interview Explorer from the console, for scripted installs.

The double-click installers hand over to the Setup page in the browser instead. Both use
backend.setup for the plan. install.ps1 and install.sh run this when given options:

    uv run python -m backend.install [--yes] [--dry-run] [--reset] [--answer-model NAME]

Models follow the hardware unless chosen by hand in Settings or with --answer-model.
--reset returns every model to the hardware's recommendation.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

import httpx

from . import config, settings
from .runtime import hardware, local_models, ollama
from .setup import (  # noqa: F401  (re-exported for backend.__main__ and the tests)
    disk_needs,
    free_bytes,
    model_dirs,
    ollama_installed,
    ollama_remote_size,
    ollama_usable,
    ollama_version,
    plan,
    start_ollama,
)

GB = 1e9


def say(text: str = "") -> None:
    print(text, flush=True)


def gb(n: int | None) -> str:
    return f"{n / GB:.1f} GB" if n else "size unknown"


# Downloads with console progress -------------------------------------------------------------


def pull_ollama(name: str) -> None:
    layers: dict[str, tuple[int, int]] = {}
    last = 0.0
    with httpx.stream("POST", f"{config.OLLAMA_URL}/api/pull", json={"model": name, "stream": True},
                      timeout=httpx.Timeout(10, read=None)) as resp:
        for line in resp.iter_lines():
            if not line.strip():
                continue
            event = json.loads(line)
            if "error" in event:
                raise RuntimeError(event["error"])
            if event.get("digest") and event.get("total"):
                layers[event["digest"]] = (event.get("completed", 0), event["total"])
            done = sum(c for c, _ in layers.values())
            total = sum(t for _, t in layers.values())
            if total and time.time() - last > 0.5:
                print(f"\r    {name}  {done / GB:5.1f} of {total / GB:.1f} GB  {done * 100 / total:3.0f}%   ", end="", flush=True)
                last = time.time()
    print(f"\r    {name}  downloaded{' ' * 30}", flush=True)


def pull_hf(repo: str) -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(repo, allow_patterns=local_models.ALLOW)
    say(f"    {repo}  downloaded")


# Main ----------------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.install", description="Set up Interview Explorer on this computer.")
    parser.add_argument("--yes", action="store_true", help="download without asking")
    parser.add_argument("--dry-run", action="store_true", help="show the plan, download nothing")
    parser.add_argument("--reset", action="store_true", help="return every model to the recommendation for this hardware")
    parser.add_argument("--answer-model", help="Ollama model to use for answers, such as gemma4:26b")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    say("Interview Explorer setup")
    say("========================")
    hw = hardware.detect()
    rec = hardware.recommend_for(hw)
    say(f"System      {hw['os']} ({hw['arch']}), {hw['ram_mb'] / 1024:.0f} GB memory")
    say(f"GPU         {hardware.describe(hw)}")
    say(f"Tier        {rec['label']}. {rec['note']}")

    version = ollama_version()
    if not version and not args.dry_run:
        say("Ollama      not answering, starting it")
        version = start_ollama()
    if version:
        say(f"Ollama      {version}, running")
    elif args.dry_run:
        say("Ollama      not running (the real setup starts it)")
    else:
        say("Ollama      not found. Install it from https://ollama.com/download, then run this setup again.")
        return 1

    items = plan(hw, reset=args.reset, answer_model=args.answer_model)
    say("")
    say("Models")
    for it in items:
        status = "already on this computer" if it["present"] else "to download"
        say(f"  {it['label']:16s} {it['name']:38s} {gb(it['size']):>14s}  {status} ({it['reason']})")

    shortfall = False
    for drive in disk_needs(items):
        say(f"  Disk: {gb(drive['need'])} to download, {gb(drive['free'])} free for {', '.join(drive['paths'])}")
        shortfall |= drive["short"]
    if not any(not it["present"] for it in items):
        say("  Everything is already downloaded.")
    if shortfall:
        say("")
        say("Not enough free disk space for the downloads. Free some space, or pick a smaller answer model with --answer-model.")
        if not args.dry_run:
            return 1

    if args.dry_run:
        say("")
        say("Dry run: nothing was downloaded or changed.")
        return 0

    missing = [it for it in items if not it["present"]]
    if missing and not args.yes:
        answer = input("\nDownload the missing models now? [Y/n] ").strip().lower()
        if answer not in ("", "y", "yes", "o", "oui"):
            say("Setup stopped. Nothing was downloaded.")
            return 1
    for it in missing:
        say(f"\nDownloading {it['name']}")
        try:
            pull_ollama(it["name"]) if it["kind"] == "ollama" else pull_hf(it["name"])
        except Exception as exc:  # network, disk or registry errors
            say(f"    Download failed: {exc}")
            say("    Check the internet connection and run the setup again. Finished downloads are kept.")
            return 1

    if args.reset:
        settings.reset()
    if args.answer_model:
        settings.save({"generator": args.answer_model})
    chosen = {it["role"]: it["name"] for it in items}
    picked = settings.chosen()
    by_hand = [f"{it['label'].lower()} {it['name']}" for it in items if it["role"] in picked]
    say("")
    say(f"Chosen by hand: {', '.join(by_hand)}. The other models follow this computer's hardware." if by_hand
        else "The models follow this computer's hardware.")

    say("\nTesting the models")
    ok = True
    gen = asyncio.run(ollama.test_generate(chosen["generator"]))
    ok &= gen.get("ok", False)
    say(f"  Answer model     {'ready' if gen.get('ok') else 'failed: ' + str(gen.get('error'))}"
        + (f", {gen['tokens_per_s']} tokens per second" if gen.get("tokens_per_s") else ""))
    for role, label in (("embedder", "Embedding model"), ("reranker", "Reranking model")):
        result = local_models.test(chosen[role], role)
        ok &= result.get("ok", False)
        detail = f", {result['per_second']} passages per second on {'the GPU' if result.get('device') in ('cuda', 'mps') else 'the processor'}" if result.get("ok") else ""
        say(f"  {label:16s} {'ready' if result.get('ok') else 'failed: ' + str(result.get('error'))}{detail}")

    say("")
    if ok:
        say("Setup complete. Start the app with the Interview Explorer shortcut, or run:")
        say("  uv run python -m backend --open")
        return 0
    say("Setup finished with a model that failed its test. Open Settings in the app to check it.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
