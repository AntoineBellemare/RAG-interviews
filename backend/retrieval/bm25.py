"""Okapi BM25 over folded, stemmed tokens. Small corpora fit comfortably in memory."""

from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np
import Stemmer

from .fold import is_lakota_word, key, tokens, words_with_folds

STOPWORDS = frozenset(
    """a about above after again against all am an and any are as at be because been before being below between
    both but by can could did do does doing down during each few for from further had has have having he her here
    hers herself him himself his how i if in into is it its itself just me more most my myself no nor not now of off
    on once only or other our ours ourselves out over own same she should so some such than that the their theirs
    them themselves then there these they this those through to too under until up very was we were what when where
    which while who whom why will with would you your yours yourself yourselves um uh mm hmm yeah okay oh like""".split()
)

_stemmer = Stemmer.Stemmer("english")


def analyze(text: str) -> list[str]:
    return _stemmer.stemWords([t for t in tokens(text) if t not in STOPWORDS])


def analyze_terms(folded_terms: list[str]) -> list[str]:
    """Analyze already folded terms (lexicon expansions) the same way as documents."""
    return _stemmer.stemWords([t for term in folded_terms for t in term.split() if t not in STOPWORDS])


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.n = len(docs)
        analyzed = [analyze(d) for d in docs]
        # Spelling key -> indexed terms, and the keys seen on words written with Lakota letters.
        self.key_terms: dict[str, set[str]] = defaultdict(set)
        self.lakota_keys: set[str] = set()
        for doc in docs:
            for word, folded in words_with_folds(doc):
                if folded in STOPWORDS:
                    continue
                k = key(folded)
                self.key_terms[k].add(_stemmer.stemWord(folded))
                if is_lakota_word(word):
                    self.lakota_keys.add(k)
        self.lengths = np.array([len(a) for a in analyzed], dtype=np.float32)
        self.avg = float(self.lengths.mean()) if self.n else 0.0
        postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for i, terms in enumerate(analyzed):
            for term, tf in Counter(terms).items():
                postings[term].append((i, tf))
        self.postings = {
            t: (np.array([d for d, _ in p], dtype=np.int32), np.array([f for _, f in p], dtype=np.float32))
            for t, p in postings.items()
        }

    def spelling_bridges(self, query: str) -> dict[str, list[str]]:
        """Other spellings in the corpus for query words, when either side uses Lakota letters.

        "wakan" in a question also searches "wakhan" when the transcripts write Wakȟáŋ, and
        the reverse. Plain English words never expand, so "three" stays apart from "tree".
        """
        bridges: dict[str, list[str]] = {}
        for word, folded in words_with_folds(query):
            if folded in STOPWORDS:
                continue
            k = key(folded)
            if is_lakota_word(word) or k in self.lakota_keys:
                own = _stemmer.stemWord(folded)
                others = sorted(t for t in self.key_terms.get(k, ()) if t != own)
                if others:
                    bridges[word] = others
        return bridges

    def idf(self, term: str) -> float:
        df = len(self.postings[term][0]) if term in self.postings else 0
        return math.log(1 + (self.n - df + 0.5) / (df + 0.5))

    def scores(self, query_terms: list[str]) -> np.ndarray:
        out = np.zeros(self.n, dtype=np.float32)
        if not self.n:
            return out
        norm = self.k1 * (1 - self.b + self.b * self.lengths / (self.avg or 1.0))
        for term, qtf in Counter(query_terms).items():
            if term not in self.postings:
                continue
            docs, tf = self.postings[term]
            out[docs] += qtf * self.idf(term) * tf * (self.k1 + 1) / (tf + norm[docs])
        return out
