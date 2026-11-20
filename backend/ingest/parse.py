"""Read transcript files into speaker segments, then merge segments into turns.

Formats: Whisper and WhisperX JSON, SRT, VTT, plain text, Word documents and
HTML pages (each block element or table row becomes a line).
Text-like formats mark speakers with "Label: text" lines. A label counts as a
speaker when it recurs in the file or looks like a usual speaker label
(SPEAKER_00, Speaker 1, Person 2, Interviewer, P3, Q, A), which keeps lines
such as "and then he said: ..." inside the text.
"""

from __future__ import annotations

import io
import json
import re
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import PurePath

SUPPORTED_EXTENSIONS = (".json", ".srt", ".vtt", ".txt", ".md", ".docx", ".html", ".htm")
UNKNOWN = "UNKNOWN"

_TS = r"\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?"
_LABEL = r"[A-Za-z][\w.'’-]*(?: [\w.'’-]+){0,2}"

_TS_PREFIX = re.compile(rf"^[\[(]?(?P<ts>{_TS})[\])]?\s*(?:[-–]\s*)?(?P<rest>.*)$")
_SPEAKER_COLON = re.compile(
    rf"^\[?(?P<spk>{_LABEL})\]?\s*(?:[\[(](?P<ts>{_TS})[\])])?\s*:\s*(?P<text>.*)$"
)
_SPEAKER_HEADER = re.compile(rf"^(?P<spk>{_LABEL})\s+[\[(]?(?P<ts>{_TS})[\])]?\s*$")
# A time right after the label ("Name: [00:01:23] text"): bracketed, or bare with hours.
_TS_AFTER_LABEL = re.compile(
    rf"^(?:[\[(](?P<a>{_TS})[\])]|(?P<b>\d{{1,2}}:\d{{2}}:\d{{2}}(?:[.,]\d{{1,3}})?))\s*(?:[-–]\s*)?(?P<rest>.*)$"
)
# A bracketed time inside a line starts a new segment there, except right after a
# label ("Name: [00:01:23]"), before a label colon ("Name [00:01:23]:") or at the end.
_TS_INSIDE = re.compile(rf"(?<![:\s])\s+(?=\[{_TS}\](?!\s*:)(?!\s*$))")
_STRONG_LABEL = re.compile(
    r"^(speaker[ _]?\d+|person[ _]?\d+|participant[ _]?\w{0,3}|interviewer[ _]?\w{0,3}"
    r"|interviewee[ _]?\w{0,3}|p\d+[a-z]?|int|q|a)$",
    re.IGNORECASE,
)
_CUE = re.compile(rf"^\s*(?P<a>{_TS})\s*-->\s*(?P<b>{_TS})")
_VOICE = re.compile(r"<v(?:\.[^\s>]*)?\s+([^>]+)>")
_TAG = re.compile(r"</?[^>]+>")


class ParseError(ValueError):
    """The file cannot be read as a transcript."""


@dataclass
class Segment:
    speaker: str
    text: str
    start: float | None = None
    end: float | None = None


@dataclass
class Turn:
    speaker: str
    text: str
    start: float | None
    end: float | None


def parse_file(filename: str, data: bytes) -> tuple[str, list[Segment]]:
    """Return (format name, segments) for an uploaded file."""
    ext = PurePath(filename).suffix.lower()
    if ext == ".json":
        fmt, segments = "whisper-json", parse_whisper_json(decode(data))
    elif ext in (".srt", ".vtt"):
        fmt, segments = ext[1:], parse_subtitles(decode(data))
    elif ext in (".txt", ".md"):
        fmt, segments = "text", parse_lines(decode(data).splitlines())
    elif ext == ".docx":
        fmt, segments = "docx", parse_docx(data)
    elif ext in (".html", ".htm"):
        fmt, segments = parse_html(decode(data))
    else:
        raise ParseError(
            f"Unsupported file type '{ext or filename}'. "
            f"Accepted: {', '.join(SUPPORTED_EXTENSIONS)}"
        )
    if not segments:
        raise ParseError("No transcript text found in the file")
    return fmt, segments


def merge_turns(segments: list[Segment]) -> list[Turn]:
    """Merge consecutive segments of the same speaker into one turn."""
    turns: list[Turn] = []
    for seg in segments:
        if turns and turns[-1].speaker == seg.speaker:
            turn = turns[-1]
            turn.text = f"{turn.text} {seg.text}"
            if turn.start is None:
                turn.start = seg.start
            if seg.end is not None:
                turn.end = seg.end
        else:
            turns.append(Turn(seg.speaker, seg.text, seg.start, seg.end))
    return turns


def decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def parse_timestamp(value: str) -> float:
    parts = value.strip().replace(",", ".").split(":")
    seconds = float(parts[-1])
    minutes = int(parts[-2]) if len(parts) >= 2 else 0
    hours = int(parts[-3]) if len(parts) >= 3 else 0
    return hours * 3600 + minutes * 60 + seconds


def _clean(text: str) -> str:
    return " ".join(text.split())


def _label(raw: str) -> str:
    return _clean(raw.strip("[]() "))


def _number(value: object) -> float | None:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _accepted_labels(candidates: list[str | None]) -> set[str]:
    counts = Counter(c for c in candidates if c)
    return {label for label, n in counts.items() if n >= 2 or _STRONG_LABEL.match(label)}


def _fill_ends(segments: list[Segment]) -> list[Segment]:
    for seg, nxt in zip(segments, segments[1:]):
        if seg.end is None and nxt.start is not None:
            seg.end = nxt.start
    return segments


# Whisper / WhisperX JSON -----------------------------------------------------


def _word_speaker(words: object) -> str | None:
    if not isinstance(words, list):
        return None
    counts = Counter(w.get("speaker") for w in words if isinstance(w, dict) and w.get("speaker"))
    return counts.most_common(1)[0][0] if counts else None


def parse_whisper_json(text: str) -> list[Segment]:
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ParseError(f"Invalid JSON ({exc.msg}, line {exc.lineno})") from exc
    items = obj.get("segments") if isinstance(obj, dict) else obj
    if not isinstance(items, list):
        raise ParseError("The JSON file has no 'segments' list (expected Whisper or WhisperX output)")
    segments = []
    for item in items:
        if not isinstance(item, dict):
            continue
        body = _clean(str(item.get("text", "")))
        if not body:
            continue
        speaker = item.get("speaker") or _word_speaker(item.get("words")) or UNKNOWN
        segments.append(
            Segment(str(speaker), body, _number(item.get("start")), _number(item.get("end")))
        )
    return segments


# SRT / VTT ---------------------------------------------------------------------


def parse_subtitles(text: str) -> list[Segment]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    cues: list[tuple[float, float, str]] = []
    for block in re.split(r"\n\s*\n", text):
        lines = [line for line in block.split("\n") if line.strip()]
        for i, line in enumerate(lines):
            match = _CUE.match(line)
            if match:
                body = " ".join(lines[i + 1 :])
                cues.append((parse_timestamp(match["a"]), parse_timestamp(match["b"]), body))
                break
    if not cues:
        raise ParseError("No subtitle cues found (expected 'start --> end' lines)")

    rows = []  # (candidate label, text without label, full text, start, end, from voice tag)
    for start, end, body in cues:
        voice = _VOICE.search(body)
        full = _clean(_TAG.sub("", body))
        if voice:
            rows.append((_label(voice.group(1)), full, full, start, end, True))
            continue
        match = _SPEAKER_COLON.match(full)
        if match:
            rows.append((_label(match["spk"]), _clean(match["text"]), full, start, end, False))
        else:
            rows.append((None, full, full, start, end, False))

    accepted = _accepted_labels([r[0] for r in rows if not r[5]]) | {r[0] for r in rows if r[5]}
    segments: list[Segment] = []
    current = UNKNOWN
    for label, stripped, full, start, end, _ in rows:
        if label in accepted:
            current, body = label, stripped
        else:
            body = full
        if body:
            segments.append(Segment(current, body, start, end))
    return segments


# Plain text and Word ---------------------------------------------------------------


