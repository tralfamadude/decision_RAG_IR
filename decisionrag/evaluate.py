import math
from collections.abc import Mapping, Sequence


def retrieval_metrics(
    ranking: Sequence[str], qrels: Mapping[str, int], *, k: int
) -> dict[str, float] | None:
    if type(k) is not int or k < 1:
        raise ValueError("k must be a positive integer")
    relevant = {evidence_id: grade for evidence_id, grade in qrels.items() if grade > 0}
    if not relevant:
        return None
    seen = set()
    hits = 0
    dcg = 0.0
    for rank, evidence_id in enumerate(ranking[:k], start=1):
        if evidence_id in relevant and evidence_id not in seen:
            hits += 1
            dcg += relevant[evidence_id] / math.log2(rank + 1)
        seen.add(evidence_id)
    ideal = sum(
        grade / math.log2(rank + 1)
        for rank, grade in enumerate(sorted(relevant.values(), reverse=True)[:k], start=1)
    )
    return {"recall": hits / len(relevant), "hit": float(hits > 0), "ndcg": dcg / ideal}
