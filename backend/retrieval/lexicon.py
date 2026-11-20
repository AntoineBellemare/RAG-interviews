"""Lakota lexicon: curated terms with spelling variants and glosses.

The lexicon drives three things: term hits per passage (counts and highlights),
query expansion (a question naming a term or its gloss also searches every spelling),
and the variant finder (near matches in the corpus, such as speech-recognition spellings).
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict

from rapidfuzz import fuzz, process

from .bm25 import STOPWORDS
from .fold import is_lakota_word, key, tokens, words_with_folds

FIELDS = ("canonical", "variants", "gloss", "category", "notes")


class NotFound(LookupError):
    pass


def _entry(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["variants"] = json.loads(item["variants"] or "[]")
    return item


def _key(text: str) -> str:
    return key(" ".join(tokens(text)))


def _light(text: str) -> str:
    return " ".join(tokens(text))


def _clean_variants(canonical: str, variants: list[str]) -> list[str]:
    """Keep every spelling the researcher typed, except exact repeats after folding."""
    seen, out = {_light(canonical)}, []
    for v in variants:
        v = " ".join(v.split())
        if v and _light(v) not in seen:
            seen.add(_light(v))
            out.append(v)
    return out


def spellings(entry: dict) -> list[str]:
    """Spelling keys of the canonical form and every variant, without duplicates."""
    return list(dict.fromkeys(k for k in (_key(s) for s in [entry["canonical"], *entry["variants"]]) if k))


SHORT_KEY = 3


def _matchers(entry: dict) -> list[tuple[str, tuple[str, ...]]]:
    """How each spelling matches text: by loose key, or by folded form for short single words.

    A one-word term whose key is short or an English function word (tȟó → "to") matches only
    its folded form ("tho"), so it never counts the English word "to".
    """
    out = []
    for s in [entry["canonical"], *entry["variants"]]:
        light = tuple(tokens(s))
        if not light:
            continue
        keys = tuple(key(t) for t in light)
        if len(light) == 1 and (len(keys[0]) <= SHORT_KEY or keys[0] in STOPWORDS):
            out.append(("light", light))
        else:
            out.append(("key", keys))
    return list(dict.fromkeys(out))


def light_forms(entry: dict, surfaces: list[str] = ()) -> list[str]:
    """Folded spellings (canonical, variants, spellings found in the transcripts) for BM25 expansion."""
    forms = [" ".join(tokens(s)) for s in [entry["canonical"], *entry["variants"], *surfaces]]
    return list(dict.fromkeys(f for f in forms if f))


def list_entries(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT l.*, COUNT(h.passage_id) AS hits, COUNT(DISTINCT p.interview_id) AS interviews
           FROM lexicon l
           LEFT JOIN term_hits h ON h.term_id = l.id
           LEFT JOIN passages p ON p.id = h.passage_id
           GROUP BY l.id ORDER BY l.canonical COLLATE NOCASE"""
    ).fetchall()
    seen: dict[int, list] = defaultdict(list)
    for term_id, surface, n in conn.execute(
        "SELECT term_id, surface, COUNT(*) FROM term_hits GROUP BY term_id, surface ORDER BY COUNT(*) DESC"
    ):
        seen[term_id].append([surface, n])
    entries = []
    for r in rows:
        entry = _entry(r)
        entry["seen"] = seen.get(entry["id"], [])[:5]  # spellings found in the transcripts, most frequent first
        entries.append(entry)
    return entries


def save_entry(conn: sqlite3.Connection, data: dict, entry_id: int | None = None) -> int:
    canonical = " ".join(str(data.get("canonical", "")).split())
    if not canonical:
        raise ValueError("The term is empty")
    variants = _clean_variants(canonical, [str(v) for v in data.get("variants", [])])
    values = (
        canonical,
        json.dumps(variants, ensure_ascii=False),
        str(data.get("gloss", "")).strip(),
        str(data.get("category", "")).strip(),
        str(data.get("notes", "")).strip(),
    )
    try:
        with conn:
            if entry_id is None:
                cur = conn.execute(
                    "INSERT INTO lexicon (canonical, variants, gloss, category, notes) VALUES (?, ?, ?, ?, ?)", values
                )
                entry_id = cur.lastrowid
            else:
                cur = conn.execute(
                    "UPDATE lexicon SET canonical = ?, variants = ?, gloss = ?, category = ?, notes = ? WHERE id = ?",
                    (*values, entry_id),
                )
                if cur.rowcount == 0:
                    raise NotFound(entry_id)
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"“{canonical}” is already in the lexicon") from exc
    compute_hits(conn, only=entry_id)
    return entry_id  # type: ignore[return-value]


