"""Load the synthetic interviews into a project through the running app.

Creates the project, uploads the transcripts, confirms speaker roles, builds the search
index, adds a demo lexicon and writes passage context with the answer model.
Start the app first (uv run python -m backend), then:

    uv run python examples/load_example.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import httpx

API = "http://127.0.0.1:8000/api"
HERE = Path(__file__).parent / "synthetic-interviews"
NAME = "Example (synthetic interviews)"

# Demo lexicon: common dictionary glosses, for trying the lexicon features.
LEXICON = [
    ("Wakȟáŋ Tȟáŋka", ["Wakan Tanka"], "Great Spirit; Great Mystery", "sacred term"),
    ("wakȟáŋ", ["wakan"], "sacred; holy; mysterious (common translations)", "concept"),
    ("Mitákuye Oyás'iŋ", ["Mitakuye Oyasin"], "all my relatives", "phrase"),
    ("čhaŋnúŋpa", ["chanunpa", "canunpa"], "pipe", "sacred object"),
    ("thiyóšpaye", ["tiyospaye"], "extended family; kin group", "kinship"),
    ("uŋčí", ["unci"], "grandmother", "kinship"),
    ("Tȟuŋkášila", ["tunkasila"], "grandfather", "kinship"),
    ("wičháȟpi", ["wichahpi", "wicahpi"], "star", "symbol"),
    ("Ȟe Sápa", ["He Sapa", "Paha Sapa"], "Black Hills", "place"),
    ("Lakȟóta", ["Lakota"], "the people and their language", "name"),
    ("sápa", ["sapa"], "black", "colour"),
    ("lúta", ["luta"], "red", "colour"),
    ("zí", [], "yellow", "colour"),
    ("ská", ["ska"], "white", "colour"),
    ("tȟó", [], "blue; green", "colour"),
    ("wiyóȟpeyata", ["wiyohpeyata"], "west", "direction"),
    ("wazíyata", ["waziyata"], "north", "direction"),
    ("wiyóȟiyaŋpata", ["wiyohiyanpata"], "east", "direction"),
    ("itókaǧata", ["itokagata"], "south", "direction"),
]


def wait_for_job(client: httpx.Client, pid: str, label: str) -> None:
    last = None
    while True:
        job = client.get(f"/projects/{pid}/index").json()["job"]
        if not job:
            return
        line = f"  {job['step']} {job['done']}/{job['total']}" if job["total"] else f"  {job['step']}"
        if line != last:
            print(line, flush=True)
            last = line
        if job["state"] == "done":
            return
        if job["state"] == "error":
            sys.exit(f"{label} failed: {job['error']}")
        time.sleep(2)


def main() -> None:
    client = httpx.Client(base_url=API, timeout=httpx.Timeout(30, read=300))
    existing = [p for p in client.get("/projects").json() if p["name"] == NAME]
    if existing:
        sys.exit(f"The project “{NAME}” exists already ({existing[0]['id']}). Remove its folder in projects/ to reload it.")
    pid = client.post("/projects", json={"name": NAME}).json()["id"]
    print(f"Project {pid}")

    files = sorted(HERE.glob("I-*.json"))
    upload = client.post(
        f"/projects/{pid}/interviews",
        files=[("files", (f.name, f.read_bytes(), "application/json")) for f in files],
    ).json()
    for r in upload["results"]:
        print(f"  {'ok ' if r['ok'] else 'ERR'} {r['file']} {r.get('error') or ''}")

    print("Speaker roles")
    for item in client.get(f"/projects/{pid}/interviews").json():
        detail = client.get(f"/projects/{pid}/interviews/{item['id']}").json()
        speakers = detail["speakers"]
        # In the interpreted interview the elder's turns carry "[speaks in Lakota]"; the other non-interviewer is the interpreter.
        bracketed = {s["label"]: sum("[" in t["text"] for t in detail["turns"] if t["speaker_label"] == s["label"]) for s in speakers}
        if "interpreter" in item["source_file"].lower() or "_with_interpreter" in item["source_file"]:
            others = [s for s in speakers if s["role"] != "interviewer"]
            elder = max(others, key=lambda s: bracketed[s["label"]])
            for s in others:
                if s is not elder:
                    s["role"], s["pseudonym"] = "other", f"TR{item['number']}"
                else:
                    s["pseudonym"] = f"P{item['number']}"
        client.put(
            f"/projects/{pid}/interviews/{item['id']}/speakers",
            json=[{"label": s["label"], "role": s["role"], "pseudonym": s["pseudonym"]} for s in speakers],
        )
        roles = ", ".join(f"{s['label']}={s['pseudonym']} ({s['role']})" for s in speakers)
        print(f"  {item['code']} {item['title']}: {roles}")

    print("Lexicon")
    for canonical, variants, gloss, category in LEXICON:
        client.post(f"/projects/{pid}/lexicon", json={"canonical": canonical, "variants": variants, "gloss": gloss, "category": category, "notes": "Demo entry"})
    print(f"  {len(LEXICON)} terms")

    print("Search index")
    client.post(f"/projects/{pid}/index")
    wait_for_job(client, pid, "Index")

    print("Passage context (answer model)")
    client.post(f"/projects/{pid}/index/context")
    wait_for_job(client, pid, "Passage context")

    state = client.get(f"/projects/{pid}/index").json()["index"]
    print(f"Ready: {state['passages']} passages, {state['with_context']} with context. Open http://127.0.0.1:8000/p/{pid}/ask")


if __name__ == "__main__":
    main()