def parse_lines(lines: list[str]) -> list[Segment]:
    """Parse 'Speaker: text' lines, with optional [hh:mm:ss] timestamps."""
    # Each row: (timestamp before the label, label, timestamp of the label, text after the
    # label, whole line after the leading timestamp). A header is a label line such as
    # "Speaker 1  0:03" whose text follows on the next lines.
    rows: list[tuple[float | None, str | None, float | None, str, str]] = []
    timed_labels: set[str] = set()  # labels followed by a time, a sure sign of a speaker label
    pieces = (piece for raw in lines for piece in _TS_INSIDE.split(raw.strip()))
    for line in pieces:
        if not line:
            continue
        prefix_ts, rest = None, line
        match = _TS_PREFIX.match(line)
        if match:
            prefix_ts, rest = parse_timestamp(match["ts"]), match["rest"].strip()
        header = _SPEAKER_HEADER.match(rest)
        colon = None if header else _SPEAKER_COLON.match(rest)
        if header:
            rows.append((prefix_ts, _label(header["spk"]), parse_timestamp(header["ts"]), "", rest))
        elif colon:
            label, body = _label(colon["spk"]), _clean(colon["text"])
            label_ts = parse_timestamp(colon["ts"]) if colon["ts"] else None
            after = _TS_AFTER_LABEL.match(body)
            if label_ts is None and after:
                label_ts, body = parse_timestamp(after["a"] or after["b"]), after["rest"].strip()
            if label_ts is not None:
                timed_labels.add(label)
            rows.append((prefix_ts, label, label_ts, body, rest))
        else:
            rows.append((prefix_ts, None, None, "", rest))

    accepted = _accepted_labels([r[1] for r in rows]) | timed_labels
    segments: list[Segment] = []
    current = UNKNOWN
    pending: float | None = None  # a time on a line of its own, for the next label or text
    for prefix_ts, label, label_ts, body, rest in rows:
        if prefix_ts is not None and not rest:
            pending = prefix_ts
            continue
        ts = prefix_ts if prefix_ts is not None else pending
        pending = None
        if label is not None and label in accepted:
            current = label
            segments.append(Segment(current, body, label_ts if label_ts is not None else ts))
        elif ts is not None or not segments:
            segments.append(Segment(current, _clean(rest), ts))
        else:
            segments[-1].text = _clean(f"{segments[-1].text} {rest}")
    return _fill_ends([s for s in segments if s.text])


def _row_to_line(cells: list[str]) -> str:
    cells = [c for c in cells if c]
    if len(cells) < 2:
        return cells[0] if cells else ""
    ts = next((c for c in cells if re.fullmatch(rf"[\[(]?{_TS}[\])]?", c)), None)
    rest = [c for c in cells if c is not ts]
    prefix = f"[{ts.strip('[]()')}] " if ts else ""
    # Usual layouts: [time, speaker, text], [speaker, time, text], [speaker, text].
    if len(rest) >= 2 and len(rest[0]) <= 40 and len(rest[0].split()) <= 3:
        return f"{prefix}{rest[0]}: {' '.join(rest[1:])}"
    return prefix + " ".join(rest)


_HTML_BLOCKS = {
    "address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt", "figcaption",
    "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "ol", "p",
    "pre", "section", "table", "tbody", "thead", "tfoot", "ul",
}
_HTML_SKIP = {"head", "script", "style", "title", "noscript", "template", "svg"}


class _HtmlLines(HTMLParser):
    """Turn an HTML page into text lines: one per block element, one per table row."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self._buf: list[str] = []
        self._skip = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._data_cells = False  # the row has <td> cells, so it is more than a header row

    def _flush(self) -> None:
        text = _clean("".join(self._buf))
        self._buf = []
        if not text:
            return
        if self._cell is not None:
            self._cell.append(text)
        else:
            self.lines.append(text)

    def _end_row(self) -> None:
        self._end_cell()
        if self._row is not None and self._data_cells:
            self.lines.append(_row_to_line(self._row))
        self._row = None
        self._data_cells = False

    def _end_cell(self) -> None:
        self._flush()
        if self._cell is not None:
            if self._row is not None:
                self._row.append(" ".join(self._cell))
            elif self._cell:  # a cell outside any row keeps its text
                self.lines.append(" ".join(self._cell))
        self._cell = None

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "body":
            self._skip = 0  # a head left open ends here
        if tag in _HTML_SKIP:
            self._skip += 1
        elif tag == "tr":
            self._end_row()
            self._row = []
        elif tag in ("td", "th"):
            self._end_cell()
            self._cell = []
            self._data_cells |= tag == "td"
        elif tag in _HTML_BLOCKS:
            self._flush()

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        if tag in _HTML_BLOCKS:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in _HTML_SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in ("td", "th"):
            self._end_cell()
        elif tag in ("tr", "table"):
            self._end_row()
        elif tag in _HTML_BLOCKS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._buf.append(data)

    def close(self) -> None:
        super().close()
        self._end_row()
        self._flush()


def html_lines(text: str) -> list[str]:
    parser = _HtmlLines()
    parser.feed(text)
    parser.close()
    return parser.lines


# noScribe exports. noScribe (a Whisper transcription app) puts every phrase in
# <a name="ts_<start ms>_<end ms>_<speaker>">, one paragraph per turn, and begins a
# turn with "Speaker: [hh:mm:ss]". Overlapping speech has "//" before the speaker in
# the anchor name and sits between "//" marks in the text. Pauses read "(..)" or
# "(12 seconds pause)".
_NS_ANCHOR = re.compile(r"^ts_(\d+)_(\d+)_(.*)$")
_NS_MARK = re.compile(r"(?<![:/])//(?!/)")
_NS_PAUSE = re.compile(r"^(?:\((?:\.+|\d+[^()]{0,30})\)\s*)+$")
_BRACKET_TS = re.compile(rf"\[{_TS}\]")
_LEAD_LABEL = re.compile(rf"^(?P<spk>{_LABEL})\s*:\s*")
_NS_MIN_ANCHORS = 3


class _NoScribe(HTMLParser):
    """Collect the phrases of a noScribe page, and text typed outside them."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict] = []
        self._skip = 0
        self._in_anchor = False
        self._block = 0

    def _add(self, text: str) -> None:
        if self._in_anchor:
            self.items[-1]["parts"].append(text)
        elif text.strip():  # text outside the anchors continues the paragraph it sits in
            last = self.items[-1] if self.items else None
            if last is not None and last["block"] == self._block:
                last["parts"].append(text)
            else:
                self.items.append({"spk": None, "start": None, "end": None, "block": self._block, "parts": [text]})

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "body":
            self._skip = 0
        if tag in _HTML_SKIP:
            self._skip += 1
        elif tag == "br":
            self._add(" ")
        elif tag in _HTML_BLOCKS:
            self._block += 1
        elif tag == "a":
            found = _NS_ANCHOR.match(dict(attrs).get("name") or "")
            if found:
                self.items.append({
                    "spk": found[3].strip().lstrip("/").strip(),
                    "start": int(found[1]) / 1000,
                    "end": int(found[2]) / 1000,
                    "block": self._block,
                    "parts": [],
                })
                self._in_anchor = True

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        if tag == "br":
            self._add(" ")
        elif tag in _HTML_BLOCKS:
            self._block += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in _HTML_SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == "a":
            self._in_anchor = False
        elif tag in _HTML_BLOCKS:
            self._block += 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._add(data)


