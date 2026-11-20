from __future__ import annotations

import io
from pathlib import Path

import pytest
from docx import Document

from backend.ingest.parse import ParseError, merge_turns, parse_file, parse_timestamp

FIXTURES = Path(__file__).parent / "fixtures"


def _parse(name: str) -> tuple[str, list]:
    return parse_file(name, (FIXTURES / name).read_bytes())


def test_timestamps():
    assert parse_timestamp("00:01:02,500") == 62.5
    assert parse_timestamp("1:05") == 65
    assert parse_timestamp("01:00:00.0") == 3600


def test_whisperx_json_speakers_and_merging():
    fmt, segments = _parse("synthetic_whisperx.json")
    assert fmt == "whisper-json"
    # The segment without a speaker takes the majority speaker of its words.
    assert segments[6].speaker == "SPEAKER_02"
    # The blank segment is dropped.
    assert all(s.text for s in segments)
    turns = merge_turns(segments)
    assert [t.speaker for t in turns] == [
        "SPEAKER_00", "SPEAKER_01", "SPEAKER_00", "SPEAKER_02", "SPEAKER_00", "SPEAKER_01", "SPEAKER_02",
    ]
    assert turns[0].start == 0.5 and turns[0].end == 8.9
    assert "Wakȟáŋ Tȟáŋka" in turns[1].text


def test_colon_text_keeps_inline_colons_and_continuations():
    fmt, segments = _parse("synthetic_colon.txt")
    assert fmt == "text"
    assert [s.speaker for s in segments] == ["Interviewer", "Person 2", "Interviewer", "Person 2", "Interviewer"]
    second = segments[1]
    assert second.start == 12
    assert "my uncle said: listen" in second.text
    assert second.text.endswith("That stayed with me for a long time.")
    assert second.end == 31  # filled from the next segment's start


def test_otter_style_headers():
    text = "Speaker 1  0:03\nHello, how are you?\n\nSpeaker 2  0:07\nFine, thanks.\nReally fine.\nSpeaker 1  0:12\nGood.\n"
    _, segments = parse_file("otter.txt", text.encode())
    assert [(s.speaker, s.start) for s in segments] == [("Speaker 1", 3), ("Speaker 2", 7), ("Speaker 1", 12)]
    assert segments[1].text == "Fine, thanks. Really fine."


def test_single_colon_line_is_not_a_speaker():
    text = "Speaker 1: We met in town.\nBack then he said: come here.\nSpeaker 2: Yes.\n"
    _, segments = parse_file("t.txt", text.encode())
    assert [s.speaker for s in segments] == ["Speaker 1", "Speaker 2"]
    assert segments[0].text == "We met in town. Back then he said: come here."


def test_srt_with_whisperx_tags():
    srt = (
        "1\n00:00:01,000 --> 00:00:03,000\n[SPEAKER_00]: Where did you grow up?\n\n"
        "2\n00:00:03,500 --> 00:00:06,000\n[SPEAKER_01]: Near the river.\n\n"
        "3\n00:00:06,000 --> 00:00:08,000\n[SPEAKER_01]: With my grandparents.\n"
    )
    fmt, segments = parse_file("a.srt", srt.encode("utf-8"))
    assert fmt == "srt"
    turns = merge_turns(segments)
    assert [(t.speaker, t.start, t.end) for t in turns] == [("SPEAKER_00", 1, 3), ("SPEAKER_01", 3.5, 8)]
    assert turns[1].text == "Near the river. With my grandparents."


def test_vtt_voice_tags():
    vtt = "WEBVTT\n\n00:01.000 --> 00:02.500\n<v Interviewer>Ready?</v>\n\n00:03.000 --> 00:05.000\n<v Anna>Yes.\n"
    fmt, segments = parse_file("a.vtt", vtt.encode())
    assert fmt == "vtt"
    assert [(s.speaker, s.text) for s in segments] == [("Interviewer", "Ready?"), ("Anna", "Yes.")]


