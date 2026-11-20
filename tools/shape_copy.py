"""Write a shape-only copy of a transcript, to show its layout without its words.

Every letter becomes x or X and every digit 0. Accents and combining marks are
removed. Punctuation, spaces, line breaks and HTML markup stay, so the copy shows
how the file is laid out (speaker labels, timestamps, paragraphs, tables) while
the words themselves are gone.

In HTML files, tag names, attribute names, class names, inline styles, layout
attributes and the generator meta tag stay as written. Quoted strings and
comment or bookmark references inside inline styles are shaped. Text, comments,
scripts and every other attribute value are shaped like the text. Style sheets
are replaced by their length.

Usage:
    uv run python tools/shape_copy.py data/P19_Interview.html

This writes data/redacted/P19_Interview.shape.txt, with a summary and excerpts
from the start, middle and end of the file. The console shows counts only.
Read the copy yourself before sharing it with anyone.
"""

from __future__ import annotations

import re
import sys
import traceback
import unicodedata
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "redacted"

KEEP_ATTRS = {
    "class", "lang", "xml:lang", "dir", "type", "rel", "charset", "http-equiv",
    "align", "valign", "width", "height", "colspan", "rowspan", "border",
    "cellpadding", "cellspacing", "span", "start", "media",
}
KEEP_META = {"generator", "progid", "originator", "content-type", "viewport"}
SHAPED_STYLE = ("mso-comment", "mso-bookmark", "mso-field")
QUOTED = re.compile(r"(['\"]).*?\1")

HEAD_CHARS = 4_000
START_CHARS = 15_000
MIDDLE_CHARS = 5_000
END_CHARS = 3_000

LABEL_ONLY = re.compile(r"^[\[(]?[A-Za-z][\w .'’-]{0,30}[\])]?\s*:$")
LABEL_START = re.compile(r"^[\[(]?[A-Za-z][\w .'’-]{0,30}[\])]?\s*:\s+\S")
TIMESTAMP = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")


def shape(text: str) -> str:
    out = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat in ("Lu", "Lt"):
            out.append("X")
        elif cat[0] == "L":
            out.append("x")
        elif cat[0] == "N":
            out.append("0")
        elif cat[0] == "M":
            continue
        else:
            out.append(ch)
    return "".join(out)


