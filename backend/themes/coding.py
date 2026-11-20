"""LLM-assisted thematic coding with a researcher-validated codebook.

1. propose: open coding (1 to 4 short codes per participant passage), then consolidation of
   the open codes into 8 to 15 proposed themes with definitions. Open codes map to themes
   through aliases, which gives a first heatmap at once.
2. review: the researcher renames, defines, merges, deletes, adds and approves codes.
3. apply: deductive coding of every passage with the approved codebook.

Assignments live in `coding`, keyed by passage text hash, so they survive index rebuilds.
A researcher's rejection of an assignment (accepted = 0) persists across later runs.
"""

from __future__ import annotations

import asyncio
import re
import threading
import time
from collections import Counter, defaultdict


from .. import db, projects
from ..answer import llm
from ..retrieval.headers import text_hash

JOBS: dict[str, dict] = {}
BATCH = 20
MIN_WORDS = 3  # passages shorter than this, outside [bracketed] notes, are left out of coding

OPEN_SCHEMA = {
    "type": "object",
    "properties": {
        "passages": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"n": {"type": "integer"}, "codes": {"type": "array", "items": {"type": "string"}}},
                "required": ["n", "codes"],
            },
        }
    },
    "required": ["passages"],
}
OPEN_SYSTEM = """You code passages from research interviews about the linguistic aspects of Lakota symbols, as in
qualitative thematic analysis. For each numbered passage give 1 to 4 short codes of 2 to 5 words, naming what the
participant talks about: a topic, an experience, or a view on language. Describe content, staying close to what is
said. Reuse the same wording for the same idea across passages.{seeds} Reply with JSON only."""

CONSOLIDATE_SCHEMA = {
    "type": "object",
    "properties": {
        "themes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "definition": {"type": "string"}},
                "required": ["name", "definition"],
            },
        }
    },
    "required": ["themes"],
}
CONSOLIDATE_SYSTEM = """You build a codebook from open codes produced while coding interviews about the linguistic
aspects of Lakota symbols. Propose 8 to 15 themes that together cover the open codes. Each theme has a short name of 2
to 5 words and a one-sentence definition of which passages it covers. Themes stay distinct from one another.{seeds}
Reply with JSON only."""

ASSIGN_BATCH = 60
ASSIGN_SCHEMA = {
    "type": "object",
    "properties": {
        "assignments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"n": {"type": "integer"}, "theme": {"type": "integer"}},
                "required": ["n", "theme"],
            },
        }
    },
    "required": ["assignments"],
}
ASSIGN_SYSTEM = """Assign each numbered open code to the one theme it fits best, by theme number. Use 0 when no theme
fits. Reply with JSON only."""


async def _json_retry(model: str, messages: list[dict], schema: dict, attempts: int = 2) -> dict:
    for attempt in range(attempts):
        try:
            return await llm.chat_json(model, messages, schema, timeout=1800)
        except llm.LLMError:
            if attempt == attempts - 1:
                raise
    return {}

APPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "passages": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"n": {"type": "integer"}, "codes": {"type": "array", "items": {"type": "integer"}}},
                "required": ["n", "codes"],
            },
        }
    },
    "required": ["passages"],
}
APPLY_SYSTEM = """You apply a codebook to passages from interviews about the linguistic aspects of Lakota symbols.
The codebook entries are numbered and defined. For each numbered passage, list the numbers of the codes that clearly
apply, from 0 to 3, judging strictly by the definitions. An empty list is fine. Reply with JSON only."""


# Reading ---------------------------------------------------------------------------------


def _participant_passages(conn) -> list[dict]:
    rows = conn.execute(
        """SELECT p.id, p.interview_id, p.question, p.text, i.code, COALESCE(s.pseudonym, p.speaker_label) AS pseudonym
           FROM passages p JOIN interviews i ON i.id = p.interview_id
           LEFT JOIN speakers s ON s.interview_id = p.interview_id AND s.label = p.speaker_label
           WHERE p.role != 'interviewer' ORDER BY i.number, p.id"""
    ).fetchall()
    out = []
    for r in rows:
        # Placeholders such as "[speaks in Lakota]" and one-word replies carry nothing to code.
        if len(re.sub(r"\[[^\]]*\]", " ", r["text"]).split()) < MIN_WORDS:
            continue
        item = dict(r)
        item["hash"] = text_hash(r["question"], r["text"])
        out.append(item)
    return out


def _applied(conn) -> bool:
    return db.get_meta(conn, "coding_applied") == "1"


