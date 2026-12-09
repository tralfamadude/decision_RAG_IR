"""Opt-in SciFact evaluation with persistent billing, immutable traces, and shared search code."""
import argparse
import asyncio
import hashlib
import json
import math
import random
import statistics
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .benchmark import _write_json, summarize_rankings
from .config import load_api_key
from .data import Query
from .evaluate import retrieval_metrics
from .judge import MODEL, JudgeError, OpenRouterJudge, binary_questions, request_bytes
from .pilot import _evidence_paths, _pruning
from .retrieve import RetrievalError, SearchPolicy, search
from .scifact import SEED
from .store import open_corpus


CLAIM_PREFIX = ('Find abstracts containing evidence to assess this scientific claim, including evidence '
                'that supports or contradicts it. Claim: ')


class M7BudgetExceeded(JudgeError):
    """Refuse new paid work after reaching the local budget or losing billing visibility."""


def _usage(stages):
    """Separate local refusals from failed/cancelled attempts with unknown provider billing."""
    known, complete = 0.0, True
    for stage in stages:
        for batch in stage.batches:
            attempts = batch.decision.attempts if batch.decision else batch.failed_attempts
            if not attempts and batch.error_type != 'M7BudgetExceeded':
                complete = False
            for attempt in attempts:
                if attempt.usage is None or attempt.usage.cost is None:
                    complete = False
                else:
                    known += attempt.usage.cost
    return known, complete


async def read_account(client, api_key):
    """Return only numeric billing/quota fields, never the key or account label."""
    response = await client.get('https://openrouter.ai/api/v1/key',
                                headers={'Authorization': 'Bearer ' + api_key}, follow_redirects=False)
    response.raise_for_status()
    data = response.json()['data']
    if type(data.get('usage')) not in (int, float) or not math.isfinite(data['usage']) or data['usage'] < 0:
        raise ValueError('OpenRouter key response lacks valid lifetime usage; cannot reconcile M7 spending')
    return {'checked_at_utc': datetime.now(timezone.utc).isoformat(),
            **{key: data.get(key) for key in ('usage', 'usage_daily', 'usage_weekly', 'usage_monthly', 'limit', 'limit_remaining')}}


async def read_pricing(client):
    """Read the Decisions model's endpoint prices, which are absent from the chat listing."""
    response = await client.get(f'https://openrouter.ai/api/v1/models/{MODEL}/endpoints', follow_redirects=False)
    response.raise_for_status()
    data = response.json()['data']
    if data['id'] != MODEL or not data['endpoints']:
        raise ValueError('No pricing endpoints for the pinned Jev model')
    prices = {key: max(float(row['pricing'].get(key, 0)) for row in data['endpoints'])
              for key in ('prompt', 'completion', 'request')}
    if any(not math.isfinite(value) or value < 0 for value in prices.values()):
        raise ValueError('Invalid Jev endpoint pricing; cannot reserve request costs')
    return prices