def delete_entry(conn: sqlite3.Connection, entry_id: int) -> None:
    with conn:
        if conn.execute("DELETE FROM lexicon WHERE id = ?", (entry_id,)).rowcount == 0:
            raise NotFound(entry_id)


def _find(words: list[tuple[str, str]], matchers: list[tuple[str, tuple[str, ...]]]) -> list[str]:
    """Surface forms in a word list matching any of the entry's matchers."""
    sequences = {"light": tuple(f for _, f in words), "key": tuple(key(f) for _, f in words)}
    found = []
    for mode, form in matchers:
        seq, n = sequences[mode], len(form)
        for i in range(len(seq) - n + 1):
            if seq[i : i + n] == form:
                found.append(" ".join(w for w, _ in words[i : i + n]))
    return found


def compute_hits(conn: sqlite3.Connection, only: int | None = None) -> None:
    """Recompute term hits for every entry, or for one entry."""
    entries = [e for e in list_entries(conn) if only is None or e["id"] == only]
    passages = conn.execute("SELECT id, question, text FROM passages").fetchall()
    words = {p["id"]: words_with_folds(p["text"]) for p in passages}
    rows = []
    for entry in entries:
        matchers = _matchers(entry)
        for pid, w in words.items():
            rows.extend((entry["id"], pid, surface) for surface in _find(w, matchers))
    with conn:
        if only is None:
            conn.execute("DELETE FROM term_hits")
        else:
            conn.execute("DELETE FROM term_hits WHERE term_id = ?", (only,))
        conn.executemany("INSERT INTO term_hits (term_id, passage_id, surface) VALUES (?, ?, ?)", rows)


def concordance(conn: sqlite3.Connection, *, term: str | None = None, entry_id: int | None = None,
                width: int = 10, limit: int = 1000) -> dict:
    """Keyword in context: every occurrence of a lexicon entry (all its spellings) or of any word or phrase."""
    if entry_id is not None:
        entry = next((e for e in list_entries(conn) if e["id"] == entry_id), None)
        if entry is None:
            raise NotFound(entry_id)
    else:
        term = " ".join((term or "").split())
        if not term:
            return {"term": "", "lines": [], "total": 0}
        entry = {"canonical": term, "variants": []}
    matchers = _matchers(entry)
    rows = conn.execute(
        """SELECT p.id, p.interview_id, p.turn_first, p.turn_last, p.start_s, p.role, p.text, i.code, i.title,
                  COALESCE(s.pseudonym, p.speaker_label) AS pseudonym
           FROM passages p JOIN interviews i ON i.id = p.interview_id
           LEFT JOIN speakers s ON s.interview_id = p.interview_id AND s.label = p.speaker_label
           ORDER BY i.number, p.id"""
    ).fetchall()
    lines, seen = [], set()
    for r in rows:
        words = words_with_folds(r["text"])
        sequences = {"light": tuple(f for _, f in words), "key": tuple(key(f) for _, f in words)}
        for mode, form in matchers:
            seq, n = sequences[mode], len(form)
            for i in range(len(seq) - n + 1):
                if seq[i : i + n] != form or (r["id"], i) in seen:
                    continue
                seen.add((r["id"], i))
                lines.append(
                    {
                        "passage_id": r["id"],
                        "interview_id": r["interview_id"],
                        "code": r["code"],
                        "title": r["title"],
                        "pseudonym": r["pseudonym"],
                        "role": r["role"],
                        "turn_first": r["turn_first"],
                        "turn_last": r["turn_last"],
                        "start_s": r["start_s"],
                        "left": " ".join(w for w, _ in words[max(0, i - width) : i]),
                        "match": " ".join(w for w, _ in words[i : i + n]),
                        "right": " ".join(w for w, _ in words[i + n : i + n + width]),
                    }
                )
    return {"term": entry["canonical"], "lines": lines[:limit], "total": len(lines)}