def overview(conn) -> dict:
    """Codes with passage counts per interview, for the heatmap."""
    passages = _participant_passages(conn)
    by_hash = defaultdict(list)
    for p in passages:
        by_hash[p["hash"]].append(p)
    applied = _applied(conn)
    sources = ("applied", "researcher") if applied else ("open", "researcher")
    counts: dict[int, Counter] = defaultdict(Counter)
    coded_hashes = set()
    for code_id, h in conn.execute(
        f"SELECT code_id, text_hash FROM coding WHERE (accepted IS NULL OR accepted = 1) AND source IN ({','.join('?' * len(sources))})",
        sources,
    ):
        for p in by_hash.get(h, []):
            counts[code_id][p["interview_id"]] += 1
            coded_hashes.add(h)
    codes = []
    for r in conn.execute("SELECT * FROM codes ORDER BY status DESC, name COLLATE NOCASE"):
        c = dict(r)
        c["by_interview"] = dict(counts.get(r["id"], {}))
        c["total"] = sum(c["by_interview"].values())
        codes.append(c)
    per_interview = Counter(p["interview_id"] for p in passages)
    interviews = [
        {"id": r["id"], "code": r["code"], "title": r["title"], "passages": per_interview.get(r["id"], 0)}
        for r in conn.execute("SELECT id, code, title FROM interviews ORDER BY number")
    ]
    return {
        "codes": codes,
        "interviews": interviews,
        "applied": applied,
        "coded": len({p["id"] for h in coded_hashes for p in by_hash[h]}),
        "passages": len(passages),
        "open_codes": conn.execute("SELECT COUNT(DISTINCT label) FROM open_codes").fetchone()[0],
    }


def code_passages(conn, code_id: int, interview_id: int | None = None) -> dict:
    applied = _applied(conn)
    sources = ("applied", "researcher") if applied else ("open", "researcher")
    rows = {
        h: (src, acc, why)
        for h, src, acc, why in conn.execute(
            f"SELECT text_hash, source, accepted, rationale FROM coding WHERE code_id = ? AND source IN ({','.join('?' * len(sources))})",
            (code_id, *sources),
        )
    }
    out = []
    for p in _participant_passages(conn):
        if p["hash"] in rows and (interview_id is None or p["interview_id"] == interview_id):
            src, acc, why = rows[p["hash"]]
            turns = conn.execute("SELECT turn_first, turn_last, start_s FROM passages WHERE id = ?", (p["id"],)).fetchone()
            out.append(p | dict(turns) | {"source": src, "accepted": acc, "rationale": why})
    ids = [p["id"] for p in out if p["accepted"] != 0]
    terms: list = []
    if ids:
        marks = ",".join("?" * len(ids))
        terms = [
            [r[0], r[1]]
            for r in conn.execute(
                f"""SELECT l.canonical, COUNT(*) FROM term_hits h JOIN lexicon l ON l.id = h.term_id
                    WHERE h.passage_id IN ({marks}) GROUP BY l.id ORDER BY 2 DESC LIMIT 12""",
                ids,
            )
        ]
    return {"passages": out, "terms": terms}


# Codebook edits --------------------------------------------------------------------------


def save_code(conn, data: dict, code_id: int | None = None) -> None:
    name = " ".join(str(data.get("name", "")).split())
    if not name:
        raise ValueError("The code name is empty")
    definition = " ".join(str(data.get("definition", "")).split())
    status = data.get("status") if data.get("status") in ("proposed", "approved") else None
    try:
        with conn:
            if code_id is None:
                conn.execute(
                    "INSERT INTO codes (name, definition, status, seed) VALUES (?, ?, ?, 1)",
                    (name, definition, status or "approved"),
                )
            else:
                cur = conn.execute(
                    "UPDATE codes SET name = ?, definition = ?, status = COALESCE(?, status) WHERE id = ?",
                    (name, definition, status, code_id),
                )
                if cur.rowcount == 0:
                    raise LookupError(code_id)
    except Exception as exc:
        if "UNIQUE" in str(exc):
            raise ValueError(f"A code named “{name}” exists already") from exc
        raise


def approve_all(conn) -> None:
    with conn:
        conn.execute("UPDATE codes SET status = 'approved'")


def delete_code(conn, code_id: int) -> None:
    with conn:
        if conn.execute("DELETE FROM codes WHERE id = ?", (code_id,)).rowcount == 0:
            raise LookupError(code_id)


def merge_codes(conn, source_id: int, target_id: int) -> None:
    if source_id == target_id:
        raise ValueError("A code cannot merge into itself")
    with conn:
        conn.execute(
            """INSERT OR IGNORE INTO coding (text_hash, code_id, source, rationale, accepted)
               SELECT text_hash, ?, source, rationale, accepted FROM coding WHERE code_id = ?""",
            (target_id, source_id),
        )
        conn.execute("UPDATE code_aliases SET code_id = ? WHERE code_id = ?", (target_id, source_id))
        conn.execute("DELETE FROM codes WHERE id = ?", (source_id,))


