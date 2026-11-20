"""Check an answer against its passages: citation markers and quoted words.

Every [n] marker must point to a passage that was given to the model. Every quote of
four words or more must appear in the passage cited right after it (or, without a
nearby citation, in any passage). Matching ignores case, accents and punctuation and
tolerates small transcription differences (partial ratio of 92 or more).

The model also reads the interviewer's turn before each passage. A quote found only
there is marked `interviewer`, since the answer gives the interviewer's words to the
participant.
"""

from __future__ import annotations

import re

from rapidfuzz import fuzz

from ..retrieval.fold import fold

MARKER = re.compile(r"\[(\d+(?:\s*(?:,|–|-)\s*\d+)*)\]")
# Every quoted span, short ones included, so opening and closing marks stay paired.
QUOTE = re.compile(r"[\"“]([^\"“”\n]*)[\"”]")
QUOTE_MIN_WORDS = 4
MATCH = 92


def _numbers(group: str) -> list[int]:
    out: list[int] = []
    for part in re.split(r"\s*,\s*", group):
        bounds = re.split(r"\s*[–-]\s*", part)
        if len(bounds) == 2 and bounds[0].isdigit() and bounds[1].isdigit():
            a, b = int(bounds[0]), int(bounds[1])
            out.extend(range(a, b + 1) if 0 < b - a < 20 else [a, b])
        elif part.isdigit():
            out.append(int(part))
    return out


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", fold(text)))


def _best(q: str, texts: list[str], pool: list[int]) -> tuple[float, int | None]:
    scored = [(fuzz.partial_ratio(q, texts[k - 1]) if q and texts[k - 1] else 0.0, k) for k in pool]
    return max(scored) if scored else (0.0, None)


def verify(answer: str, passages: list[str], questions: list[str | None] | None = None) -> dict:
    """`questions[i]` is the interviewer's turn given to the model with passage i + 1, if any."""
    n = len(passages)
    cited: set[int] = set()
    invalid: list[int] = []
    for match in MARKER.finditer(answer):
        for k in _numbers(match.group(1)):
            (cited.add(k) if 1 <= k <= n else invalid.append(k))

    normalized = [_norm(p) for p in passages]
    asked = [_norm(q) if q else "" for q in (questions or [])][:n]
    asked += [""] * (n - len(asked))
    everything = list(range(1, n + 1))
    quotes = []
    for match in QUOTE.finditer(answer):
        text = match.group(1).strip()
        if len(text.split()) < QUOTE_MIN_WORDS:
            continue
        near = MARKER.search(answer, match.end(), match.end() + 160)
        targets = [k for k in _numbers(near.group(1)) if 1 <= k <= n] if near else []
        q = _norm(text)
        best, where = _best(q, normalized, targets or everything)
        if best < MATCH and targets:  # the words may come from another passage than the one cited
            score, k = _best(q, normalized, [k for k in everything if k not in targets])
            if score >= MATCH:
                quotes.append({"text": text, "ok": True, "score": round(score), "passage": k,
                               "cited_elsewhere": True, "interviewer": False})
                continue
        if best < MATCH:  # the words may be the interviewer's, read with the passage
            score, k = _best(q, asked, targets or everything)
            if score < MATCH and targets:
                score, k = _best(q, asked, [k for k in everything if k not in targets])
            if score >= MATCH:
                quotes.append({"text": text, "ok": False, "score": round(score), "passage": k,
                               "cited_elsewhere": k not in targets if targets else False, "interviewer": True})
                continue
        quotes.append({"text": text, "ok": best >= MATCH, "score": round(best), "passage": where,
                       "cited_elsewhere": False, "interviewer": False})

    return {
        "cited": sorted(cited),
        "uncited": [k for k in range(1, n + 1) if k not in cited],
        "invalid_markers": sorted(set(invalid)),
        "quotes": quotes,
        "quotes_ok": sum(q["ok"] for q in quotes),
        "quotes_failed": sum(not q["ok"] for q in quotes),
        "quotes_interviewer": sum(q["interviewer"] for q in quotes),
    }