def parse_noscribe(text: str) -> list[Segment] | None:
    """Segments from a noScribe page, or None when the page has no noScribe anchors."""
    parser = _NoScribe()
    parser.feed(text)
    parser.close()
    items = parser.items
    if sum(1 for it in items if it["spk"] is not None) < _NS_MIN_ANCHORS:
        return None

    # Each phrase loses its time stamps and overlap marks; a leading "Label:" is read.
    pairs: Counter[tuple[str, str]] = Counter()
    for it in items:
        body = _clean(_NS_MARK.sub(" ", _BRACKET_TS.sub(" ", "".join(it["parts"]))))
        lead = _LEAD_LABEL.match(body)
        it["label"], it["rest"], it["body"] = (_label(lead["spk"]), body[lead.end():], body) if lead else (None, body, body)
        if it["spk"] and it["label"]:
            pairs[(it["spk"], it["label"])] += 1
    # The label written in the text wins over the anchor name, in case speakers were renamed.
    names: dict[str, str] = {}
    for (spk, label), _ in pairs.most_common():
        names.setdefault(spk, label)
    known = set(names.values()) | {it["spk"] for it in items if it["spk"]}

    segments: list[Segment] = []
    started = False
    for it in items:
        if it["spk"] is not None:
            started = True
        if not started:
            continue  # the title and settings noScribe writes above the transcript
        label = it["label"] if it["label"] in known else None
        body = it["rest"] if label else it["body"]
        if not body:
            continue
        if _NS_PAUSE.match(body):  # a pause belongs to the speech around it
            if segments:
                segments[-1].text = f"{segments[-1].text} {body}"
                if it["end"] is not None:
                    segments[-1].end = max(segments[-1].end or 0, it["end"])
            continue
        if label:  # the label a reader sees in the text decides
            speaker = label
        elif it["spk"]:
            speaker = names.get(it["spk"], it["spk"])
        else:
            speaker = segments[-1].speaker if segments else UNKNOWN
        segments.append(Segment(speaker, body, it["start"], it["end"]))
    return segments


def parse_html(text: str) -> tuple[str, list[Segment]]:
    segments = parse_noscribe(text)
    if segments is not None:
        return "noscribe-html", segments
    return "html", parse_lines(html_lines(text))


def parse_docx(data: bytes) -> list[Segment]:
    try:
        from docx import Document

        doc = Document(io.BytesIO(data))
    except Exception as exc:  # python-docx raises several unrelated types on bad files
        raise ParseError(f"Could not open the Word document ({exc})") from exc
    segments = parse_lines([p.text for p in doc.paragraphs])
    if any(s.speaker != UNKNOWN for s in segments):
        return segments
    rows = []
    for table in doc.tables:
        for row in table.rows:
            cells: list[str] = []
            for cell in row.cells:  # merged cells repeat, keep each once
                value = cell.text.strip()
                if not cells or cells[-1] != value:
                    cells.append(value)
            rows.append(_row_to_line(cells))
    table_segments = parse_lines(rows)
    return table_segments or segments