def test_docx_paragraphs_and_tables():
    doc = Document()
    doc.add_paragraph("Interviewer: First question?")
    doc.add_paragraph("P1: First answer.")
    doc.add_paragraph("Interviewer: Second question?")
    buf = io.BytesIO()
    doc.save(buf)
    fmt, segments = parse_file("a.docx", buf.getvalue())
    assert fmt == "docx"
    assert [s.speaker for s in segments] == ["Interviewer", "P1", "Interviewer"]

    table_doc = Document()
    table = table_doc.add_table(rows=2, cols=3)
    for row, cells in zip(table.rows, [("00:00:04", "Speaker 1", "Hello there?"), ("00:00:09", "Speaker 2", "Hi.")]):
        for cell, value in zip(row.cells, cells):
            cell.text = value
    buf = io.BytesIO()
    table_doc.save(buf)
    _, segments = parse_file("b.docx", buf.getvalue())
    assert [(s.speaker, s.start, s.text) for s in segments] == [
        ("Speaker 1", 4, "Hello there?"),
        ("Speaker 2", 9, "Hi."),
    ]


def test_html_paragraphs_like_word():
    page = (
        '<html><head><meta charset="utf-8"><title>Interview 7</title><style>p {margin:0}</style></head>\n'
        "<body>\n"
        "<p class=MsoNormal><b>Interviewer:</b> Where did you first hear the word Wakȟ&aacute;ŋ?</p>\n"
        "<p class=MsoNormal><b><span>P7:</span></b><span> From my grandmother.</span><br>She said it often.</p>\n"
        "<p class=MsoNormal>She used it at night: listen, she said.</p>\n"
        "<script>var x = 1;</script>\n"
        "<p class=MsoNormal><b>Interviewer:</b> Thank&nbsp;you.</p>\n"
        "</body></html>"
    )
    fmt, segments = parse_file("p7.html", page.encode("utf-8"))
    assert fmt == "html"
    assert [s.speaker for s in segments] == ["Interviewer", "P7", "Interviewer"]
    assert segments[0].text == "Where did you first hear the word Wakȟáŋ?"
    assert segments[1].text == "From my grandmother. She said it often. She used it at night: listen, she said."
    assert segments[2].text == "Thank you."


def test_html_label_time_and_text_in_separate_blocks():
    page = (
        "<body>"
        '<div class="seg"><div class="spk">Speaker 1:</div><div class="ts">00:00:04</div>'
        '<div class="txt"><span>Hello </span><span>there?</span></div></div>'
        '<div class="seg"><div class="spk">Speaker 2:</div><div class="ts">00:00:09</div><div class="txt">Hi.</div></div>'
        # The time can also come before the label.
        "<p>[00:00:15]</p><p>Speaker 1:</p><p>Good.</p>"
        "</body>"
    )
    _, segments = parse_file("s.htm", page.encode())
    assert [(s.speaker, s.start, s.text) for s in segments] == [
        ("Speaker 1", 4, "Hello there?"),
        ("Speaker 2", 9, "Hi."),
        ("Speaker 1", 15, "Good."),
    ]
    assert segments[0].end == 9


def test_time_after_the_label_and_inside_a_turn():
    page = (
        "<body><p>Interview with participant 19, recorded at home.</p>"
        "<p><b>Interviewer:</b> [00:00:05] Where did you grow up?</p>"
        "<p><b>Ann Sample:</b> [00:00:09] Near the river, with my grandparents [00:00:21] and my aunt.</p>"
        "<p><b>Interviewer:</b> [00:00:30] Thank you.</p>"
        "<p><b>Ann Sample:</b> [00:00:33] Then at 10:30 we left [laughs].</p>"
        "<p><b>Visitor:</b> [00:00:40] Hello.</p>"
        "</body>"
    )
    _, segments = parse_file("p19.html", page.encode())
    assert [(s.speaker, s.start, s.text) for s in segments] == [
        ("UNKNOWN", None, "Interview with participant 19, recorded at home."),
        ("Interviewer", 5, "Where did you grow up?"),
        ("Ann Sample", 9, "Near the river, with my grandparents"),
        ("Ann Sample", 21, "and my aunt."),
        ("Interviewer", 30, "Thank you."),
        ("Ann Sample", 33, "Then at 10:30 we left [laughs]."),
        ("Visitor", 40, "Hello."),  # appears once, accepted because a time follows the label
    ]
    turns = merge_turns(segments)
    assert [(t.speaker, t.start) for t in turns][2] == ("Ann Sample", 9)
    assert turns[2].text == "Near the river, with my grandparents and my aunt."


