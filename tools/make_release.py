"""Build the zip that users receive.

    uv run python tools/make_release.py

The zip holds the app's code, the built web interface, the installers, the example interviews
and the installation guide, inside one folder named "Interview Explorer". It is built from a
list of what to include, so project data (projects/), source transcripts (data/) and the Python
environment stay out. The script checks this again before writing and prints counts only.
"""

from __future__ import annotations

import base64
import re
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOLDER = "Interview Explorer"
GUIDE_SOURCE = ROOT / "docs" / "installation-guide.html"
GUIDE_NAME = "Installation guide.html"

INCLUDE = [
    "backend/**/*.py",
    "frontend/dist/**/*",
    "examples/README.md",
    "examples/load_example.py",
    "examples/generate_interviews.py",
    "examples/synthetic-interviews/I-*.json",
    "examples/synthetic-interviews/briefs.json",
    "tools/shape_copy.py",
    "install.ps1",
    "install.sh",
    "Install Interview Explorer.bat",
    "Install Interview Explorer.command",
    "Start Interview Explorer.bat",
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "README.md",
    "PLAN.md",
]
FORBIDDEN = ("projects/", "data/", ".venv/", "frontend/node_modules/", "frontend/src/", "tests/", "release/")
TRANSCRIPT_TYPES = {".html", ".htm", ".docx", ".srt", ".vtt", ".txt"}
ALLOWED_TRANSCRIPT_TYPES = {"frontend/dist/index.html"}
EXECUTABLE = {".sh", ".command"}
WINDOWS_TEXT = {".bat", ".ps1"}
MAX_FILE_MB = 50


def files() -> list[str]:
    found: set[str] = set()
    for pattern in INCLUDE:
        matches = [p for p in ROOT.glob(pattern) if p.is_file()]
        if not matches:
            sys.exit(f"Nothing matches {pattern}. Is the folder complete?")
        found.update(p.relative_to(ROOT).as_posix() for p in matches if "__pycache__" not in p.parts)
    return sorted(found)


def check(names: list[str]) -> None:
    problems = [n for n in names if n.startswith(FORBIDDEN)]
    problems += [n for n in names if Path(n).suffix.lower() in TRANSCRIPT_TYPES and n not in ALLOWED_TRANSCRIPT_TYPES]
    problems += [n for n in names if (ROOT / n).stat().st_size > MAX_FILE_MB * 2**20]
    if problems:
        sys.exit(f"Stopped. {len(problems)} file(s) must stay out of the release (data, transcripts or oversized files).")
    dist = ROOT / "frontend" / "dist" / "index.html"
    newest_source = max(p.stat().st_mtime for p in (ROOT / "frontend" / "src").rglob("*") if p.is_file())
    if newest_source > dist.stat().st_mtime:
        sys.exit("The web interface changed since its last build. Run: cd frontend && npm run build")


def guide_html() -> bytes:
    """The guide with its images inlined, so it opens as one file."""
    html = GUIDE_SOURCE.read_text(encoding="utf-8")

    def inline(match: re.Match) -> str:
        image = GUIDE_SOURCE.parent / match.group(1)
        mime = "image/png" if image.suffix.lower() == ".png" else "image/jpeg"
        data = base64.b64encode(image.read_bytes()).decode()
        return f'src="data:{mime};base64,{data}"'

    html = re.sub(r'src="(guide/[^"]+\.(?:png|jpe?g))"', inline, html)
    if 'src="guide/' in html:
        sys.exit("The guide names an image that could not be inlined.")
    return html.encode("utf-8")


def content(name: str) -> bytes:
    data = (ROOT / name).read_bytes()
    suffix = Path(name).suffix.lower()
    if suffix in WINDOWS_TEXT:
        data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    elif suffix in EXECUTABLE:
        data = data.replace(b"\r\n", b"\n")
    return data


def add(zf: zipfile.ZipFile, name: str, data: bytes, executable: bool = False) -> None:
    info = zipfile.ZipInfo(f"{FOLDER}/{name}")
    info.create_system = 3  # Unix, so macOS keeps the permissions below
    info.external_attr = (0o100755 if executable else 0o100644) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    zf.writestr(info, data)


def main() -> int:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    names = files()
    check(names)
    out_dir = ROOT / "release"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / f"Interview-Explorer-{version}.zip"
    with zipfile.ZipFile(out, "w") as zf:
        for name in names:
            add(zf, name, content(name), executable=Path(name).suffix in EXECUTABLE)
        add(zf, GUIDE_NAME, guide_html())
    with zipfile.ZipFile(out) as zf:
        listed = zf.namelist()
    if any(n.removeprefix(f"{FOLDER}/").startswith(FORBIDDEN) for n in listed):
        out.unlink()
        sys.exit("Stopped. The written zip held a forbidden folder, so it was deleted.")
    print(f"Wrote {out.relative_to(ROOT)} with {len(listed)} files, {out.stat().st_size / 2**20:.1f} MB.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