def set_assignment(conn, code_id: int, passage_id: int, accepted: bool) -> None:
    row = conn.execute("SELECT question, text FROM passages WHERE id = ?", (passage_id,)).fetchone()
    if row is None:
        raise LookupError(passage_id)
    h = text_hash(row["question"], row["text"])
    with conn:
        # Any decision makes the assignment the researcher's, visible and kept in every later run.
        cur = conn.execute(
            "UPDATE coding SET accepted = ?, source = 'researcher' WHERE text_hash = ? AND code_id = ?",
            (int(accepted), h, code_id),
        )
        if cur.rowcount == 0 and accepted:
            conn.execute(
                "INSERT INTO coding (text_hash, code_id, source, accepted) VALUES (?, ?, 'researcher', 1)", (h, code_id)
            )


# Model passes ----------------------------------------------------------------------------


def _listing(batch: list[dict]) -> str:
    parts = []
    for n, p in enumerate(batch, start=1):
        q = f"Interviewer asked: {' '.join(p['question'].split()[:40])}\n" if p["question"] else ""
        parts.append(f"[{n}] {p['pseudonym']} ({p['code']})\n{q}{p['pseudonym']} said: {p['text']}")
    return "\n\n".join(parts)


async def _propose(project_id: str, model: str, progress: dict) -> None:
    conn = projects.open_project(project_id)
    try:
        passages = _participant_passages(conn)
        done_hashes = {r[0] for r in conn.execute("SELECT DISTINCT text_hash FROM open_codes")}
        todo = [p for p in passages if p["hash"] not in done_hashes]
        seeds = [dict(r) for r in conn.execute("SELECT name, definition FROM codes WHERE seed = 1")]
        seed_text = (
            " When they fit, use the researcher's codes: " + "; ".join(s["name"] for s in seeds) + "."
            if seeds else ""
        )
        progress.update(step="Open coding", done=0, total=len(todo))
        for start in range(0, len(todo), BATCH):
            batch = todo[start : start + BATCH]
            result = await llm.chat_json(
                model,
                [{"role": "system", "content": OPEN_SYSTEM.format(seeds=seed_text)}, {"role": "user", "content": _listing(batch)}],
                OPEN_SCHEMA,
                timeout=900,
            )
            rows = []
            for item in result.get("passages", []):
                n = item.get("n")
                if isinstance(n, int) and 1 <= n <= len(batch):
                    for label in (item.get("codes") or [])[:4]:
                        label = " ".join(str(label).lower().split())
                        if label:
                            rows.append((batch[n - 1]["hash"], label))
            with conn:
                conn.executemany("INSERT OR IGNORE INTO open_codes (text_hash, label) VALUES (?, ?)", rows)
            progress.update(done=min(start + BATCH, len(todo)))

        progress.update(step="Grouping codes into themes", done=0, total=0)
        counts = Counter(r[0] for r in conn.execute("SELECT label FROM open_codes"))
        listing = "\n".join(f"{label} ({n})" for label, n in counts.most_common())
        seed_note = (
            " Keep these researcher codes as themes, with these names: "
            + "; ".join(f"{s['name']} ({s['definition']})" if s["definition"] else s["name"] for s in seeds) + "."
            if seeds else ""
        )
        result = await _json_retry(
            model,
            [{"role": "system", "content": CONSOLIDATE_SYSTEM.format(seeds=seed_note)},
             {"role": "user", "content": f"Open codes with the number of passages:\n\n{listing}"}],
            CONSOLIDATE_SCHEMA,
        )
        themes = [
            {"name": " ".join(str(t.get("name", "")).split()), "definition": " ".join(str(t.get("definition", "")).split())}
            for t in result.get("themes", [])
        ]
        themes = [t for t in themes if t["name"]]
        if not themes:
            raise ValueError("The model proposed no themes")

        # Assign open codes to themes by number, in batches: short integer replies stay well formed.
        labels = [label for label, _ in counts.most_common()]
        book = "\n".join(f"{k}. {t['name']}: {t['definition']}" for k, t in enumerate(themes, start=1))
        assignment: dict[str, int] = {}
        progress.update(step="Assigning codes to themes", done=0, total=len(labels))
        for start in range(0, len(labels), ASSIGN_BATCH):
            chunk = labels[start : start + ASSIGN_BATCH]
            listing = "\n".join(f"{n}. {label}" for n, label in enumerate(chunk, start=1))
            reply = await _json_retry(
                model,
                [{"role": "system", "content": ASSIGN_SYSTEM},
                 {"role": "user", "content": f"Themes:\n{book}\n\nOpen codes:\n{listing}"}],
                ASSIGN_SCHEMA,
            )
            for item in reply.get("assignments", []):
                n, k = item.get("n"), item.get("theme")
                if isinstance(n, int) and isinstance(k, int) and 1 <= n <= len(chunk) and 1 <= k <= len(themes):
                    assignment[chunk[n - 1]] = k
            progress.update(done=min(start + ASSIGN_BATCH, len(labels)))

        with conn:
            # A new proposal replaces earlier proposed codes; approved and researcher codes stay.
            conn.execute("DELETE FROM codes WHERE status = 'proposed' AND seed = 0")
            conn.execute("DELETE FROM code_aliases")
            conn.execute("DELETE FROM coding WHERE source = 'open'")
            existing = {r["name"].lower(): r["id"] for r in conn.execute("SELECT id, name FROM codes")}
            theme_ids = []
            for theme in themes:
                code_id = existing.get(theme["name"].lower())
                if code_id is None:
                    code_id = conn.execute(
                        "INSERT INTO codes (name, definition, status) VALUES (?, ?, 'proposed')",
                        (theme["name"], theme["definition"]),
                    ).lastrowid
                    existing[theme["name"].lower()] = code_id
                theme_ids.append(code_id)
            conn.executemany(
                "INSERT OR REPLACE INTO code_aliases (label, code_id) VALUES (?, ?)",
                [(label, theme_ids[k - 1]) for label, k in assignment.items()],
            )
            conn.execute(
                """INSERT OR IGNORE INTO coding (text_hash, code_id, source)
                   SELECT o.text_hash, a.code_id, 'open' FROM open_codes o JOIN code_aliases a ON a.label = o.label"""
            )
            db.set_meta(conn, "coding_applied", "0")
    finally:
        conn.close()