def expand_query(entries: list[dict], query: str) -> list[dict]:
    """Entries named in the query by any spelling or by their gloss."""
    q = f" {' '.join(tokens(query))} "
    qk = key(q)
    matched = []
    for entry in entries:
        named = any(f" {' '.join(form)} " in (q if mode == "light" else qk) for mode, form in _matchers(entry))
        glosses = [" ".join(tokens(g)) for g in re.split(r"[;,/]|\bor\b", entry["gloss"] or "")]
        if named or any(f" {g} " in q for g in glosses if len(g) > 2):
            matched.append({"id": entry["id"], "canonical": entry["canonical"], "entry": entry})
    return matched


def expansion_forms(conn: sqlite3.Connection, matched: list[dict]) -> list[dict]:
    """Add to each matched entry every folded spelling to search: lexicon forms and forms seen in the transcripts."""
    out = []
    for m in matched:
        surfaces = [r[0] for r in conn.execute("SELECT DISTINCT surface FROM term_hits WHERE term_id = ?", (m["id"],))]
        out.append({"id": m["id"], "canonical": m["canonical"], "forms": light_forms(m["entry"], surfaces)})
    return out


def term_counts(conn: sqlite3.Connection, entry_id: int) -> dict:
    """Hits per interview and surface spellings for one entry."""
    rows = conn.execute(
        """SELECT i.id, i.code, h.surface FROM term_hits h
           JOIN passages p ON p.id = h.passage_id JOIN interviews i ON i.id = p.interview_id
           WHERE h.term_id = ?""",
        (entry_id,),
    ).fetchall()
    per_interview: dict[str, int] = Counter(r["code"] for r in rows)
    surfaces: dict[str, int] = Counter(r["surface"] for r in rows)
    return {"by_interview": dict(sorted(per_interview.items())), "surfaces": surfaces.most_common()}


def find_variants(conn: sqlite3.Connection, term: str, limit: int = 25, cutoff: float = 72) -> list[dict]:
    """Phrases in the corpus whose folded form is close to the term (edit-distance ratio)."""
    target = _key(term)
    if not target:
        return []
    n = len(target.split())
    grams: dict[str, Counter] = defaultdict(Counter)
    for (text,) in conn.execute("SELECT text FROM passages"):
        w = words_with_folds(text)
        for size in {max(1, n - 1), n, n + 1}:
            for i in range(len(w) - size + 1):
                folded = key(" ".join(f for _, f in w[i : i + size]))
                grams[folded][" ".join(o for o, _ in w[i : i + size])] += 1
    choices = list(grams)
    matches = process.extract(target, choices, scorer=fuzz.ratio, score_cutoff=cutoff, limit=limit * 3)
    out: list[dict] = []
    kept: list[str] = []
    for folded, score, _ in matches:
        # Skip phrases that only extend a better match by a neighbouring word ("it wakan tanka").
        if any(f" {k} " in f" {folded} " for k in kept):
            continue
        kept.append(folded)
        if len(out) == limit:
            break
        surfaces = grams[folded]
        out.append(
            {
                "folded": folded,
                "score": round(score),
                "count": sum(surfaces.values()),
                "surfaces": [s for s, _ in surfaces.most_common(3)],
                "exact": folded == target,
            }
        )
    return out


def candidates(conn: sqlite3.Connection, limit: int = 60) -> list[dict]:
    """Words written with Lakota letters (ȟ, ǧ, č, š, ž, ŋ, accents, inner apostrophes) not yet in the lexicon."""
    known = {w for e in list_entries(conn) for f in spellings(e) for w in [f, *f.split()]}
    counts: dict[str, Counter] = defaultdict(Counter)
    for (text,) in conn.execute("SELECT text FROM passages"):
        for word, folded in words_with_folds(text):
            if is_lakota_word(word) and key(folded) not in known:
                counts[key(folded)][word] += 1
    ranked = sorted(counts.items(), key=lambda kv: -sum(kv[1].values()))[:limit]
    return [{"folded": f, "count": sum(c.values()), "surfaces": [s for s, _ in c.most_common(3)]} for f, c in ranked]
