"""HTTP API and static file server for the web interface."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from . import config, projects, settings, setup
from .answer import ask, llm, sweep
from .ingest import store
from .ingest.parse import SUPPORTED_EXTENSIONS, ParseError
from .retrieval import headers, index, lexicon, search
from .runtime import hardware, local_models, ollama
from .themes import coding

@asynccontextmanager
async def lifespan(_: FastAPI):
    models = settings.load()["models"]
    threading.Thread(target=local_models.warm, args=(models["embedder"], models["reranker"]), daemon=True).start()
    yield


app = FastAPI(title="RAG interviews", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)


def get_db(project_id: str) -> Iterator[sqlite3.Connection]:
    try:
        conn = projects.open_project(project_id)
    except projects.ProjectNotFound:
        raise HTTPException(404, "Project not found")
    try:
        yield conn
    finally:
        conn.close()


# Projects ------------------------------------------------------------------------


class ProjectIn(BaseModel):
    name: str


@app.get("/api/projects")
def list_projects() -> list[dict]:
    return projects.list_projects()


@app.post("/api/projects", status_code=201)
def create_project(body: ProjectIn) -> dict:
    try:
        return projects.create_project(body.name)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/projects/{project_id}")
def get_project(project_id: str, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return projects.get_project(project_id, conn)


# Interviews ----------------------------------------------------------------------


@app.get("/api/formats")
def formats() -> dict:
    return {"extensions": list(SUPPORTED_EXTENSIONS)}


@app.get("/api/projects/{project_id}/interviews")
def list_interviews(project_id: str, conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return store.list_interviews(conn)


@app.post("/api/projects/{project_id}/interviews")
async def upload_interviews(
    project_id: str,
    files: list[UploadFile] = File(...),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    uploads = projects.uploads_dir(project_id)
    results = []
    for f in files:
        data = await f.read()
        name = f.filename or "transcript"
        try:
            interview_id = store.import_transcript(conn, uploads, name, data)
            results.append({"file": name, "ok": True, "interview_id": interview_id})
        except ParseError as exc:
            results.append({"file": name, "ok": False, "error": str(exc)})
    return {"results": results}


def _interview_or_404(conn: sqlite3.Connection, interview_id: int) -> dict:
    try:
        return store.get_interview(conn, interview_id)
    except store.NotFound:
        raise HTTPException(404, "Interview not found")


@app.get("/api/projects/{project_id}/interviews/{interview_id}")
def get_interview(project_id: str, interview_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return _interview_or_404(conn, interview_id)


class InterviewPatch(BaseModel):
    title: str | None = None
    date: str | None = None
    notes: str | None = None


@app.patch("/api/projects/{project_id}/interviews/{interview_id}")
def patch_interview(
    project_id: str, interview_id: int, body: InterviewPatch, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    try:
        store.update_interview(conn, interview_id, body.model_dump())
    except store.NotFound:
        raise HTTPException(404, "Interview not found")
    return _interview_or_404(conn, interview_id)


@app.delete("/api/projects/{project_id}/interviews/{interview_id}", status_code=204)
def delete_interview(project_id: str, interview_id: int, conn: sqlite3.Connection = Depends(get_db)) -> None:
    try:
        store.delete_interview(conn, projects.uploads_dir(project_id), interview_id)
    except store.NotFound:
        raise HTTPException(404, "Interview not found")


class SpeakerIn(BaseModel):
    label: str
    role: str
    pseudonym: str


@app.put("/api/projects/{project_id}/interviews/{interview_id}/speakers")
def put_speakers(
    project_id: str, interview_id: int, body: list[SpeakerIn], conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    try:
        store.set_speakers(conn, interview_id, [s.model_dump() for s in body])
    except store.NotFound:
        raise HTTPException(404, "Interview not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return _interview_or_404(conn, interview_id)


class TurnPatch(BaseModel):
    speaker_label: str


@app.patch("/api/projects/{project_id}/interviews/{interview_id}/turns/{turn_id}")
def patch_turn(
    project_id: str,
    interview_id: int,
    turn_id: int,
    body: TurnPatch,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    try:
        store.reassign_turn(conn, interview_id, turn_id, body.speaker_label)
    except store.NotFound:
        raise HTTPException(404, "Turn not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True}


# System and models ---------------------------------------------------------------


@app.get("/api/features")
def features() -> dict:
    """Parts of the app that can be switched on or off (Themes is in testing)."""
    return {"themes": config.THEMES}


@app.get("/api/system")
async def system() -> dict:
    hw = hardware.detect()
    disk = hardware.system_disk_free_gb()
    runtime = await ollama.status()
    return {
        "system_disk_free_gb": round(disk, 1) if disk is not None else None,
        "low_disk_gb": llm.LOW_DISK_GB,
        "gpus": hw["gpus"],
        "gpu_problem": hw.get("gpu_problem"),
        "hardware": hardware.describe(hw),
        "recommendation": hardware.recommend_for(hw),
        "ollama": runtime,
        # Where each installed answer model runs on this computer: "gpu", "partial", "cpu" or "too-large".
        "fits": {m["name"].removesuffix(":latest"): hardware.fit(m["size"], hw) for m in runtime["models"]},
        "fit_labels": hardware.FIT_LABELS,
        "settings": settings.load(),
    }


# Setup ------------------------------------------------------------------------------


@app.get("/api/setup")
async def setup_overview() -> dict:
    """The computer, the model for each role, the answer models to choose from, and the setup run."""
    return await run_in_threadpool(setup.overview)


@app.get("/api/setup/status")
async def setup_status() -> dict:
    """Whether every model in use is on this computer (quick, local checks only)."""
    return await run_in_threadpool(setup.status)


@app.get("/api/setup/job")
def setup_job() -> dict | None:
    """Progress of the setup run, or null before the first run."""
    return setup.job()


class SetupIn(BaseModel):
    answer_model: str | None = None


@app.post("/api/setup/start")
async def setup_start(body: SetupIn) -> dict:
    """Download the missing models and test them all, in the background."""
    return await run_in_threadpool(setup.start, body.answer_model)


class ModelsIn(BaseModel):
    generator: str | None = None
    embedder: str | None = None
    reranker: str | None = None


@app.put("/api/settings/models")
def put_models(body: ModelsIn) -> dict:
    return settings.save(body.model_dump())


class ModelName(BaseModel):
    name: str


@app.post("/api/models/pull")
async def pull_model(body: ModelName) -> StreamingResponse:
    async def events():
        async for event in ollama.pull(body.name):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


class ModelTest(BaseModel):
    name: str
    role: str


@app.post("/api/models/test")
async def test_model(body: ModelTest) -> dict:
    if body.role in ("embedder", "reranker"):
        return await run_in_threadpool(local_models.test, body.name, body.role)
    return await ollama.test_generate(body.name)


async def _answer_model_info(current: dict) -> dict:
    """Why this answer model is in use, for the line on the Ask page."""
    hw = hardware.detect()
    model = current["models"]["generator"]
    installed = await run_in_threadpool(setup.ollama_installed)
    return {
        "auto": "generator" not in current["chosen"],
        "recommended": current["recommended"]["generator"],
        "hardware": hardware.describe(hw),
        "installed": model in installed,
        "fit": hardware.fit(installed.get(model), hw),
    }


@app.get("/api/answer-model")
async def answer_model_state() -> dict:
    """Whether the answer model sits in memory, is loading, or failed to load, and why it is in use."""
    current = settings.load()
    info = await _answer_model_info(current)
    state = await llm.load_state(current["models"]["generator"])
    if not info["installed"] and state["state"] != "ready":
        state.update(state="missing", error=None)
    return state | info


@app.post("/api/answer-model/load")
async def answer_model_load() -> dict:
    """Load the answer model in the background, so the first question starts at once."""
    current = settings.load()
    info = await _answer_model_info(current)
    if not info["installed"]:
        return await llm.load_state(current["models"]["generator"]) | info | {"state": "missing", "error": None}
    return await llm.preload(current["models"]["generator"]) | info


@app.get("/api/local-models")
def local_model_catalog() -> dict:
    current = settings.load()["models"]
    return local_models.catalog(extra=[current["embedder"]])


class RepoIn(BaseModel):
    repo: str


@app.post("/api/local-models/download")
def download_local_model(body: RepoIn) -> dict:
    if body.repo.count("/") != 1:
        raise HTTPException(400, "Expected a Hugging Face model name such as BAAI/bge-reranker-v2-m3")
    return local_models.start_download(body.repo)


# Search index ---------------------------------------------------------------------


@app.get("/api/projects/{project_id}/index")
def index_status(project_id: str, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return {"index": index.state(conn), "job": index.job(project_id)}


@app.post("/api/projects/{project_id}/index")
def build_index(project_id: str, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    embedder = settings.load()["models"]["embedder"]
    if local_models.local_path(embedder) is None:
        raise HTTPException(400, f"The embedding model {embedder} is not downloaded yet. Open Setup to download it.")
    return {"index": index.state(conn), "job": index.start(project_id, embedder)}


@app.post("/api/projects/{project_id}/index/context")
def write_passage_context(project_id: str, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    models = settings.load()["models"]
    if not index.state(conn)["passages"]:
        raise HTTPException(400, "Build the search index first.")
    return {"index": index.state(conn), "job": headers.start(project_id, models["generator"], models["embedder"])}


class SearchIn(BaseModel):
    query: str
    interview_ids: list[int] | None = None
    include_interviewer: bool = False
    k: int = 12
    use_dense: bool = True
    use_rerank: bool = True


@app.post("/api/projects/{project_id}/search")
def run_search(project_id: str, body: SearchIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    if not body.query.strip():
        raise HTTPException(400, "The question is empty")
    roles = ("participant", "other", "interviewer") if body.include_interviewer else ("participant", "other")
    return search.search(
        conn,
        project_id,
        body.query.strip(),
        interview_ids=body.interview_ids,
        roles=roles,
        k=max(1, min(body.k, 50)),
        use_dense=body.use_dense,
        use_rerank=body.use_rerank,
        reranker=settings.load()["models"]["reranker"],
    )


# Ask -------------------------------------------------------------------------------


class AskIn(BaseModel):
    question: str
    interview_ids: list[int] | None = None
    include_interviewer: bool = False


@app.post("/api/projects/{project_id}/ask")
async def ask_question(project_id: str, body: AskIn) -> StreamingResponse:
    try:
        projects.project_dir(project_id)
    except projects.ProjectNotFound:
        raise HTTPException(404, "Project not found")
    if not body.question.strip():
        raise HTTPException(400, "The question is empty")
    models = settings.load()["models"]

    async def events():
        try:
            async for event in ask.ask(
                project_id,
                body.question.strip(),
                model=models["generator"],
                reranker=models["reranker"],
                interview_ids=body.interview_ids,
                include_interviewer=body.include_interviewer,
            ):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except Exception as exc:  # report unexpected failures to the page instead of cutting the stream
            yield f"data: {json.dumps({'type': 'error', 'message': f'{exc.__class__.__name__}: {exc}'})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


class SweepIn(BaseModel):
    question: str
    interview_ids: list[int] | None = None


@app.post("/api/projects/{project_id}/sweep")
async def sweep_question(project_id: str, body: SweepIn) -> StreamingResponse:
    try:
        projects.project_dir(project_id)
    except projects.ProjectNotFound:
        raise HTTPException(404, "Project not found")
    if not body.question.strip():
        raise HTTPException(400, "The question is empty")
    model = settings.load()["models"]["generator"]

    async def events():
        try:
            async for event in sweep.sweep(project_id, body.question.strip(), model=model, interview_ids=body.interview_ids):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except Exception as exc:  # report unexpected failures to the page instead of cutting the stream
            yield f"data: {json.dumps({'type': 'error', 'message': f'{exc.__class__.__name__}: {exc}'})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/api/projects/{project_id}/queries")
def list_queries(project_id: str, conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return ask.history(conn)


@app.get("/api/projects/{project_id}/queries/{query_id}")
def get_query(project_id: str, query_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    item = ask.get_query(conn, query_id)
    if item is None:
        raise HTTPException(404, "Question not found")
    return item


class PinIn(BaseModel):
    pinned: bool


@app.patch("/api/projects/{project_id}/queries/{query_id}")
def pin_query(project_id: str, query_id: int, body: PinIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    with conn:
        if conn.execute("UPDATE queries SET pinned = ? WHERE id = ?", (int(body.pinned), query_id)).rowcount == 0:
            raise HTTPException(404, "Question not found")
    return {"ok": True}


@app.delete("/api/projects/{project_id}/queries/{query_id}", status_code=204)
def delete_query(project_id: str, query_id: int, conn: sqlite3.Connection = Depends(get_db)) -> None:
    with conn:
        if conn.execute("DELETE FROM queries WHERE id = ?", (query_id,)).rowcount == 0:
            raise HTTPException(404, "Question not found")


# Themes ----------------------------------------------------------------------------
# In testing: off unless RAG_THEMES=1 (see config.THEMES). Every route below answers 404 while off.


def _themes_on() -> None:
    if not config.THEMES:
        raise HTTPException(404, "Themes is turned off in this version.")


THEMES_ON = [Depends(_themes_on)]


@app.get("/api/projects/{project_id}/themes", dependencies=THEMES_ON)
def themes_overview(project_id: str, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return coding.overview(conn) | {"job": coding.JOBS.get(project_id)}


@app.post("/api/projects/{project_id}/themes/{step}", dependencies=THEMES_ON)
def themes_run(project_id: str, step: str, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    if step == "approve-all":
        coding.approve_all(conn)
        return coding.overview(conn) | {"job": coding.JOBS.get(project_id)}
    if step not in ("propose", "apply"):
        raise HTTPException(404, "Unknown step")
    if not index.state(conn)["passages"]:
        raise HTTPException(400, "Build the search index first.")
    if step == "apply" and not conn.execute("SELECT 1 FROM codes WHERE status = 'approved'").fetchone():
        raise HTTPException(400, "Approve at least one code before applying the codebook.")
    return {"job": coding.start(project_id, step, settings.load()["models"]["generator"])}


class CodeIn(BaseModel):
    name: str
    definition: str = ""
    status: str | None = None


@app.post("/api/projects/{project_id}/codes", status_code=201, dependencies=THEMES_ON)
def add_code(project_id: str, body: CodeIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    try:
        coding.save_code(conn, body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return coding.overview(conn)


@app.put("/api/projects/{project_id}/codes/{code_id}", dependencies=THEMES_ON)
def update_code(project_id: str, code_id: int, body: CodeIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    try:
        coding.save_code(conn, body.model_dump(), code_id)
    except LookupError:
        raise HTTPException(404, "Code not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return coding.overview(conn)


@app.delete("/api/projects/{project_id}/codes/{code_id}", dependencies=THEMES_ON)
def remove_code(project_id: str, code_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    try:
        coding.delete_code(conn, code_id)
    except LookupError:
        raise HTTPException(404, "Code not found")
    return coding.overview(conn)


class MergeIn(BaseModel):
    into: int


@app.post("/api/projects/{project_id}/codes/{code_id}/merge", dependencies=THEMES_ON)
def merge_code(project_id: str, code_id: int, body: MergeIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    try:
        coding.merge_codes(conn, code_id, body.into)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return coding.overview(conn)


@app.get("/api/projects/{project_id}/codes/{code_id}/passages", dependencies=THEMES_ON)
def code_passages(project_id: str, code_id: int, interview_id: int | None = None, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return coding.code_passages(conn, code_id, interview_id)


class AssignmentIn(BaseModel):
    accepted: bool


@app.put("/api/projects/{project_id}/codes/{code_id}/passages/{passage_id}", dependencies=THEMES_ON)
def set_assignment(project_id: str, code_id: int, passage_id: int, body: AssignmentIn, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    try:
        coding.set_assignment(conn, code_id, passage_id, body.accepted)
    except LookupError:
        raise HTTPException(404, "Passage not found")
    return {"ok": True}


# Lexicon ---------------------------------------------------------------------------


class LexiconIn(BaseModel):
    canonical: str
    variants: list[str] = []
    gloss: str = ""
    category: str = ""
    notes: str = ""


@app.get("/api/projects/{project_id}/lexicon")
def get_lexicon(project_id: str, conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return lexicon.list_entries(conn)


@app.post("/api/projects/{project_id}/lexicon", status_code=201)
def add_term(project_id: str, body: LexiconIn, conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    try:
        lexicon.save_entry(conn, body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return lexicon.list_entries(conn)


@app.put("/api/projects/{project_id}/lexicon/{term_id}")
def update_term(project_id: str, term_id: int, body: LexiconIn, conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    try:
        lexicon.save_entry(conn, body.model_dump(), term_id)
    except lexicon.NotFound:
        raise HTTPException(404, "Term not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return lexicon.list_entries(conn)


@app.delete("/api/projects/{project_id}/lexicon/{term_id}")
def delete_term(project_id: str, term_id: int, conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    try:
        lexicon.delete_entry(conn, term_id)
    except lexicon.NotFound:
        raise HTTPException(404, "Term not found")
    return lexicon.list_entries(conn)


@app.get("/api/projects/{project_id}/lexicon/{term_id}/counts")
def term_counts(project_id: str, term_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    return lexicon.term_counts(conn, term_id)


@app.get("/api/projects/{project_id}/lexicon-tools/variants")
def find_variants(project_id: str, term: str, conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return lexicon.find_variants(conn, term)


@app.get("/api/projects/{project_id}/concordance")
def get_concordance(
    project_id: str, term: str | None = None, entry_id: int | None = None, conn: sqlite3.Connection = Depends(get_db)
) -> dict:
    try:
        return lexicon.concordance(conn, term=term, entry_id=entry_id)
    except lexicon.NotFound:
        raise HTTPException(404, "Term not found")


@app.get("/api/projects/{project_id}/lexicon-tools/candidates")
def lexicon_candidates(project_id: str, conn: sqlite3.Connection = Depends(get_db)) -> list[dict]:
    return lexicon.candidates(conn)


# Web interface ---------------------------------------------------------------------


@app.get("/{path:path}", include_in_schema=False)
def frontend(path: str) -> FileResponse:
    if path.startswith("api/"):
        raise HTTPException(404, "Not found")
    dist = config.FRONTEND_DIST.resolve()
    if not (dist / "index.html").exists():
        raise HTTPException(
            503, "The web interface is not built yet. Run `npm run build` in the frontend folder."
        )
    target = (dist / path).resolve()
    if path and target.is_file() and dist in target.parents:
        return FileResponse(target)
    # index.html names the current build's assets, so browsers must revalidate it.
    return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
