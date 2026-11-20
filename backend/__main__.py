"""Start the application: `uv run python -m backend [--open]`."""

import argparse
import socket
import threading
import time
import webbrowser

import httpx
import uvicorn

from . import config


def _open_when_ready(url: str) -> None:
    """Open the app once it answers: the Setup page while models are missing, else the start page."""
    for _ in range(120):
        try:
            if httpx.get(f"{url}/api/formats", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    else:
        return
    try:
        ready = httpx.get(f"{url}/api/setup/status", timeout=30).json().get("ready", True)
    except (httpx.HTTPError, ValueError):
        ready = True
    webbrowser.open(url if ready else f"{url}/setup")


def _free_port(first: int, tries: int = 20) -> int:
    for port in range(first, first + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((config.HOST, port))
                return port
            except OSError:
                continue
    return first


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m backend", description="Start Interview Explorer.")
    parser.add_argument("--open", action="store_true", help="open the app in the browser once it is ready")
    parser.add_argument("--port", type=int, help=f"port to serve on (default {config.PORT}, or the next free one)")
    args = parser.parse_args()
    port = args.port or _free_port(config.PORT)
    if port != (args.port or config.PORT):
        print(f"Port {config.PORT} is taken by another program, so the app uses port {port}.")

    from .setup import ollama_version, start_ollama  # light imports, no models load here

    if not ollama_version():
        print("Ollama is not running. Starting it...")
        if not start_ollama():
            print("Ollama did not start. Answers need it. Search and browsing work without it.")
    from .answer.llm import LOW_DISK_GB
    from .runtime.hardware import system_disk_free_gb

    disk = system_disk_free_gb()
    if disk is not None and disk < LOW_DISK_GB:
        print(
            f"Warning: the system drive has only {disk:.1f} GB free. The answer model can fail to load "
            f"for lack of memory. Free {LOW_DISK_GB} GB or more there."
        )
    if not (config.FRONTEND_DIST / "index.html").exists():
        print("The web interface (frontend/dist) is missing. Build it with: cd frontend && npm install && npm run build")

    url = f"http://{config.HOST}:{port}"
    print(f"Interview Explorer runs at {url}")
    if args.open:
        threading.Thread(target=_open_when_ready, args=(url,), daemon=True).start()
    uvicorn.run("backend.api:app", host=config.HOST, port=port)


if __name__ == "__main__":
    main()
