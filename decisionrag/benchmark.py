import argparse
import hashlib
import json
import platform
import random
import sys
import time
import zipfile
from dataclasses import asdict
from pathlib import Path

from .baseline import BM25
from .evaluate import retrieval_metrics
from .multidoc2dial import PREPARATION_VERSION, REFERENCE_COUNTS, prepare_corpus, prepare_dialogues, select_dialogues
from .store import publish_corpus, open_corpus


ARCHIVE_SHA256 = "f0c034c249663d7b3cb08b19cf2cc2c3d101372485be982621d4711931a1ce00"
UPSTREAM_COMMIT = "2456a5609b447e1a12b716f4d658728f346f3041"
LOADER_REVISION = "1108a969d076f04c7367f0c2427d1c5d6d6bdaa0"
SEED = 20261103
DEVIATIONS = [
    "Passages retain exact source slices rather than the upstream whitespace-normalized, heading-prefixed text.",
    "Queries use chronological observed utterances, with five prior turns plus the current user turn.",
    "BM25 uses Unicode word tokens, case folding, positive RSJ IDF, k1=1.2, b=0.75, and exact lengths.",
    "BM25 evidence includes original title, heading path, and full source text; it supplies no navigation candidates.",
    "Navigation uses the project's relevance instructions rather than the paper's exact conversational prompt wording.",
]


def summarize_rankings(rankings: dict[str, list[str] | None], qrels: dict[str, dict[str, int]]) -> dict:
    """Keep failed attempts in labeled denominators and count unlabeled inputs separately."""
    metrics = {}
    for k in (1, 5, 10):
        rows = [retrieval_metrics(ranking or [], qrels.get(query_id, {}), k=k)
                for query_id, ranking in rankings.items()]
        defined = [row for row in rows if row is not None]
        metrics[str(k)] = {key: sum(row[key] for row in defined) / len(defined) if defined else None
                           for key in ("recall", "hit", "ndcg")}
    return {"attempted_queries": len(rankings), "failed_queries": sum(r is None for r in rankings.values()),
            "unlabeled_queries": sum(not any(grade > 0 for grade in qrels.get(q, {}).values()) for q in rankings),
            "metrics": metrics}


def query_text(example) -> str:
    """Give BM25 the same five preceding utterances and current user text as navigation."""
    return "\n".join([turn.text for turn in example.history[-5:]] + [example.query.text])


def paired_dialogue_intervals(left: dict, right: dict, qrels: dict, dialogue_ids: dict) -> dict | None:
    """Bootstrap paired Recall differences, resampling whole dialogues (2000 draws)."""
    shared = sorted(left.keys() & right.keys())
    groups = {}
    for query_id in shared:
        if any(grade > 0 for grade in qrels.get(query_id, {}).values()):
            groups.setdefault(dialogue_ids[query_id], []).append(query_id)
    if not groups:
        return None
    result = {}
    for k in (1, 5, 10):
        differences = {query_id: retrieval_metrics(left[query_id] or [], qrels[query_id], k=k)["recall"]
                       - retrieval_metrics(right[query_id] or [], qrels[query_id], k=k)["recall"]
                       for query_ids in groups.values() for query_id in query_ids}
        totals = [(sum(differences[q] for q in groups[dialogue_id]), len(groups[dialogue_id]))
                  for dialogue_id in sorted(groups)]
        rng = random.Random(SEED)
        draws = []
        for _ in range(2000):
            sample = rng.choices(totals, k=len(totals))
            draws.append(sum(total for total, _ in sample) / sum(count for _, count in sample))
        draws.sort()
        result[str(k)] = {"difference": sum(differences.values()) / len(differences),
                          "low": draws[int(0.025 * (len(draws) - 1))], "high": draws[int(0.975 * (len(draws) - 1))],
                          "queries": len(differences), "dialogues": len(groups)}
    return result


