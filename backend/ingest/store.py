"""Store parsed transcripts and read them back for the interface."""

from __future__ import annotations

import re
import sqlite3
import uuid
from pathlib import Path, PurePath

from ..db import mark_index_stale
from .parse import UNKNOWN, Turn, merge_turns, parse_file

ROLES = ("interviewer", "participant", "other")
_INTERVIEWER_HINT = re.compile(r"interviewer|^int$|^q$", re.IGNORECASE)
_PARTICIPANT_HINT = re.compile(r"participant|interviewee|^p\d+[a-z]?$|^a$", re.IGNORECASE)


class NotFound(LookupError):
    pass


# Speakers ----------------------------------------------------------------------


def speaker_stats(turns: list[Turn] | list[sqlite3.Row]) -> dict[str, dict]:
    """Per speaker label: turns, words, share of turns containing a question, sample lines."""
    stats: dict[str, dict] = {}
    for turn in turns:
        label = turn["speaker_label"] if isinstance(turn, sqlite3.Row) else turn.speaker
        text = turn["text"] if isinstance(turn, sqlite3.Row) else turn.text
        entry = stats.setdefault(label, {"turns": 0, "words": 0, "questions": 0, "samples": []})
        entry["turns"] += 1
        entry["words"] += len(text.split())
        entry["questions"] += "?" in text
        if len(entry["samples"]) < 3 and len(text.split()) >= 4:
            entry["samples"].append(text if len(text) <= 220 else text[:217].rstrip() + "…")
    for entry in stats.values():
        entry["question_share"] = round(entry["questions"] / entry["turns"], 2) if entry["turns"] else 0
    return stats


def guess_roles(stats: dict[str, dict]) -> dict[str, str]:
    """Label hints first, then the speaker who asks most questions per turn is the interviewer."""
    roles: dict[str, str] = {}
    for label in stats:
        if label == UNKNOWN:
            roles[label] = "other"
        elif _INTERVIEWER_HINT.search(label):
            roles[label] = "interviewer"
        elif _PARTICIPANT_HINT.search(label):
            roles[label] = "participant"
    open_labels = [label for label in stats if label not in roles]
    if open_labels and "interviewer" not in roles.values() and len(stats) > 1:
        best = max(open_labels, key=lambda l: (stats[l]["question_share"], -stats[l]["words"]))
        roles[best] = "interviewer"
    for label in stats:
        roles.setdefault(label, "participant")
    return roles


def default_pseudonyms(number: int, roles: dict[str, str]) -> dict[str, str]:
    participants = [label for label, role in roles.items() if role == "participant"]
    interviewers = [label for label, role in roles.items() if role == "interviewer"]
    names: dict[str, str] = {}
    for i, label in enumerate(participants):
        names[label] = f"P{number}" if len(participants) == 1 else f"P{number}{'abcdefgh'[i % 8]}"
    for i, label in enumerate(interviewers):
        names[label] = "INT" if len(interviewers) == 1 else f"INT{i + 1}"
    for label, role in roles.items():
        names.setdefault(label, "Other" if label == UNKNOWN else label)
    return names


# Import --------------------------------------------------------------------------


def import_transcript(conn: sqlite3.Connection, uploads: Path, filename: str, data: bytes) -> int:
    fmt, segments = parse_file(filename, data)
    turns = merge_turns(segments)

    safe_name = re.sub(r"[^\w.\- ]+", "_", PurePath(filename).name)
    stored = f"{uuid.uuid4().hex[:8]}_{safe_name}"
    (uploads / stored).write_bytes(data)

    number = conn.execute("SELECT COALESCE(MAX(number), 0) + 1 FROM interviews").fetchone()[0]
    ends = [t.end for t in turns if t.end is not None]
    duration = max(ends) if ends else None
    title = PurePath(filename).stem

    stats = speaker_stats(turns)
    roles = guess_roles(stats)
    names = default_pseudonyms(number, roles)

    with conn:
        cur = conn.execute(
            """INSERT INTO interviews (number, code, title, source_file, stored_file, source_format, duration_s)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (number, f"I-{number:02d}", title, filename, stored, fmt, duration),
        )
        interview_id = cur.lastrowid
        conn.executemany(
            "INSERT INTO speakers (interview_id, label, role, pseudonym, ord) VALUES (?, ?, ?, ?, ?)",
            [(interview_id, label, roles[label], names[label], i) for i, label in enumerate(stats)],
        )
        conn.executemany(
            """INSERT INTO turns (interview_id, idx, speaker_label, start_s, end_s, text, words)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [
                (interview_id, i, t.speaker, t.start, t.end, t.text, len(t.text.split()))
                for i, t in enumerate(turns)
            ],
        )
        mark_index_stale(conn)
    return interview_id


