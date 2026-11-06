"""Opt-in sequential navigation comparison against frozen MultiDoc2Dial artifacts."""

import argparse
import asyncio
import hashlib
import json
import math
import platform
import sys
import time
from dataclasses import asdict, replace
from pathlib import Path

import httpx

from .benchmark import _write_json, paired_dialogue_intervals, summarize_rankings
from .config import load_api_key
from .data import ConversationTurn, Query
from .dialogue import DialogueQuery, DialogueSession
from .judge import MODEL, JudgeError, OpenRouterJudge
from .retrieve import RetrievalError, SearchPolicy
from .store import open_corpus


class PilotBudgetExceeded(JudgeError):
    """Signal that a request was refused locally before any provider call."""


class _BudgetJudge:
    """Check shared reported spend before each batch, including concurrent stages."""

    def __init__(self, judge, limit: float):
        self.judge, self.limit = judge, limit
        self.known_cost, self.blocked = 0.0, False

    async def _call(self, method, state, candidates):
        """Stop new calls after a failure, unknown usage, or the spending threshold."""
        if self.blocked or self.known_cost >= self.limit:
            raise PilotBudgetExceeded("Pilot spending threshold reached or billing unavailable; no new request was sent.")
        try:
            result = await method(state, candidates)
        except JudgeError:
            self.blocked = True
            raise
        for attempt in result.attempts:
            if attempt.usage is None or attempt.usage.cost is None:
                self.blocked = True
            else:
                self.known_cost += attempt.usage.cost
        if not result.attempts:
            self.blocked = True
        return result

    async def judge_binary(self, state, questions):
        """Guard one binary batch without changing its context or score mapping."""
        return await self._call(self.judge.judge_binary, state, questions)

    async def judge_choice(self, state, options):
        """Apply the same spending threshold to the single choice request."""
        return await self._call(self.judge.judge_choice, state, options)


def _evidence_paths(corpus) -> dict[str, set[str]]:
    """Build evaluation-only ancestor paths without supplying them to retrieval."""
    paths = {}
    pending = [(node, set()) for node in corpus.children(None)]
    while pending:
        node, parents = pending.pop()
        path = parents | {node.node_id}
        if node.text is not None:
            paths[node.source_id] = path
        else:
            pending.extend((child, path) for child in corpus.children(node.node_id))
    return paths


def _pruning(stages, gold: dict, paths: dict) -> list[dict]:
    """Expose candidate/retained coverage; memory may restore a previously pruned path."""
    relevant = [paths[evidence_id] for evidence_id, grade in gold.items() if grade > 0]
    if not relevant:
        return []
    return [{"stage": index, "candidate_coverage": sum(bool(path.intersection(stage.candidate_ids)) for path in relevant) / len(relevant),
             "retained_coverage": sum(bool(path.intersection(stage.retained_ids)) for path in relevant) / len(relevant)}
            for index, stage in enumerate(stages) if stage.kind == "binary"]


def _usage(stages) -> tuple[float, bool]:
    """Retain known billing as a lower bound when a failed/cancelled call is unknown."""
    known = 0.0
    complete = True
    for stage in stages:
        for batch in stage.batches:
            attempts = batch.decision.attempts if batch.decision else batch.failed_attempts
            if not attempts and batch.error_type != "PilotBudgetExceeded":
                complete = False
            for attempt in attempts:
                if attempt.usage is None or attempt.usage.cost is None:
                    complete = False
                else:
                    known += attempt.usage.cost
    return known, complete


