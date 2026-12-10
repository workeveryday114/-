"""Document-length-adjusted lexical scoring for the open-question path."""
from collections import Counter
from math import log1p
import re

from question import STOP


TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
QUESTION_FILLER = frozenset(STOP | {
    "many", "much", "some", "where", "known", "available", "there", "under", "than",
    "regarding", "information", "kind", "different", "these", "various", "effect", "effects",
})


def lexical_terms(text):
    for word in TOKEN.findall(text.casefold()):
        if len(word) < 2 or word in QUESTION_FILLER:
            continue
        if len(word) > 4 and word.endswith("ies"):
            word = word[:-3] + "y"
        elif len(word) > 5 and word.endswith(("sses", "ches", "shes", "xes")):
            word = word[:-2]
        elif len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
            word = word[:-1]
        yield word


class LexicalIndex:
    def __init__(self, documents):
        self.documents = {}
        self.document_frequency = Counter()
        for key, title, abstract in documents:
            # Weight a title occurrence as two occurrences. Normalize length once
            # on the same weighted representation used for frequencies.
            counts = Counter(lexical_terms(title))
            counts.update(lexical_terms(title))
            counts.update(lexical_terms(abstract))
            self.documents[key] = (counts, sum(counts.values()))
            self.document_frequency.update(counts.keys())
        self.size = len(self.documents)
        self.average = sum(length for _, length in self.documents.values()) / max(self.size, 1) or 1.0

    def score(self, question):
        words = set(lexical_terms(question)) & self.document_frequency.keys()
        weights = {word: log1p((self.size - self.document_frequency[word] + 0.5)
                              / (self.document_frequency[word] + 0.5)) for word in sorted(words)}
        scores = {}
        for key, (counts, length) in self.documents.items():
            length_weight = 1.2 * (0.25 + 0.75 * length / self.average)
            scores[key] = sum(weight * counts[word] * 2.2 / (counts[word] + length_weight)
                              for word, weight in weights.items() if counts[word])
        return scores
