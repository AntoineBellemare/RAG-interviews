"""Turn transcripts into retrieval passages.

One passage per answer: consecutive turns of the same non-interviewer speaker form a
block, interviewer backchannels ("Mm-hmm.", "Right.") inside it are skipped, and the
last substantive interviewer turn is stored as the question that prompted it. A
participant's "Mm-hmm" while the interviewer keeps talking (overlapping speech in
diarized or noScribe transcripts) is skipped too, so the question stays whole. Long
blocks split at sentence boundaries around TARGET_WORDS with one sentence of overlap.
Substantive interviewer turns also become passages (role interviewer), searchable on
request.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

BACKCHANNEL_MAX_WORDS = 8
PARTICIPANT_BACKCHANNEL_MAX_WORDS = 3
INTERVIEWER_PASSAGE_MIN_WORDS = 12
TARGET_WORDS = 300
MAX_WORDS = 420
QUESTION_MAX_WORDS = 80

_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+(?=[\"“(\[]?[A-Z0-9])")


@dataclass
class Sentence:
    text: str
    turn_id: int
    start_s: float | None
    end_s: float | None


@dataclass
class Passage:
    speaker_label: str
    role: str
    question: str | None
    sentences: list[Sentence] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(s.text for s in self.sentences)

    @property
    def words(self) -> int:
        return sum(len(s.text.split()) for s in self.sentences)

    def row(self, interview_id: int) -> dict:
        starts = [s.start_s for s in self.sentences if s.start_s is not None]
        ends = [s.end_s for s in self.sentences if s.end_s is not None]
        return {
            "interview_id": interview_id,
            "speaker_label": self.speaker_label,
            "role": self.role,
            "turn_first": self.sentences[0].turn_id,
            "turn_last": self.sentences[-1].turn_id,
            "start_s": starts[0] if starts else None,
            "end_s": ends[-1] if ends else None,
            "question": self.question,
            "text": self.text,
            "words": self.words,
        }


def split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENTENCE_END.split(text) if p.strip()]
    out: list[str] = []
    for part in parts:  # very long run-on sentences from speech recognition split on commas
        words = part.split()
        while len(words) > MAX_WORDS:
            out.append(" ".join(words[:TARGET_WORDS]))
            words = words[TARGET_WORDS:]
        if words:
            out.append(" ".join(words))
    return out


def _shorten(text: str, limit: int) -> str:
    words = text.split()
    return text if len(words) <= limit else "… " + " ".join(words[-limit:])


def _chunk(block: Passage) -> list[Passage]:
    if block.words <= MAX_WORDS:
        return [block]
    chunks: list[Passage] = []
    current: list[Sentence] = []
    count = 0
    for sentence in block.sentences:
        n = len(sentence.text.split())
        if current and count + n > TARGET_WORDS:
            chunks.append(Passage(block.speaker_label, block.role, block.question, current))
            current = [current[-1]]  # one sentence of overlap
            count = len(current[0].text.split())
        current.append(sentence)
        count += n
    if current and (not chunks or len(current) > 1):
        chunks.append(Passage(block.speaker_label, block.role, block.question, current))
    return chunks


def _is_participant_backchannel(block: Passage | None, asked: Passage | None, label: str) -> bool:
    """A short reply such as "Mm-hmm." while the same interviewer keeps talking, after no question."""
    return (
        block is not None
        and asked is not None
        and asked.speaker_label == label
        and block.words <= PARTICIPANT_BACKCHANNEL_MAX_WORDS
        and "?" not in block.text
        and not asked.text.rstrip().endswith("?")
    )


def build_passages(turns: list[dict], roles: dict[str, str]) -> list[Passage]:
    """turns: dicts with id, speaker_label, start_s, end_s, text, ordered by idx."""
    blocks: list[Passage] = []
    question: str | None = None
    asked: Passage | None = None  # the interviewer's current question, kept whole across backchannels
    current: Passage | None = None

    def flush() -> None:
        nonlocal current
        if current and current.sentences:
            blocks.append(current)
        current = None

    for turn in turns:
        label = turn["speaker_label"]
        role = roles.get(label, "participant")
        text = turn["text"].strip()
        words = len(text.split())
        sentences = [Sentence(s, turn["id"], turn["start_s"], turn["end_s"]) for s in split_sentences(text)]
        if role == "interviewer":
            if words <= BACKCHANNEL_MAX_WORDS and "?" not in text:
                continue  # backchannel, the answer continues
            if _is_participant_backchannel(current, asked, label):
                current = None  # the participant's "Mm-hmm" is dropped and the question goes on
            else:
                flush()
                asked = Passage(label, role, None)
                blocks.append(asked)
            asked.sentences.extend(sentences)
            question = _shorten(asked.text, QUESTION_MAX_WORDS)
            continue
        if current is None or current.speaker_label != label:
            flush()
            current = Passage(label, role, question)
        current.sentences.extend(sentences)
    flush()

    passages: list[Passage] = []
    for block in blocks:
        if block.role == "interviewer" and block.words < INTERVIEWER_PASSAGE_MIN_WORDS:
            continue  # short questions live on as the question of their answers
        passages.extend(_chunk(block))
    return passages


def index_text(question: str | None, text: str, header: str | None = None) -> str:
    """Text given to BM25, the embedder and the reranker."""
    parts = []
    if header:
        parts.append(header)
    if question:
        parts.append(f"Question: {question}")
    parts.append(text)
    return "\n".join(parts)