def test_bracketed_time_before_the_label_colon_stays_with_the_label():
    text = "Speaker 1 [00:00:03]: Hello.\nSpeaker 2 [00:00:07]: Hi, how are you?\n"
    _, segments = parse_file("b.txt", text.encode())
    assert [(s.speaker, s.start, s.text) for s in segments] == [
        ("Speaker 1", 3, "Hello."),
        ("Speaker 2", 7, "Hi, how are you?"),
    ]


def test_noscribe_export():
    fmt, segments = _parse("synthetic_noscribe.html")
    assert fmt == "noscribe-html"
    turns = merge_turns(segments)
    assert [(t.speaker, t.start, t.end) for t in turns] == [
        ("Int", 2.1, 15.0),
        ("P99", 15.0, 15.6),  # overlapping speech goes to its own speaker
        ("Int", 15.6, 19.0),
        ("P99", 19.0, 33.0),
        ("Int", 33.0, 34.0),
        ("P99", 34.0, 40.0),
        ("Int", 40.0, 44.0),
        ("P99", 44.0, 52.0),
    ]
    # The title and settings above the transcript, labels, times and overlap marks are gone.
    assert turns[0].text == (
        "Thanks for meeting me today. (..) I would like to hear about the words your family used for the sacred pipe,"
    )
    assert turns[1].text == "Mm-hmm."
    assert turns[2].text == "and where did you first hear them?"
    assert turns[3].text == "My grandmother called it čhaŋnúŋpa. (12 seconds pause) She said it softly."
    assert turns[-1].text == "Yes, two other words. (..) One was for the bowl."


def test_noscribe_speakers_renamed_in_the_text():
    page = (
        '<p><a name="ts_0_1000_S00">Int: [00:00:00] First question?</a></p>'
        '<p><a name="ts_1000_3000_S01">P5: [00:00:01] First answer.</a><a name="ts_3000_4000_S01"> More.</a></p>'
        '<p><a name="ts_4000_5000_S00">Int: [00:00:04] Thanks.</a><a name="ts_5000_6000_S00"> Bye.</a></p>'
    )
    _, segments = parse_file("r.html", page.encode())
    assert [s.speaker for s in segments] == ["Int", "P5", "P5", "Int", "Int"]


def test_html_table_rows():
    page = (
        "<table><tr><th>Time</th><th>Speaker</th><th>Text</th></tr>"
        "<tr><td>00:00:04</td><td>Speaker 1</td><td><p>Hello</p><p>there?</p></td></tr>"
        "<tr><td>00:00:09</td><td>Speaker 2</td><td>Hi.</td></tr></table>"
    )
    _, segments = parse_file("t.html", page.encode())
    assert [(s.speaker, s.start, s.text) for s in segments] == [
        ("Speaker 1", 4, "Hello there?"),
        ("Speaker 2", 9, "Hi."),
    ]


def test_utf16_and_cp1252_text():
    text = "Speaker 1: Wakȟáŋ\nSpeaker 2: ok\n"
    _, segments = parse_file("u.txt", text.encode("utf-16"))
    assert segments[0].text == "Wakȟáŋ"
    _, segments = parse_file("c.txt", "Speaker 1: café\nSpeaker 2: ok\n".encode("cp1252"))
    assert segments[0].text == "café"


def test_errors():
    with pytest.raises(ParseError, match="Unsupported"):
        parse_file("audio.mp3", b"x")
    with pytest.raises(ParseError, match="segments"):
        parse_file("x.json", b'{"text": "no segments"}')
    with pytest.raises(ParseError, match="cues"):
        parse_file("x.srt", b"just text")
    with pytest.raises(ParseError, match="No transcript text"):
        parse_file("x.txt", b"   \n  \n")
