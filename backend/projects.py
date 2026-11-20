"""Projects: one folder per corpus, holding project.db and the uploaded files."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from pathlib import Path

from . import config, db

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


class ProjectNotFound(LookupError):
    pass


def slugify(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    return slug[:64] or "project"


def project_dir(project_id: str) -> Path:
    if not _ID_RE.match(project_id):
        raise ProjectNotFound(project_id)
    path = config.DATA_DIR / project_id
    if not (path / "project.db").exists():
        raise ProjectNotFound(project_id)
    return path


def uploads_dir(project_id: str) -> Path:
    path = project_dir(project_id) / "uploads"
    path.mkdir(exist_ok=True)
    return path


def open_project(project_id: str) -> sqlite3.Connection:
    return db.connect(project_dir(project_id) / "project.db")


def _summary(project_id: str, conn: sqlite3.Connection) -> dict:
    name = conn.execute("SELECT value FROM meta WHERE key = 'name'").fetchone()
    count = conn.execute("SELECT COUNT(*) FROM interviews").fetchone()[0]
    return {"id": project_id, "name": name[0] if name else project_id, "interviews": count}


def list_projects() -> list[dict]:
    if not config.DATA_DIR.exists():
        return []
    out = []
    for path in sorted(config.DATA_DIR.iterdir()):
        if path.is_dir() and (path / "project.db").exists() and _ID_RE.match(path.name):
            conn = db.connect(path / "project.db")
            try:
                out.append(_summary(path.name, conn))
            finally:
                conn.close()
    return out


def create_project(name: str) -> dict:
    name = name.strip()
    if not name:
        raise ValueError("Project name is empty")
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    base = slugify(name)
    project_id, n = base, 2
    while (config.DATA_DIR / project_id).exists():
        project_id = f"{base[:60]}-{n}"
        n += 1
    path = config.DATA_DIR / project_id
    (path / "uploads").mkdir(parents=True)
    conn = db.connect(path / "project.db")
    try:
        conn.execute("INSERT INTO meta (key, value) VALUES ('name', ?)", (name,))
        conn.commit()
        return _summary(project_id, conn)
    finally:
        conn.close()


def get_project(project_id: str, conn: sqlite3.Connection) -> dict:
    return _summary(project_id, conn)