async def _apply(project_id: str, model: str, progress: dict) -> None:
    conn = projects.open_project(project_id)
    try:
        codes = [dict(r) for r in conn.execute("SELECT id, name, definition FROM codes WHERE status = 'approved' ORDER BY name")]
        if not codes:
            raise ValueError("Approve at least one code before applying the codebook")
        book = "\n".join(f"{n}. {c['name']}: {c['definition']}" for n, c in enumerate(codes, start=1))
        passages = _participant_passages(conn)
        rejected = {(h, c) for h, c in conn.execute("SELECT text_hash, code_id FROM coding WHERE accepted = 0")}
        with conn:
            conn.execute("DELETE FROM coding WHERE source = 'applied' AND accepted IS NULL")
        progress.update(step="Applying the codebook", done=0, total=len(passages))
        for start in range(0, len(passages), BATCH):
            batch = passages[start : start + BATCH]
            result = await llm.chat_json(
                model,
                [{"role": "system", "content": APPLY_SYSTEM},
                 {"role": "user", "content": f"Codebook:\n{book}\n\nPassages:\n\n{_listing(batch)}"}],
                APPLY_SCHEMA,
                timeout=900,
            )
            rows = []
            for item in result.get("passages", []):
                n = item.get("n")
                if not (isinstance(n, int) and 1 <= n <= len(batch)):
                    continue
                for k in (item.get("codes") or [])[:3]:
                    if isinstance(k, int) and 1 <= k <= len(codes):
                        pair = (batch[n - 1]["hash"], codes[k - 1]["id"])
                        if pair not in rejected:
                            rows.append(pair)
            with conn:
                # A pair proposed by open coding becomes an applied assignment; researcher decisions stay.
                conn.executemany(
                    """INSERT INTO coding (text_hash, code_id, source) VALUES (?, ?, 'applied')
                       ON CONFLICT(text_hash, code_id) DO UPDATE SET source = 'applied' WHERE coding.source = 'open'""",
                    rows,
                )
            progress.update(done=min(start + BATCH, len(passages)))
        with conn:
            db.set_meta(conn, "coding_applied", "1")
    finally:
        conn.close()


def start(project_id: str, step: str, model: str) -> dict:
    current = JOBS.get(project_id)
    if current and current["state"] == "running":
        return current
    progress = {"state": "running", "step": "Starting", "done": 0, "total": 0, "error": None, "started": time.time()}
    JOBS[project_id] = progress
    runner = _propose if step == "propose" else _apply

    async def with_model() -> None:
        progress.update(step=f"Loading {model} into memory")
        await llm.ensure_loaded(model)
        await runner(project_id, model, progress)

    def run() -> None:
        try:
            asyncio.run(with_model())
            progress.update(state="done", step="Done")
        except Exception as exc:  # surface model or data errors in the interface
            progress.update(state="error", error=str(exc) if isinstance(exc, llm.LLMError) else f"{exc.__class__.__name__}: {exc}")

    threading.Thread(target=run, daemon=True).start()
    return progress
