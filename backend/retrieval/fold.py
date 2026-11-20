"""Spelling folding for Lakota and English text.

fold() lowercases, strips accents and carons, maps ŋ to n and removes apostrophes:
mitákuye oyás'iŋ becomes "mitakuye oyasin" and Wakȟáŋ Tȟáŋka becomes "wakhan thanka".

key() also drops the aspiration h after k, p, t and c, which popular spellings leave
out or keep inconsistently: Wakȟáŋ Tȟáŋka, Wakan Tanka and wakan tanka share the key
"wakan tanka", čhaŋnúŋpa, chanunpa and canunpa share "canunpa". Keys collide for some
English words (three and tree), so they serve lexicon matching and spelling bridges
around words written with Lakota letters, never plain English search.
"""

from __future__ import annotations

import re
import unicodedata

_MAP = str.maketrans(
    {
        "ŋ": "n",
        "Ŋ": "n",
        "ʼ": "'",
        "’": "'",
        "‘": "'",
        "`": "'",
        "´": "'",
        "ʔ": "'",
        "ø": "o",
        "æ": "ae",
        "ß": "ss",
    }
)
_WORD = re.compile(r"[\w'’ʼ`´ʔ]+", re.UNICODE)
_TOKEN = re.compile(r"[a-z0-9]+")
_LAKOTA_MARKS = re.compile(r"[ȟȞǧǦčČšŠžŽŋŊáéíóúÁÉÍÓÚ]")
_INNER_APOSTROPHE = re.compile(r"\w['’ʼ]\w")
_ENGLISH_CONTRACTION = re.compile(r"(?i)^[a-z]+(?:['’](?:s|m|re|ll|ve|d)|n['’]t)$")


def is_lakota_word(word: str) -> bool:
    """Written with Lakota letters: a caron, ŋ or accent, or an inner glottal-stop apostrophe (oyás'iŋ).

    English contractions (it's, don't) and single letters do not count.
    """
    if len(word) < 2:
        return False
    if _LAKOTA_MARKS.search(word):
        return True
    return bool(_INNER_APOSTROPHE.search(word)) and not _ENGLISH_CONTRACTION.match(word)


_ASPIRATION = re.compile(r"([kptc])h")


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.translate(_MAP))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.replace("'", "").lower()


_DOUBLE = re.compile(r"([a-z])\1+")


def key(folded: str) -> str:
    """Looser spelling key of already folded text: drops aspiration h and collapses
    doubled letters (čhaŋnúŋpa folds to "channunpa", popularly written chanunpa)."""
    return _DOUBLE.sub(r"\1", _ASPIRATION.sub(r"\1", folded))


def tokens(text: str) -> list[str]:
    """Folded word tokens."""
    return _TOKEN.findall(fold(text))


def words_with_folds(text: str) -> list[tuple[str, str]]:
    """(original word, folded word) pairs, used to report the surface form of a match."""
    out = []
    for match in _WORD.finditer(text):
        word = match.group().strip("'’‘`´")  # quote marks around a word, as in 'ska'
        folded = "".join(_TOKEN.findall(fold(word)))
        if folded:
            out.append((word, folded))
    return out