class M7BudgetJudge:
    """Persist every attempt and reserve in-flight estimates against one M7 allowance."""

    def __init__(self, judge, ledger, *, max_cost_usd, account_spend, reserve_usd=0.25, prices=None, reconciled=False):
        self.judge, self.ledger = judge, Path(ledger)
        self.limit, self.reserve, self.prices = max_cost_usd, reserve_usd, prices
        rows = [json.loads(line) for line in self.ledger.read_text().splitlines()] if self.ledger.exists() else []
        self.known_cost = sum(row['known_cost_usd'] for row in rows)
        self.unknown_reserve = sum(row.get('reserved_unknown_cost_usd', 0) for row in rows)
        self.account_spend = account_spend
        self.pending = 0.0
        self.billing_unknown = not reconciled and any(not row['cost_complete'] for row in rows if 'cost_complete' in row)
        self.ledger.parent.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _estimate(self, state, questions):
        """Use UTF-8 bytes as a conservative input-token bound plus an output allowance."""
        if self.prices is None:
            return 0.0
        return 3 * (len(request_bytes(state, binary_questions(questions))) * float(self.prices['prompt'])
                + (len(questions) * 128 + 1024) * float(self.prices['completion'])
                + float(self.prices.get('request', 0)))

    async def _call(self, method, state, questions):
        """Admit requests synchronously before awaiting, then preserve all known/unknown usage."""
        if self.billing_unknown and self.prices is None:
            raise M7BudgetExceeded('M7 billing is unknown; reconcile provider usage before more requests')
        estimate = self._estimate(state, questions)
        if max(self.account_spend, self.known_cost + self.unknown_reserve) + self.pending + estimate >= self.limit - self.reserve:
            raise M7BudgetExceeded('M7 budget threshold reached; no new request was sent')
        self.pending += estimate
        attempts = ()
        try:
            result = await method(state, questions)
            attempts = result.attempts
            return result
        except (JudgeError, asyncio.CancelledError) as error:
            attempts = getattr(error, 'attempts', ())
            raise
        finally:
            self.pending -= estimate
            cost = sum(attempt.usage.cost for attempt in attempts if attempt.usage and attempt.usage.cost is not None)
            complete = bool(attempts) and all(attempt.usage and attempt.usage.cost is not None for attempt in attempts)
            self.known_cost += cost
            if not complete:
                self.unknown_reserve += estimate
            self.billing_unknown |= not complete
            record = {'at_utc': datetime.now(timezone.utc).isoformat(), 'known_cost_usd': cost,
                      'cost_complete': complete, 'reserved_unknown_cost_usd': 0 if complete else estimate,
                      'attempts': [asdict(attempt) for attempt in attempts]}
            with self.ledger.open('a', encoding='utf-8', newline='\n') as stream:
                stream.write(json.dumps(record, allow_nan=False) + '\n')
                stream.flush()

    async def judge_binary(self, state, questions):
        """Guard the same binary batch the search core submits in production."""
        return await self._call(self.judge.judge_binary, state, questions)

    async def judge_choice(self, state, options):
        """Apply shared spending and billing checks to the choice shortlist too."""
        return await self._call(self.judge.judge_choice, state, options)


async def evaluate_queries(corpus, examples, qrels, judge, policy, stream):
    """Evaluate sequential independent claims; labels enter only after retrieval."""
    ids = [row['query_id'] for row in examples]
    paths = _evidence_paths(corpus)
    if len(set(ids)) != len(ids) or set(ids) != qrels.keys():
        raise ValueError('M7 query IDs and qrels must match exactly')
    if any(key not in paths for labels in qrels.values() for key in labels):
        raise ValueError('M7 relevance labels do not resolve to the captured corpus')
    rankings, timings, survivals = {}, [], []
    known_cost, cost_complete, stop_reason = 0.0, True, None
    for row in examples:
        if stop_reason:
            break
        started = time.perf_counter()
        error_type = None
        try:
            result = await search(corpus, Query(row['query_id'], 'scifact', CLAIM_PREFIX + row['text'], 20), judge, policy)
            ranking, stages = [item.node.source_id for item in result.results], result.stages
        except RetrievalError as error:
            ranking, stages = None, error.stages
            error_type = type(error.__cause__ or error).__name__
            stop_reason = 'retrieval_failed'
        duration = time.perf_counter() - started
        rankings[row['query_id']] = ranking
        timings.append(duration)
        pruning = _pruning(stages, qrels[row['query_id']], paths)
        if pruning:
            survivals.append(pruning[0]['retained_coverage'])
        cost, complete = _usage(stages)
        known_cost += cost
        cost_complete &= complete
        if (getattr(judge, 'billing_unknown', False) or not complete) and getattr(judge, 'prices', None) is None:
            stop_reason = 'billing_unknown_reconcile_account'
        record = {'query_id': row['query_id'], 'ranking': ranking, 'seconds': duration,
                  'error_type': error_type, 'pruning': pruning, 'stages': [asdict(stage) for stage in stages],
                  'known_cost_usd': cost, 'cost_complete': complete}
        stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')
        stream.flush()
    return {'summary': summarize_rankings(rankings, qrels), 'rankings': rankings,
            'complete': len(rankings) == len(examples) and all(value is not None for value in rankings.values()),
            'unattempted_query_ids': [key for key in ids if key not in rankings], 'stop_reason': stop_reason,
            'mean_cluster_gold_survival': sum(survivals) / len(survivals) if survivals else None,
            'known_cost_usd': known_cost, 'cost_complete': cost_complete,
            'timing': {'total_seconds': sum(timings), 'mean_seconds': sum(timings) / len(timings) if timings else None,
                       'median_seconds': statistics.median(timings) if timings else None}}