async def compare_navigation(corpus, examples, qrels, judge, policy: SearchPolicy,
                             max_cost_usd: float, stream) -> dict:
    """Use independent configuration/dialogue sessions and persist every attempted query."""
    if not math.isfinite(max_cost_usd) or max_cost_usd <= 0:
        raise ValueError("A positive finite pilot spending threshold is required")
    paths = _evidence_paths(corpus)
    if any(evidence_id not in paths for labels in qrels.values() for evidence_id in labels):
        raise ValueError("Pilot relevance labels do not resolve to the captured corpus")
    known_cost, cost_complete, stop_reason = 0.0, True, None
    budgeted_judge = _BudgetJudge(judge, max_cost_usd)
    reports, saved_rankings = {}, {}
    for configuration, choice_size in (("binary", 0), ("choice", 20)):
        sessions, rankings, durations = {}, {}, []
        for example in examples:
            if stop_reason is not None or known_cost >= max_cost_usd:
                stop_reason = stop_reason or "reported_budget_reached"
                break
            session = sessions.setdefault(example.dialogue_id, DialogueSession(example.dialogue_id, corpus.revision))
            start = time.perf_counter()
            error_type = None
            try:
                result = await session.retrieve(corpus, example, budgeted_judge, replace(policy, choice_size=choice_size))
                stages = result.stages
                ranking = [row.node.source_id for row in result.results]
            except RetrievalError as error:
                stages, ranking = error.stages, None
                error_type = type(error.__cause__ or error).__name__
                stop_reason = "retrieval_failed"
            duration = time.perf_counter() - start
            durations.append(duration)
            rankings[example.query.query_id] = ranking
            cost, complete = _usage(stages)
            known_cost += cost
            cost_complete = cost_complete and complete
            if not cost_complete:
                stop_reason = "billing_unknown_inspect_account"
            row = {"configuration": configuration, "query_id": example.query.query_id,
                   "dialogue_id": example.dialogue_id, "ranking": ranking, "error_type": error_type,
                   "seconds": duration, "stages": [asdict(stage) for stage in stages],
                   "pruning": _pruning(stages, qrels.get(example.query.query_id, {}), paths),
                   "known_reported_cost_usd": known_cost, "cost_complete": cost_complete}
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            stream.flush()
        report = summarize_rankings(rankings, qrels)
        report["unattempted_query_ids"] = [ex.query.query_id for ex in examples if ex.query.query_id not in rankings]
        report["complete"] = len(rankings) == len(examples)
        ordered_times = sorted(durations)
        for name, quantile in (("p50_seconds", 0.5), ("p95_seconds", 0.95)):
            report[name] = ordered_times[math.ceil(quantile * len(ordered_times)) - 1] if ordered_times else None
        reports[configuration] = report
        saved_rankings[configuration] = rankings
    complete = all(report["complete"] for report in reports.values())
    return {"configurations": reports, "known_reported_cost_usd": known_cost,
            "cost_complete": cost_complete, "stop_reason": stop_reason,
            "rankings": saved_rankings, "comparison_complete": complete,
            "paired_recall_choice_minus_binary": paired_dialogue_intervals(
                saved_rankings["choice"], saved_rankings["binary"], qrels,
                {ex.query.query_id: ex.dialogue_id for ex in examples}) if complete else None}


