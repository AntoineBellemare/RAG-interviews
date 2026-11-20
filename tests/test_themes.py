from __future__ import annotations

import asyncio
import re

import numpy as np

from backend import config, projects
from backend.answer import llm
from backend.ingest import store
from backend.retrieval import index
from backend.runtime import local_models
from backend.themes import coding
from tests.test_retrieval import FIXTURES, _fake_vector


def _project(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "projects")
    monkeypatch.setattr(local_models, "encode_documents", lambda repo, texts, progress=None: np.vstack([_fake_vector(t) for t in texts]))
    p = projects.create_project("Themes")
    conn = projects.open_project(p["id"])
    for name in ("synthetic_whisperx.json", "synthetic_colon.txt"):
        store.import_transcript(conn, projects.uploads_dir(p["id"]), name, (FIXTURES / name).read_bytes())
    index.JOBS[p["id"]] = {"state": "running"}
    index.build(p["id"], "fake/embedder")
    return p["id"], conn


def test_propose_review_apply(tmp_path, monkeypatch):
    pid, conn = _project(tmp_path, monkeypatch)

    async def fake_json(model, messages, schema, **kw):
        system, user = messages[0]["content"], messages[1]["content"]
        if "build a codebook" in system:
            assert "spelling variation" in user
            return {"themes": [
                {"name": "Spelling and writing", "definition": "How words are written."},
                {"name": "Learning at home", "definition": "Words learned from family."},
            ]}
        if "Assign each numbered open code" in system:
            labels = re.findall(r"^(\d+)\. (.+)$", user.split("Open codes:")[1], re.M)
            return {"assignments": [{"n": int(n), "theme": 1 if "spell" in label else 2} for n, label in labels]}
        n = max(int(k) for k in re.findall(r"^\[(\d+)\]", user, re.M))
        if "apply a codebook" in system:
            k = int(re.search(r"(\d+)\. Spelling and writing", user).group(1))
            return {"passages": [{"n": i, "codes": [k] if "spell" in user.split(f"[{i}]")[1][:400].lower() or "wrote" in user.split(f"[{i}]")[1][:400].lower() else []} for i in range(1, n + 1)]}
        out = []
        for i in range(1, n + 1):
            chunk = user.split(f"[{i}]")[1][:400].lower()
            out.append({"n": i, "codes": ["spelling variation"] if "spell" in chunk or "wrote" in chunk or "write" in chunk else ["family words"]})
        return {"passages": out}

    monkeypatch.setattr(llm, "chat_json", fake_json)

    progress: dict = {}
    asyncio.run(coding._propose(pid, "fake", progress))
    view = coding.overview(conn)
    names = {c["name"]: c for c in view["codes"]}
    assert set(names) == {"Spelling and writing", "Learning at home"}
    assert all(c["status"] == "proposed" for c in view["codes"])
    assert names["Spelling and writing"]["total"] >= 2 and view["applied"] is False

    spelling = names["Spelling and writing"]["id"]
    detail = coding.code_passages(conn, spelling)
    assert detail["passages"] and all(p["source"] == "open" for p in detail["passages"])

    # The researcher rejects one assignment, adds a code and approves the codebook.
    rejected = detail["passages"][0]["id"]
    coding.set_assignment(conn, spelling, rejected, False)
    coding.save_code(conn, {"name": "Colour terms", "definition": "Words for colours."})
    coding.approve_all(conn)

    asyncio.run(coding._apply(pid, "fake", {}))
    view = coding.overview(conn)
    assert view["applied"] is True
    after = coding.code_passages(conn, spelling)
    assert any(p["id"] == rejected and p["accepted"] == 0 for p in after["passages"])  # the rejection holds
    counted = [p for p in after["passages"] if p["accepted"] != 0]
    assert counted and all(p["source"] == "applied" for p in counted)

    # Merging moves assignments to the target code.
    learning = next(c["id"] for c in view["codes"] if c["name"] == "Learning at home")
    coding.merge_codes(conn, learning, spelling)
    assert all(c["name"] != "Learning at home" for c in coding.overview(conn)["codes"])
    conn.close()
