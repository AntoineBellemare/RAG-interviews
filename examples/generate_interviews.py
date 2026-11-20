"""Generate synthetic interview transcripts with the local answer model, as WhisperX JSON.

The transcripts are fictional test data for trying the application. They imitate what
speech recognition produces: anonymous speaker labels, timestamps, backchannels, and
Lakota words spelled three ways (standard orthography, popular spellings without marks,
and speech-recognition mishearings).

Usage: uv run python examples/generate_interviews.py [--model gemma4:26b]
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
import unicodedata
from pathlib import Path

import httpx

HERE = Path(__file__).parent / "synthetic-interviews"
OLLAMA = "http://127.0.0.1:11434"

SYSTEM = """You write synthetic interview transcripts used to test research software. They are fictional.
The research project studies the linguistic aspects of Lakota symbols: words, spelling, translation and learning.
Write natural spoken English, as a speech-recognition transcript would show it: hesitations (um, you know),
restarts, short backchannels from the interviewer ("Mm-hmm.", "Right."), and long answers split across several
turns. Participants use Lakota words inside English sentences and talk about the words, their spelling,
pronunciation and translation, and their personal experience of learning and using them. Keep cultural content at
the level of widely known, general statements and personal experience. Leave out descriptions of ceremonies or
sacred practices. When a participant mentions a sacred term, they discuss the word itself. Write Lakota words in
the standard orthography given in the brief. The interviewer asks open questions and follows up."""

SCHEMA = {
    "type": "object",
    "properties": {
        "turns": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"speaker": {"type": "string"}, "text": {"type": "string"}},
                "required": ["speaker", "text"],
            },
        }
    },
    "required": ["turns"],
}

# Speech-recognition mishearings, applied to some occurrences in "asr" interviews.
MISHEARINGS = {
    "wakan tanka": ["walking tanka", "wakan tonka", "walk on tanka"],
    "mitakuye oyasin": ["me talk we ya say", "mitakuye oyacin", "mitakwiye oyasin"],
    "chanunpa": ["chanoopa", "channel pa"],
    "tiyospaye": ["tea yo spy a", "tiyo spay"],
    "wichahpi": ["we chop pee", "wicahpi"],
    "wakan": ["walking", "wa can"],
}


def popular(word: str) -> str:
    """Spell a Lakota word the popular way: no accents or carons, ŋ as n, no aspiration h after k, p, t."""
    w = word.replace("ŋ", "n").replace("Ŋ", "N").replace("'", "").replace("’", "")
    w = unicodedata.normalize("NFKD", w)
    w = "".join(c for c in w if not unicodedata.combining(c))
    w = re.sub(r"(?i)([kpt])h", r"\1", w)
    return re.sub(r"(?i)nn", "n", w)  # čhaŋnúŋpa is popularly written chanunpa


LAKOTA = re.compile(r"[\w'’]*[ȟȞǧǦčČšŠžŽŋŊáéíóúÁÉÍÓÚ][\w'’]*")


def respell(text: str, style: str, rng: random.Random) -> str:
    if style == "diacritics":
        return text
    text = LAKOTA.sub(lambda m: popular(m.group()), text)
    if style == "asr":
        for plain, heard in MISHEARINGS.items():
            pattern = re.compile(re.escape(plain), re.IGNORECASE)
            text = pattern.sub(lambda m: rng.choice(heard) if rng.random() < 0.6 else m.group(), text)
    return text


def generate(model: str, brief: dict) -> list[dict]:
    words = brief["minutes"] * 130
    speakers = ", ".join(brief["speakers"])
    prompt = (
        f"Brief: {brief['brief']}\n\n"
        f"Speakers: {speakers}. INT is the interviewer. Use exactly these labels.\n"
        f"Length: about {words} words in 45 to 75 turns. Start with a greeting and consent reminder, end with thanks.\n"
        "Reply with JSON: a list of turns in order."
    )
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "format": SCHEMA,
        "keep_alive": "30m",
        "options": {"temperature": 0.8, "num_ctx": 32768, "num_predict": 9000},
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
    }
    resp = httpx.post(f"{OLLAMA}/api/chat", json=payload, timeout=httpx.Timeout(10, read=1800))
    resp.raise_for_status()
    turns = json.loads(resp.json()["message"]["content"])["turns"]
    allowed = set(brief["speakers"])
    turns = [t for t in turns if t.get("speaker") in allowed and str(t.get("text", "")).strip()]
    if len(turns) < 20:
        raise ValueError(f"only {len(turns)} usable turns")
    return turns


def to_whisperx(turns: list[dict], speakers: list[str], style: str, rng: random.Random) -> dict:
    labels = list(speakers)
    rng.shuffle(labels)  # the interviewer is not always SPEAKER_00, as in real diarization
    label_of = {s: f"SPEAKER_{i:02d}" for i, s in enumerate(labels)}
    t = 1.0
    segments = []
    for turn in turns:
        text = respell(" ".join(str(turn["text"]).split()), style, rng)
        # Speech recognition splits long turns into segments of about 25 words.
        words = text.split()
        for start in range(0, len(words), 25):
            chunk = " ".join(words[start : start + 25])
            duration = len(chunk.split()) / 2.4 + rng.uniform(0.1, 0.6)
            segments.append({"start": round(t, 2), "end": round(t + duration, 2), "text": " " + chunk, "speaker": label_of[turn["speaker"]]})
            t += duration + rng.uniform(0.05, 0.3)
        t += rng.uniform(0.3, 1.2)
    return {
        "note": "Synthetic interview generated for software testing. Fictional speakers and content, not research data.",
        "language": "en",
        "segments": segments,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="gemma4:26b")
    parser.add_argument("--only", help="generate one file, by name prefix")
    args = parser.parse_args()
    briefs = json.loads((HERE / "briefs.json").read_text(encoding="utf-8"))
    for i, brief in enumerate(briefs):
        if args.only and not brief["file"].startswith(args.only):
            continue
        out = HERE / f"{brief['file']}.json"
        if out.exists():
            print(f"skip {out.name} (exists)", flush=True)
            continue
        rng = random.Random(1000 + i)
        for attempt in range(3):
            t0 = time.time()
            try:
                turns = generate(args.model, brief)
                break
            except (ValueError, KeyError, json.JSONDecodeError, httpx.HTTPError) as exc:
                print(f"{brief['file']}: attempt {attempt + 1} failed ({exc})", flush=True)
        else:
            sys.exit(f"giving up on {brief['file']}")
        data = to_whisperx(turns, brief["speakers"], brief["spelling"], rng)
        out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        n_words = sum(len(s["text"].split()) for s in data["segments"])
        print(f"{out.name}: {len(turns)} turns, {n_words} words, {data['segments'][-1]['end'] / 60:.0f} min, {time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