# Read --------------------------------------------------------------------------------


def _speakers(conn: sqlite3.Connection, interview_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT label, role, pseudonym, ord FROM speakers WHERE interview_id = ? ORDER BY ord",
        (interview_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def list_interviews(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT i.*, COUNT(t.id) AS turn_count, COALESCE(SUM(t.words), 0) AS word_count,
                  (SELECT COUNT(*) FROM passages p WHERE p.interview_id = i.id) AS passage_count
           FROM interviews i LEFT JOIN turns t ON t.interview_id = i.id
           GROUP BY i.id ORDER BY i.number"""
    ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["speakers"] = _speakers(conn, row["id"])
        out.append(item)
    return out


def get_interview(conn: sqlite3.Connection, interview_id: int) -> dict:
    row = conn.execute(
        """SELECT i.*, COUNT(t.id) AS turn_count, COALESCE(SUM(t.words), 0) AS word_count
           FROM interviews i LEFT JOIN turns t ON t.interview_id = i.id
           WHERE i.id = ? GROUP BY i.id""",
        (interview_id,),
    ).fetchone()
    if row is None:
        raise NotFound(interview_id)
    turns = conn.execute(
        "SELECT id, idx, speaker_label, start_s, end_s, text, words FROM turns WHERE interview_id = ? ORDER BY idx",
        (interview_id,),
    ).fetchall()
    stats = speaker_stats(turns)
    speakers = _speakers(conn, interview_id)
    for speaker in speakers:
        speaker["stats"] = stats.get(
            speaker["label"], {"turns": 0, "words": 0, "questions": 0, "question_share": 0, "samples": []}
        )
    item = dict(row)
    item["speakers"] = speakers
    item["turns"] = [dict(t) for t in turns]
    return item


# Update ------------------------------------------------------------------------------


def update_interview(conn: sqlite3.Connection, interview_id: int, fields: dict) -> None:
    allowed = {k: v for k, v in fields.items() if k in ("title", "date", "notes") and v is not None}
    if not allowed:
        return
    assignments = ", ".join(f"{k} = ?" for k in allowed)
    with conn:
        cur = conn.execute(
            f"UPDATE interviews SET {assignments} WHERE id = ?", (*allowed.values(), interview_id)
        )
    if cur.rowcount == 0:
        raise NotFound(interview_id)


def set_speakers(conn: sqlite3.Connection, interview_id: int, speakers: list[dict]) -> None:
    known = {s["label"] for s in _speakers(conn, interview_id)}
    if not known:
        raise NotFound(interview_id)
    for s in speakers:
        if s["label"] not in known:
            raise ValueError(f"Unknown speaker label {s['label']!r}")
        if s["role"] not in ROLES:
            raise ValueError(f"Role must be one of {', '.join(ROLES)}")
        if not s["pseudonym"].strip():
            raise ValueError("Pseudonym is empty")
    with conn:
        for s in speakers:
            conn.execute(
                "UPDATE speakers SET role = ?, pseudonym = ? WHERE interview_id = ? AND label = ?",
                (s["role"], s["pseudonym"].strip(), interview_id, s["label"]),
            )
        conn.execute("UPDATE interviews SET status = 'ready' WHERE id = ?", (interview_id,))
        mark_index_stale(conn)


def reassign_turn(conn: sqlite3.Connection, interview_id: int, turn_id: int, label: str) -> None:
    known = {s["label"] for s in _speakers(conn, interview_id)}
    if label not in known:
        raise ValueError(f"Unknown speaker label {label!r}")
    with conn:
        cur = conn.execute(
            "UPDATE turns SET speaker_label = ? WHERE id = ? AND interview_id = ?",
            (label, turn_id, interview_id),
        )
        mark_index_stale(conn)
    if cur.rowcount == 0:
        raise NotFound(turn_id)


def delete_interview(conn: sqlite3.Connection, uploads: Path, interview_id: int) -> None:
    row = conn.execute("SELECT stored_file FROM interviews WHERE id = ?", (interview_id,)).fetchone()
    if row is None:
        raise NotFound(interview_id)
    with conn:
        conn.execute("DELETE FROM interviews WHERE id = ?", (interview_id,))
        mark_index_stale(conn)
    (uploads / row["stored_file"]).unlink(missing_ok=True)