class TextStats:
    def __init__(self) -> None:
        self.pieces = self.words = self.label_only = self.label_start = self.timestamps = 0

    def add(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        self.pieces += 1
        self.words += len(text.split())
        if LABEL_ONLY.match(text):
            self.label_only += 1
        elif LABEL_START.match(text):
            self.label_start += 1
        if TIMESTAMP.search(text):
            self.timestamps += 1


class Shaper(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.raw: str | None = None
        self.tags: Counter[str] = Counter()
        self.classes: Counter[str] = Counter()
        self.styles: Counter[str] = Counter()
        self.text = TextStats()
        self.style_chars = self.script_chars = self.comment_chars = 0

    def _style(self, value: str) -> str:
        decls = []
        for decl in value.split(";"):
            if ":" not in decl:
                decls.append(shape(decl))
                continue
            prop, val = decl.split(":", 1)
            name = prop.strip().lower()
            if name.startswith(SHAPED_STYLE):
                val = shape(val)
            else:
                val = QUOTED.sub(lambda m: shape(m.group(0)), val)
            self.styles[f"{name}:{' '.join(val.split())}"] += 1
            decls.append(f"{prop}:{val}")
        return ";".join(decls)

    def _attrs(self, tag: str, attrs: list[tuple[str, str | None]]) -> str:
        keep_content = tag == "meta" and any(
            k in ("name", "http-equiv") and (v or "").strip().lower() in KEEP_META for k, v in attrs
        )
        parts = []
        for name, value in attrs:
            if value is None:
                parts.append(f" {name}")
                continue
            if name == "class":
                self.classes.update(value.split())
                kept = value
            elif name == "style":
                kept = self._style(value)
            elif (
                name in KEEP_ATTRS
                or name.startswith("xmlns")
                or (tag == "meta" and name in ("name", "http-equiv"))
                or (keep_content and name == "content")
            ):
                kept = value
            else:
                kept = shape(value)
            parts.append(f' {name}="{kept.replace(chr(34), "&quot;")}"')
        return "".join(parts)

    def handle_starttag(self, tag, attrs):
        self.tags[tag] += 1
        self.out.append(f"<{tag}{self._attrs(tag, attrs)}>")
        if tag in ("script", "style"):
            self.raw = tag

    def handle_startendtag(self, tag, attrs):
        self.tags[tag] += 1
        self.out.append(f"<{tag}{self._attrs(tag, attrs)}/>")

    def handle_endtag(self, tag):
        self.out.append(f"</{tag}>")
        if tag == self.raw:
            self.raw = None

    def handle_data(self, data):
        if self.raw == "style":
            self.style_chars += len(data)
            self.out.append(f"/* {len(data)} characters of CSS removed */" if data.strip() else data)
        elif self.raw == "script":
            self.script_chars += len(data)
            self.out.append(shape(data))
        else:
            self.text.add(data)
            self.out.append(shape(data).replace("\xa0", "&nbsp;"))

    def handle_comment(self, data):
        self.comment_chars += len(data)
        self.out.append(f"<!--{shape(data)}-->")

    def handle_decl(self, decl):
        self.out.append(f"<!{decl}>")

    def handle_pi(self, data):
        self.out.append(f"<?{data if data.lower().startswith('xml') else shape(data)}>")

    def unknown_decl(self, data):
        self.out.append(f"<![{shape(data) if data.upper().startswith('CDATA[') else data}]>")


def decode(data: bytes) -> tuple[str, str]:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16"
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8"), "utf-8 with BOM"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), "not utf-8, read as cp1252"


def excerpt(body: str) -> str:
    total = START_CHARS + MIDDLE_CHARS + END_CHARS
    if len(body) <= total:
        return body
    mid = max(START_CHARS, len(body) // 2 - MIDDLE_CHARS // 2)
    mid = min(mid, len(body) - END_CHARS - MIDDLE_CHARS)
    out, done = body[:START_CHARS], START_CHARS
    for start, end in ((mid, mid + MIDDLE_CHARS), (len(body) - END_CHARS, len(body))):
        if start > done:
            out += f"\n\n[... {start - done} characters skipped ...]\n\n"
        out += body[start:end]
        done = end
    return out


def counted(counter: Counter[str], limit: int) -> str:
    rows = [f"  {n:>7}  {key}" for key, n in counter.most_common(limit)]
    if len(counter) > limit:
        rows.append(f"  ({len(counter) - limit} more)")
    return "\n".join(rows) or "  (none)"


def run(src: Path) -> tuple[Path, dict[str, int]]:
    data = src.read_bytes()
    text, encoding = decode(data)
    is_html = src.suffix.lower() in (".html", ".htm")
    lines = [
        f"Shape-only copy of {src.name}",
        "",
        "Letters became x or X and digits became 0. Accents and combining marks were removed.",
        "Punctuation, spaces, line breaks and markup are as in the original.",
    ]
    stats = {"bytes": len(data), "characters": len(text), "lines": text.count("\n") + 1}
    if is_html:
        shaper = Shaper()
        shaper.feed(text)
        shaper.close()
        doc = "".join(shaper.out)
        lines += [
            "Kept as written: tag names, attribute names, class names, layout attributes,",
            "inline styles (their quoted strings and comment or bookmark references are shaped)",
            "and the generator meta tag. Every other attribute value, all text, comments and",
            "scripts are shaped. Style sheets are replaced by their length.",
        ]
        stats |= {
            "elements": sum(shaper.tags.values()),
            "distinct classes": len(shaper.classes),
            "text pieces": shaper.text.pieces,
            "words": shaper.text.words,
            "pieces that are only a label (Xxxx:)": shaper.text.label_only,
            "pieces that start with a label (Xxxx: xxx)": shaper.text.label_start,
            "pieces with a time (00:00)": shaper.text.timestamps,
            "style sheet characters": shaper.style_chars,
            "script characters": shaper.script_chars,
            "comment characters": shaper.comment_chars,
        }
        found = re.search(r"<body\b", doc)
        head, body = (doc[: found.start()], doc[found.start() :]) if found else ("", doc)
        head_part = head[:HEAD_CHARS]
        if len(head) > HEAD_CHARS:
            head_part += f"\n\n[... {len(head) - HEAD_CHARS} characters of the head skipped ...]\n"
        sections = [
            ("Elements", counted(shaper.tags, 40)),
            ("Class names", counted(shaper.classes, 40)),
            ("Inline style declarations", counted(shaper.styles, 30)),
            ("Head", head_part),
            ("Body: start, middle and end", excerpt(body)),
        ]
    else:
        stats_text = TextStats()
        for line in text.splitlines():
            stats_text.add(line)
        stats |= {
            "non-empty lines": stats_text.pieces,
            "words": stats_text.words,
            "lines that start with a label (Xxxx: xxx)": stats_text.label_start,
            "lines with a time (00:00)": stats_text.timestamps,
        }
        sections = [("Text: start, middle and end", excerpt(shape(text)))]

    lines += ["", "== Summary ==", f"  encoding: {encoding}"]
    lines += [f"  {key}: {value}" for key, value in stats.items()]
    for title, body_text in sections:
        lines += ["", f"== {title} ==", body_text]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{src.stem}.shape.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out, stats


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python tools/shape_copy.py <transcript file>")
        return 2
    try:
        out, stats = run(Path(argv[0]))
    except Exception as exc:  # report the error type and our own line only, never its message
        here = [f.lineno for f in traceback.extract_tb(exc.__traceback__) if f.filename == __file__]
        print(f"Failed: {type(exc).__name__} at shape_copy.py line {here[-1] if here else '?'}")
        return 1
    print(f"Wrote {out.relative_to(ROOT)}")
    for key, value in stats.items():
        print(f"  {key}: {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
