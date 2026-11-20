from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import config

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "projects")
    from backend.api import app

    return TestClient(app)


def _upload(client, project_id: str, *names: str) -> dict:
    files = [("files", (n, (FIXTURES / n).read_bytes())) for n in names]
    resp = client.post(f"/api/projects/{project_id}/interviews", files=files)
    assert resp.status_code == 200
    return resp.json()


def test_project_upload_speakers_and_reassign(client):
    resp = client.post("/api/projects", json={"name": "Lakota symbols"})
    assert resp.status_code == 201
    project = resp.json()
    assert project["id"] == "lakota-symbols"
    pid = project["id"]

    result = _upload(client, pid, "synthetic_whisperx.json", "synthetic_colon.txt")
    assert [r["ok"] for r in result["results"]] == [True, True]

    interviews = client.get(f"/api/projects/{pid}/interviews").json()
    assert [i["code"] for i in interviews] == ["I-01", "I-02"]
    assert interviews[0]["status"] == "needs_speakers"

    first = client.get(f"/api/projects/{pid}/interviews/{interviews[0]['id']}").json()
    roles = {s["label"]: (s["role"], s["pseudonym"]) for s in first["speakers"]}
    # SPEAKER_00 asks the questions, the two others answer.
    assert roles == {
        "SPEAKER_00": ("interviewer", "INT"),
        "SPEAKER_01": ("participant", "P1a"),
        "SPEAKER_02": ("participant", "P1b"),
    }
    assert first["duration_s"] == 52.0
    assert first["speakers"][0]["stats"]["question_share"] > 0.5

    second = client.get(f"/api/projects/{pid}/interviews/{interviews[1]['id']}").json()
    assert {s["label"]: s["role"] for s in second["speakers"]} == {
        "Interviewer": "interviewer",
        "Person 2": "participant",
    }

    speakers = [
        {"label": "SPEAKER_00", "role": "interviewer", "pseudonym": "INT"},
        {"label": "SPEAKER_01", "role": "participant", "pseudonym": "P1"},
        {"label": "SPEAKER_02", "role": "participant", "pseudonym": "P2"},
    ]
    updated = client.put(f"/api/projects/{pid}/interviews/{first['id']}/speakers", json=speakers).json()
    assert updated["status"] == "ready"

    turn = first["turns"][1]
    resp = client.patch(
        f"/api/projects/{pid}/interviews/{first['id']}/turns/{turn['id']}", json={"speaker_label": "SPEAKER_02"}
    )
    assert resp.status_code == 200
    resp = client.patch(
        f"/api/projects/{pid}/interviews/{first['id']}/turns/{turn['id']}", json={"speaker_label": "NOPE"}
    )
    assert resp.status_code == 400

    assert client.delete(f"/api/projects/{pid}/interviews/{first['id']}").status_code == 204
    assert len(client.get(f"/api/projects/{pid}/interviews").json()) == 1


def test_bad_file_reports_error(client):
    pid = client.post("/api/projects", json={"name": "Test"}).json()["id"]
    files = [("files", ("notes.pdf", b"%PDF"))]
    result = client.post(f"/api/projects/{pid}/interviews", files=files).json()
    assert result["results"][0]["ok"] is False
    assert "Unsupported" in result["results"][0]["error"]


def test_unknown_project_and_traversal(client):
    assert client.get("/api/projects/missing/interviews").status_code == 404
    assert client.get("/api/projects/..%2F..%2Fetc/interviews").status_code == 404