def paired_query_intervals(left, right, qrels):
    """Bootstrap paired claim-level nDCG@10/Recall@10 differences with a fixed seed."""
    if left.keys() != right.keys():
        raise ValueError('Paired M7 comparisons require identical query IDs')
    result = {}
    for metric in ('ndcg', 'recall'):
        differences = [retrieval_metrics(left[key] or [], qrels[key], k=10)[metric]
                       - retrieval_metrics(right[key] or [], qrels[key], k=10)[metric] for key in sorted(left)]
        if not differences:
            return None
        rng = random.Random(SEED)
        draws = sorted(sum(rng.choices(differences, k=len(differences))) / len(differences) for _ in range(2000))
        result[metric + '_10'] = {'difference': sum(differences) / len(differences),
                                  'low': draws[int(0.025 * (len(draws) - 1))],
                                  'high': draws[int(0.975 * (len(draws) - 1))], 'queries': len(differences)}
    return result


def select_examples(examples, split, offset, count):
    """Freeze an unbiased test order so a budget-limited prefix can later be extended."""
    selected = list(examples)
    if split == 'test':
        random.Random(SEED).shuffle(selected)
    selected = selected[offset:]
    return selected[:count] if count else selected


async def _run(args):
    """Freeze artifacts and reconcile lifetime key usage before and after paid evaluation."""
    args.budget_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    api_key = load_api_key()
    async with httpx.AsyncClient(timeout=30, limits=httpx.Limits(max_connections=4, max_keepalive_connections=4)) as client:
        before = await read_account(client, api_key)
        baseline_path = args.budget_root / 'baseline.json'
        if baseline_path.exists():
            baseline = json.loads(baseline_path.read_text())
            if args.max_cost_usd != baseline['max_cost_usd']:
                raise ValueError('M7 spending cap differs from the frozen budget baseline')
        else:
            baseline = {'account': before, 'max_cost_usd': args.max_cost_usd}
            _write_json(baseline_path, baseline)
        spend = before['usage'] - baseline['account']['usage']
        if spend < 0:
            raise ValueError('Lifetime key usage decreased; cannot reconcile M7 budget')
        if args.account_only:
            print(json.dumps({'baseline': baseline, 'current': before, 'm7_account_delta_usd': spend}, indent=2))
            return {'complete': True}
        prepared = json.loads((args.artifacts / 'manifest.json').read_text())
        for name, digest in prepared['artifact_hashes'].items():
            if hashlib.sha256((args.artifacts / name).read_bytes()).hexdigest() != digest:
                raise ValueError(f'M7 prepared artifact changed: {name}')
        examples = json.loads((args.artifacts / f'{args.split}-queries.json').read_text())
        if [row['query_id'] for row in examples] != prepared['selection'][args.split]:
            raise ValueError('M7 selected query IDs differ from the preparation manifest')
        examples = select_examples(examples, args.split, args.query_offset, args.max_queries)
        if not examples:
            raise ValueError('M7 query selection is empty')
        labels = json.loads((args.artifacts / f'{args.split}-qrels.json').read_text())
        labels = {row['query_id']: labels[row['query_id']] for row in examples}
        prices = await read_pricing(client)
        args.output.mkdir(parents=True, mode=0o700)
        _write_json(args.output / 'account-before.json', before)
        with open_corpus(Path(prepared['corpus_root']), 'scifact') as corpus:
            if corpus.revision != prepared['revisions']['scifact']:
                raise ValueError('M7 active corpus revision differs from frozen preparation')
            clusters = len(corpus.children(None))
            budget = clusters if args.variant == 'flat' else args.cluster_budget
            policy = SearchPolicy((budget,), args.max_request_bytes, 6000, 1000,
                                  choice_size=20, max_choice_request_bytes=128000)
            manifest = {'preparation_sha256': hashlib.sha256((args.artifacts / 'manifest.json').read_bytes()).hexdigest(),
                        'query_ids': [row['query_id'] for row in examples], 'split': args.split, 'variant': args.variant,
                        'query_order': 'Prepared training order; test IDs shuffled with fixed seed', 'seed': SEED,
                        'policy': asdict(policy), 'corpus_revision': corpus.revision, 'model': MODEL,
                        'max_cost_usd': args.max_cost_usd, 'reserve_usd': 0.25, 'pricing': prices,
                        'flat_control': 'Retain every cluster and score all abstracts with identical ancestry/context conventions.',
                        'code_hashes': {name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest()
                                        for name in ('scifact_eval.py', 'retrieve.py', 'judge.py', 'pilot.py')}}
            _write_json(args.output / 'manifest.json', manifest)
            guarded = M7BudgetJudge(OpenRouterJudge(client, api_key), args.budget_root / 'calls.jsonl',
                                    max_cost_usd=args.max_cost_usd, account_spend=spend, prices=prices, reconciled=True)
            with (args.output / 'query-results.jsonl').open('x', encoding='utf-8', newline='\n') as stream:
                report = await evaluate_queries(corpus, examples, labels, guarded, policy, stream)
        for name in ('bm25', 'e5'):
            saved = json.loads((args.artifacts / f'{args.split}-{name}-rankings.json').read_text())
            matched = {key: saved[key] for key in report['rankings']}
            report[name + '_on_attempted_queries'] = summarize_rankings(matched, labels)
            report['paired_minus_' + name] = paired_query_intervals(report['rankings'], matched, labels)
        after = await read_account(client, api_key)
        _write_json(args.output / 'account-after.json', after)
        report['m7_account_delta_usd'] = after['usage'] - baseline['account']['usage']
        report['m7_known_ledger_cost_usd'] = guarded.known_cost
        report['m7_reserved_unknown_cost_usd'] = guarded.unknown_reserve
        report['m7_conservative_spend_usd'] = max(report['m7_account_delta_usd'], guarded.known_cost + guarded.unknown_reserve)
        _write_json(args.output / 'report.json', report)
        return report


