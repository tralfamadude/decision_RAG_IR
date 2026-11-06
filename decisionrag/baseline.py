import math
import re
from collections import Counter, defaultdict


class BM25:
    """An exact lexical baseline with positive RSJ IDF, k1=1.2, and b=0.75."""

    def __init__(self, evidence: dict[str, str]):
        """Index complete evidence units using Unicode word tokens and case folding."""
        self.ids = sorted(evidence)
        self.lengths = {}
        self.postings = defaultdict(list)
        for evidence_id in self.ids:
            terms = Counter(re.findall(r"\w+", evidence[evidence_id].casefold()))
            self.lengths[evidence_id] = sum(terms.values())
            for term, count in terms.items():
                self.postings[term].append((evidence_id, count))
        self.average_length = sum(self.lengths.values()) / len(self.ids) if self.ids else 0

    def rank(self, text: str, *, k: int) -> list[tuple[str, float]]:
        """Score the full corpus, retaining zero-score candidates with ID tie breaks."""
        if type(k) is not int or k < 1:
            raise ValueError("k must be a positive integer")
        scores = dict.fromkeys(self.ids, 0.0)
        for term, query_frequency in Counter(re.findall(r"\w+", text.casefold())).items():
            postings = self.postings.get(term, ())
            idf = math.log(1 + (len(self.ids) - len(postings) + 0.5) / (len(postings) + 0.5))
            for evidence_id, frequency in postings:
                norm = 1.2 * (0.25 + 0.75 * self.lengths[evidence_id] / self.average_length)
                scores[evidence_id] += query_frequency * idf * frequency * 2.2 / (frequency + norm)
        return sorted(scores.items(), key=lambda row: (-row[1], row[0]))[:k]