def _write_json(path: Path, value) -> None:
    """Create an artifact without overwriting an earlier run."""
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def prepare_and_run_bm25(archive_path: Path, output: Path) -> dict:
    """Validate the pinned public snapshot and evaluate the frozen 12/40-dialogue pilot."""
    payload = archive_path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != ARCHIVE_SHA256:
        raise ValueError(f"Dataset checksum differs for {archive_path}; verify the source snapshot before preparation")
    with zipfile.ZipFile(archive_path) as archive:
        # Read known members directly; archive paths never become filesystem paths.
        prepared = prepare_corpus(json.loads(archive.read("multidoc2dial/multidoc2dial_doc.json")), expected_counts=REFERENCE_COUNTS)
        splits = {}
        for split, count in (("train", 12), ("validation", 40)):
            examples, labels = prepare_dialogues(
                json.loads(archive.read(f"multidoc2dial/multidoc2dial_dial_{split}.json")), prepared, "multidoc2dial")
            if split == "validation" and len(examples) != 4201:
                raise ValueError(f"Expected 4201 validation queries, observed {len(examples)}")
            chosen = select_dialogues([ex.dialogue_id for ex in examples], count, SEED)
            selected = tuple(sorted((ex for ex in examples if ex.dialogue_id in chosen),
                                    key=lambda ex: (ex.dialogue_id, ex.turn_id)))
            ids = {ex.query.query_id for ex in selected}
            splits[split] = (chosen, selected, tuple(label for label in labels if label.query_id in ids), len(examples))
        readme = archive.read("multidoc2dial/README.md").decode("utf-8")
    output.mkdir(parents=True, mode=0o700)
    _write_json(output / "dataset-readme.json", {"text": readme, "license": "Apache-2.0 per IBM dataset card"})
    _write_json(output / "span-map.json", [
        {"domain": domain, "document_id": document_id, "span_id": span_id, "evidence_id": evidence_id}
        for (domain, document_id, span_id), evidence_id in prepared.span_to_evidence.items()
    ])
    source = {"archive_sha256": ARCHIVE_SHA256, "upstream_commit": UPSTREAM_COMMIT,
              "loader_revision": LOADER_REVISION, "counts": prepared.counts}
    root = output / "corpora"
    revision = publish_corpus(root, "multidoc2dial", prepared.nodes, documents=prepared.documents,
                              source_manifest=source, build_config={"preparation_version": PREPARATION_VERSION})
    documents = {doc.source_id: doc for doc in prepared.documents}
    evidence = {node.source_id: documents[node.document_id].title + "\n" + " / ".join(node.section_path) + "\n" + node.text
                for node in prepared.nodes if node.text is not None}
    index_start = time.perf_counter()
    index = BM25(evidence)
    index_seconds = time.perf_counter() - index_start
    reports, manifests = {}, {}
    for split, (dialogue_ids, examples, labels, total) in splits.items():
        qrels = {label.query_id: {label.evidence_id: label.grade} for label in labels}
        rankings, rows, durations = {}, [], []
        for example in examples:
            start = time.perf_counter()
            ranking = index.rank(query_text(example), k=20)
            duration = time.perf_counter() - start
            durations.append(duration)
            rankings[example.query.query_id] = [evidence_id for evidence_id, _ in ranking]
            rows.append({"query_id": example.query.query_id, "dialogue_id": example.dialogue_id,
                         "ranking": [{"rank": rank, "evidence_id": evidence_id, "score": score}
                                     for rank, (evidence_id, score) in enumerate(ranking, 1)], "seconds": duration})
        manifests[split] = {"dialogue_ids": dialogue_ids, "query_ids": list(rankings), "source_query_count": total}
        reports[split] = summarize_rankings(rankings, qrels)
        reports[split]["mean_query_seconds"] = sum(durations) / len(durations)
        _write_json(output / f"{split}-queries.json", [asdict(example) for example in examples])
        _write_json(output / f"{split}-qrels.json", qrels)
        _write_json(output / f"{split}-bm25-rankings.json", rows)
    with open_corpus(root, "multidoc2dial") as corpus:
        hierarchy_hash = corpus.manifest["hierarchy_hash"]
    manifest = {"dataset": source, "preparation_version": PREPARATION_VERSION,
                "corpus_revision": revision, "hierarchy_hash": hierarchy_hash, "seed": SEED,
                "package_lock_hash": hashlib.sha256(Path("requirements.txt").read_bytes()).hexdigest(),
                "python": sys.version, "platform": platform.platform(), "selection": manifests,
                "deviations": DEVIATIONS, "index_build_seconds": index_seconds,
                "code_hashes": {name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest()
                                for name in ("baseline.py", "benchmark.py", "multidoc2dial.py", "evaluate.py")}}
    _write_json(output / "manifest.json", manifest)
    _write_json(output / "bm25-report.json", reports)
    return reports


def main(argv=None) -> int:
    """Prepare and benchmark offline; this command never loads inference credentials."""
    parser = argparse.ArgumentParser(description="Validate MultiDoc2Dial and run the frozen offline BM25 pilot")
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="A new artifact directory")
    args = parser.parse_args(argv)
    print(json.dumps(prepare_and_run_bm25(args.archive, args.output), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
