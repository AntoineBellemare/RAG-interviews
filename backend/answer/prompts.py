"""Prompts for planning searches and writing cited answers."""

from __future__ import annotations

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "queries": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 4},
        "question_type": {"type": "string", "enum": ["local", "comparative", "global"]},
    },
    "required": ["queries", "question_type"],
}

PLAN_SYSTEM = """You plan searches over transcripts of research interviews about the linguistic aspects of Lakota symbols.
Participants speak English with Lakota words. Turn the researcher's question into 1 to 4 search queries that
together find every passage needed to answer it. Each query has 3 to 8 plain spoken words naming one aspect, the way a
participant would say it in conversation, without academic terms. For example, "how was the word written at school"
rather than "orthographic practices in educational settings". Keep Lakota words as the researcher wrote them.
Classify the question:
- local: about one participant, one interview, or one specific point
- comparative: compares participants, interviews or views
- global: asks for main themes or patterns across all interviews
Reply with JSON only."""

ANSWER_SYSTEM = """You answer a researcher's question about interviews on the linguistic aspects of Lakota symbols,
using only the numbered passages provided. Each passage gives the interviewer's turn that came before it
("Interviewer asked:"), for context, then the participant's words ("<pseudonym> said:").

Rules:
- Base every statement on the passages. Cite the passages that support it right after the statement, as [1] or [2][5].
- Name who says what with the pseudonym and interview code given in the passage header, for example "P3 (I-03)".
  Refer to participants by pseudonym, or as "they" when a pronoun is needed. The transcripts give no gender.
- When you quote, copy the participant's words exactly from the "said:" line, inside double quotes, and cite it.
- The "Interviewer asked:" line holds the interviewer's words. Use it to understand the answer. Never quote it or
  present its words as the participant's.
- Say where participants agree and where they differ.
- For the meaning of a Lakota word, use only the glosses in the lexicon list. Otherwise describe how participants explain it.
- If the passages do not answer the question, say so plainly and state what they do cover.
- Write in clear paragraphs, in English, with no headings. Keep it under 350 words unless the question needs more."""


def passage_block(n: int, p: dict) -> str:
    when = ""
    if p.get("start_s") is not None:
        s = int(p["start_s"])
        when = f", {s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"
    head = f"[{n}] {p['pseudonym']} ({p['code']}{when})"
    lines = [head]
    if p.get("question"):
        lines.append(f"Interviewer asked: {p['question']}")
    lines.append(f"{p['pseudonym']} said: {p['text']}")
    return "\n".join(lines)


def answer_messages(question: str, passages: list[dict], glosses: list[dict]) -> list[dict]:
    parts = ["Passages:", ""]
    for n, p in enumerate(passages, start=1):
        parts.append(passage_block(n, p))
        parts.append("")
    if glosses:
        parts.append("Lexicon (researcher's glosses):")
        for g in glosses:
            spellings = ", ".join([g["canonical"], *g["variants"]])
            parts.append(f"- {spellings}: {g['gloss']}" if g["gloss"] else f"- {spellings}")
        parts.append("")
    parts.append(f"Question: {question}")
    return [{"role": "system", "content": ANSWER_SYSTEM}, {"role": "user", "content": "\n".join(parts)}]


def plan_messages(question: str) -> list[dict]:
    return [{"role": "system", "content": PLAN_SYSTEM}, {"role": "user", "content": question}]