async def _run(args) -> dict:
    """Capture the prepared revision and a reproducible manifest before paid inference."""
    artifacts = args.artifacts
    source_manifest = json.loads((artifacts / "manifest.json").read_text(encoding="utf-8"))
    raw_examples = json.loads((artifacts / f"{args.split}-queries.json").read_text(encoding="utf-8"))
    examples = [DialogueQuery(row["dialogue_id"], row["turn_id"], Query(**row["query"]),
                             tuple(ConversationTurn(**turn) for turn in row["history"])) for row in raw_examples]
    if [example.query.query_id for example in examples] != source_manifest["selection"][args.split]["query_ids"]:
        raise ValueError("Query artifact IDs do not match the frozen selection manifest")
    if args.max_queries:
        examples = examples[:args.max_queries]
    qrels = json.loads((artifacts / f"{args.split}-qrels.json").read_text(encoding="utf-8"))
    baseline_name = f"{args.split}-bm25-rankings.json"
    baseline_rows = json.loads((artifacts / baseline_name).read_text(encoding="utf-8"))
    selected_ids = {example.query.query_id for example in examples}
    baseline = {row["query_id"]: [item["evidence_id"] for item in row["ranking"]]
                for row in baseline_rows if row["query_id"] in selected_ids}
    if baseline.keys() != selected_ids:
        raise ValueError("BM25 rankings do not cover the exact selected query IDs")
    policy = SearchPolicy((2, 10), args.max_request_bytes, 5000, 100, multidoc2dial=True,
                          max_choice_request_bytes=args.max_choice_request_bytes)
    args.output.mkdir(parents=True, mode=0o700)
    code_paths = ["retrieve.py", "judge.py", "dialogue.py", "pilot.py", "evaluate.py", "multidoc2dial.py", "benchmark.py", "data.py"]
    code_hashes = {name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest() for name in code_paths}
    with open_corpus(artifacts / "corpora", "multidoc2dial") as corpus:
        if corpus.revision != source_manifest["corpus_revision"]:
            raise ValueError("Active corpus revision differs from the frozen preparation manifest")
        manifest = {"source_manifest": source_manifest, "scope": "smoke" if args.max_queries else "pilot",
                    "split": args.split, "query_ids": [ex.query.query_id for ex in examples],
                    "policy": asdict(policy), "choice_sizes": [0, 20], "max_cost_usd": args.max_cost_usd,
                    "requested_model": MODEL, "code_hashes": code_hashes, "python": sys.version,
                    "navigation_deviations": ["Project relevance questions replace the paper's exact conversational wording.",
                                              "Packing uses serialized UTF-8 bytes; no exact token-fit guarantee is claimed."],
                    "platform": platform.platform(), "package_lock_hash": hashlib.sha256(Path("requirements.txt").read_bytes()).hexdigest(),
                    "artifact_hashes": {name: hashlib.sha256((artifacts / name).read_bytes()).hexdigest()
                                        for name in ("manifest.json", f"{args.split}-queries.json", f"{args.split}-qrels.json", baseline_name)}}
        _write_json(args.output / "manifest.json", manifest)
        async with httpx.AsyncClient() as client:
            judge = OpenRouterJudge(client, load_api_key(), max_attempts=1)
            with (args.output / "query-results.jsonl").open("x", encoding="utf-8", newline="\n") as stream:
                report = await compare_navigation(corpus, examples, qrels, judge, policy, args.max_cost_usd, stream)
    report["bm25_on_selected_queries"] = summarize_rankings(baseline, qrels)
    report["paired_recall_minus_bm25"] = {
        name: paired_dialogue_intervals(rankings, baseline, qrels,
                                        {ex.query.query_id: ex.dialogue_id for ex in examples})
        for name, rankings in report["rankings"].items()
    } if report["comparison_complete"] else None
    _write_json(args.output / "report.json", report)
    return report


def main(argv=None) -> int:
    """Keep normal invocations free of credential reads and paid calls."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--split", choices=("train", "validation"), default="train")
    parser.add_argument("--max-cost-usd", type=float)
    parser.add_argument("--max-request-bytes", type=int)
    parser.add_argument("--max-choice-request-bytes", type=int, help="Choice ceiling; defaults to the binary ceiling")
    parser.add_argument("--max-queries", type=int, default=0, help="Truncate to a cost smoke test; zero uses complete selected dialogues")
    args = parser.parse_args(argv)
    if not args.live:
        print("Live pilot disabled. Supply --live and an approved spending threshold to run inference.")
        return 0
    if (not args.artifacts or not args.output or args.max_cost_usd is None or not math.isfinite(args.max_cost_usd)
            or args.max_cost_usd <= 0 or not args.max_request_bytes or args.max_request_bytes < 1 or args.max_queries < 0
            or args.max_choice_request_bytes is not None and args.max_choice_request_bytes < 1):
        parser.error("Live runs require artifact/output paths, a positive finite spending threshold, positive request bytes, and nonnegative max queries")
    report = asyncio.run(_run(args))
    print(json.dumps(report, indent=2))
    return 0 if report["comparison_complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