def main(argv=None):
    """Keep inference disabled unless explicitly requested with a shared spending cap."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--account-only', action='store_true')
    parser.add_argument('--budget-root', type=Path)
    parser.add_argument('--max-cost-usd', type=float)
    parser.add_argument('--artifacts', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--split', choices=('train', 'test'), default='train')
    parser.add_argument('--variant', choices=('tree', 'flat'), default='tree')
    parser.add_argument('--cluster-budget', type=int, choices=(5, 10, 20), default=10)
    parser.add_argument('--max-queries', type=int, default=0)
    parser.add_argument('--query-offset', type=int, default=0, help='Continue at a frozen independent claim offset')
    parser.add_argument('--max-request-bytes', type=int, default=64000)
    args = parser.parse_args(argv)
    if not args.live and not args.account_only:
        print('M7 inference disabled. Use --live with an approved shared spending cap.')
        return 0
    if (not args.budget_root or args.max_cost_usd is None or not math.isfinite(args.max_cost_usd)
            or args.max_cost_usd <= 0.25 or args.max_queries < 0 or args.query_offset < 0 or args.max_request_bytes < 1
            or args.live and (not args.artifacts or not args.output)):
        parser.error('Provide a budget root, finite cap above the reserve, and live artifact/output paths')
    report = asyncio.run(_run(args))
    if args.live:
        print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report['complete'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
