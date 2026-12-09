"""M7 evaluation keeps labels private and paid work inside a shared reconciled budget."""
import asyncio
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from decisionrag.data import Node
from decisionrag.judge import Attempt, DecisionResult, Usage
from decisionrag.retrieve import SearchPolicy
from decisionrag.store import publish_corpus, open_corpus
from decisionrag.scifact_eval import M7BudgetJudge, evaluate_queries, read_account, main


class FixedJudge:
    """Return deterministic synthetic judgments and typed usage without networking."""

    def __init__(self):
        self.states = []

    async def judge_binary(self, state, questions):
        self.states.append(state)
        usage = Usage(10, 1, 0.001)
        scores = {key: 0.9 if key in ('cluster:000', 'abstract:a') else 0.1 for key in questions}
        return DecisionResult(scores, 'request', 'fixture-model', 'fixture', usage,
                              (Attempt(1, 'success', 200, usage=usage),))


class M7BudgetTests(unittest.IsolatedAsyncioTestCase):
    """Stop before new calls after a budget limit or unaccounted attempt."""

    async def test_shared_ledger_counts_prior_runs_and_retries_before_admitting_calls(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / 'calls.jsonl'
            ledger.write_text(json.dumps({'known_cost_usd': 0.003}) + '\n')
            judge = FixedJudge()
            guarded = M7BudgetJudge(judge, ledger, max_cost_usd=0.004, account_spend=0, reserve_usd=0)
            await guarded.judge_binary({'query': 'x'}, {'abstract:a': 'relevant?'})
            with self.assertRaisesRegex(Exception, 'budget'):
                await guarded.judge_binary({'query': 'x'}, {'abstract:a': 'relevant?'})
            self.assertEqual(len(judge.states), 1)
            self.assertAlmostEqual(sum(json.loads(row)['known_cost_usd'] for row in ledger.read_text().splitlines()), 0.004)

    async def test_missing_retry_billing_blocks_following_requests_and_is_not_zero(self):
        class MissingBilling(FixedJudge):
            async def judge_binary(self, state, questions):
                result = await super().judge_binary(state, questions)
                return __import__('dataclasses').replace(result, attempts=(Attempt(1, 'transport_error'), *result.attempts))
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / 'calls.jsonl'
            guarded = M7BudgetJudge(MissingBilling(), ledger, max_cost_usd=1, account_spend=0)
            await guarded.judge_binary({'query': 'x'}, {'abstract:a': 'relevant?'})
            self.assertTrue(guarded.billing_unknown)
            with self.assertRaisesRegex(Exception, 'billing'):
                await guarded.judge_binary({'query': 'x'}, {'abstract:a': 'relevant?'})
            record = json.loads(ledger.read_text())
            self.assertFalse(record['cost_complete'])
            self.assertEqual(record['known_cost_usd'], 0.001)

    async def test_account_response_excludes_key_labels_and_requires_lifetime_usage(self):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={
            'data': {'usage': 4.25, 'limit_remaining': 12, 'label': 'private-key-label', 'is_free_tier': False}}))) as client:
            result = await read_account(client, 'fixture-secret')
        self.assertEqual(result['usage'], 4.25)
        self.assertNotIn('private-key-label', json.dumps(result))
        self.assertNotIn('fixture-secret', json.dumps(result))


class M7EvaluationTests(unittest.IsolatedAsyncioTestCase):
    """Use the production search core, with qrels only in post-search diagnostics."""

    async def test_pruning_loss_and_baseline_comparison_use_identical_queries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            nodes = [Node('cluster:000', None, 'topic', 'Cells', 0),
                     Node('cluster:001', None, 'topic', 'Space', 1),
                     Node('abstract:a', 'cluster:000', 'abstract', 'A', 0, text='Cell evidence', source_id='a'),
                     Node('abstract:b', 'cluster:001', 'abstract', 'B', 1, text='Space evidence', source_id='b')]
            publish_corpus(root, 'scifact', nodes)
            judge = FixedJudge()
            with open_corpus(root, 'scifact') as corpus:
                report = await evaluate_queries(corpus, [{'query_id': 'q', 'text': 'A scientific claim.'}],
                    {'q': {'b': 1}}, judge, SearchPolicy((1,), 10000, 6000, 100), io.StringIO())
            self.assertEqual(report['summary']['metrics']['10']['recall'], 0)
            self.assertEqual(report['mean_cluster_gold_survival'], 0)
            self.assertEqual(report['rankings'], {'q': ['a']})
            self.assertTrue(report['complete'])
            self.assertNotIn('"b": 1', json.dumps(judge.states))
            self.assertIn('supports or contradicts', judge.states[0]['query'])

    def test_live_evaluation_is_disabled_without_explicit_flag(self):
        with patch('decisionrag.scifact_eval.load_api_key', side_effect=AssertionError('No key reads')):
            self.assertEqual(main([]), 0)


class M7PricingAndAccountingTests(unittest.IsolatedAsyncioTestCase):
    """Pricing comes from the Decisions model endpoint and reserves cover concurrent retries."""

    async def test_decisions_model_pricing_does_not_depend_on_the_chat_model_listing(self):
        from decisionrag.scifact_eval import read_pricing
        def handle(request):
            self.assertEqual(str(request.url), 'https://openrouter.ai/api/v1/models/typesafe/jev-1.13/endpoints')
            return httpx.Response(200, json={'data': {'id': 'typesafe/jev-1.13', 'endpoints': [
                {'pricing': {'prompt': '0.000000042', 'completion': '0'}}]}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            self.assertEqual((await read_pricing(client))['prompt'], 0.000000042)

    async def test_inflight_estimates_prevent_concurrent_requests_from_spending_the_same_budget(self):
        entered, release = asyncio.Event(), asyncio.Event()
        class WaitingJudge(FixedJudge):
            async def judge_binary(self, state, questions):
                entered.set()
                await release.wait()
                return await super().judge_binary(state, questions)
        with tempfile.TemporaryDirectory() as directory:
            guarded = M7BudgetJudge(WaitingJudge(), Path(directory) / 'calls.jsonl', max_cost_usd=1,
                                    account_spend=0, reserve_usd=0, prices={'prompt': 0, 'completion': 0.0002})
            task = asyncio.create_task(guarded.judge_binary({'query': 'x'}, {'a': 'x'}))
            await entered.wait()
            try:
                with self.assertRaisesRegex(Exception, 'budget'):
                    await asyncio.wait_for(guarded.judge_binary({'query': 'x'}, {'b': 'x'}), 0.1)
            finally:
                release.set()
                await task

    async def test_prior_unknown_charges_stay_reserved_after_explicit_account_reconciliation(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / 'calls.jsonl'
            ledger.write_text(json.dumps({'known_cost_usd': 0.001, 'cost_complete': False,
                                          'reserved_unknown_cost_usd': 0.5}) + '\n')
            guarded = M7BudgetJudge(FixedJudge(), ledger, max_cost_usd=0.6, account_spend=0.001,
                                    reconciled=True)
            with self.assertRaisesRegex(Exception, 'budget'):
                await guarded.judge_binary({'query': 'x'}, {'a': 'x'})
            self.assertEqual(guarded.unknown_reserve, 0.5)


class M7PairedMetricTests(unittest.TestCase):
    """Compute paired query intervals without mixing benchmark populations."""

    def test_query_bootstrap_known_difference_and_population_mismatch(self):
        from decisionrag.scifact_eval import paired_query_intervals
        result = paired_query_intervals({'q': ['a']}, {'q': []}, {'q': {'a': 1}})
        self.assertEqual(result['ndcg_10'], {'difference': 1, 'low': 1, 'high': 1, 'queries': 1})
        with self.assertRaises(ValueError):
            paired_query_intervals({'q': ['a']}, {}, {'q': {'a': 1}})


class M7ReservedRetryTests(unittest.IsolatedAsyncioTestCase):
    """A conservatively reserved retry may finish its current query before reconciliation."""

    async def test_priced_unknown_retry_reserves_charge_and_allows_remaining_query_batches(self):
        from dataclasses import replace
        class RetriedJudge(FixedJudge):
            async def judge_binary(self, state, questions):
                result = await super().judge_binary(state, questions)
                return replace(result, attempts=(Attempt(1, 'transport_error'), *result.attempts))
        with tempfile.TemporaryDirectory() as directory:
            guarded = M7BudgetJudge(RetriedJudge(), Path(directory) / 'calls.jsonl', max_cost_usd=1,
                                    account_spend=0, prices={'prompt': 0.000000042, 'completion': 0})
            await guarded.judge_binary({'query': 'x'}, {'a': 'relevant?'})
            await guarded.judge_binary({'query': 'x'}, {'b': 'relevant?'})
            self.assertTrue(guarded.billing_unknown)
            self.assertGreater(guarded.unknown_reserve, 0)


class M7ConservativeRunTests(unittest.IsolatedAsyncioTestCase):
    """Priced retry uncertainty remains visible without discarding successful claims."""

    async def test_completed_queries_continue_when_unknown_retry_charges_are_reserved(self):
        from dataclasses import replace
        class RetriedJudge(FixedJudge):
            async def judge_binary(self, state, questions):
                result = await super().judge_binary(state, questions)
                return replace(result, attempts=(Attempt(1, 'transport_error'), *result.attempts))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            publish_corpus(root, 'scifact', [Node('abstract:a', None, 'abstract', 'A', 0,
                                                 text='Exact evidence.', source_id='a')])
            guarded = M7BudgetJudge(RetriedJudge(), root / 'ledger.jsonl', max_cost_usd=1,
                                    account_spend=0, prices={'prompt': 0.000000042, 'completion': 0})
            with open_corpus(root, 'scifact') as corpus:
                result = await evaluate_queries(corpus, [{'query_id': '1', 'text': 'x'}, {'query_id': '2', 'text': 'x'}],
                    {'1': {'a': 1}, '2': {'a': 1}}, guarded, SearchPolicy((), 10000, 100, 100), io.StringIO())
            self.assertTrue(result['complete'])
            self.assertEqual(result['summary']['attempted_queries'], 2)
            self.assertFalse(result['cost_complete'])
            self.assertGreater(guarded.unknown_reserve, 0)


class M7FrozenSelectionTests(unittest.TestCase):
    """A small test prefix is an untuned seeded sample that can extend to all 300 claims."""

    def test_test_order_is_seeded_complete_and_continuations_do_not_repeat_claims(self):
        from decisionrag.scifact_eval import select_examples
        examples = [{'query_id': str(index), 'text': 'claim'} for index in range(300)]
        first = select_examples(examples, 'test', 0, 30)
        remainder = select_examples(examples, 'test', 30, 0)
        self.assertEqual(first, select_examples(examples, 'test', 0, 30))
        self.assertEqual(len(first), 30)
        self.assertFalse({row['query_id'] for row in first} & {row['query_id'] for row in remainder})
        self.assertEqual({row['query_id'] for row in first + remainder}, {row['query_id'] for row in examples})
        self.assertNotEqual(first, examples[:30])
        self.assertEqual(select_examples(examples, 'train', 7, 3), examples[7:10])


class M7TimingTests(unittest.IsolatedAsyncioTestCase):
    """Even-sized latency samples use the mathematical median."""

    async def test_even_sample_median_averages_the_two_middle_durations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            publish_corpus(root, 'scifact', [Node('abstract:a', None, 'abstract', 'A', 0,
                                                 text='Exact evidence.', source_id='a')])
            with open_corpus(root, 'scifact') as corpus, \
                 patch('decisionrag.scifact_eval.time.perf_counter', side_effect=[0, 2, 2, 6]):
                report = await evaluate_queries(corpus, [{'query_id': '1', 'text': 'x'}, {'query_id': '2', 'text': 'x'}],
                    {'1': {'a': 1}, '2': {'a': 1}}, FixedJudge(), SearchPolicy((), 10000, 100, 100), io.StringIO())
            self.assertEqual(report['timing']['median_seconds'], 3)


class M7LocalBudgetTests(unittest.IsolatedAsyncioTestCase):
    """A local refusal has no unknown provider charge."""

    async def test_pre_request_budget_refusal_is_billing_complete_and_makes_no_call(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            publish_corpus(root, 'scifact', [Node('abstract:a', None, 'abstract', 'A', 0,
                                                 text='Exact evidence.', source_id='a')])
            judge = FixedJudge()
            guarded = M7BudgetJudge(judge, root / 'ledger.jsonl', max_cost_usd=.3, account_spend=.1)
            with open_corpus(root, 'scifact') as corpus:
                result = await evaluate_queries(corpus, [{'query_id': 'q', 'text': 'x'}], {'q': {'a': 1}},
                                                 guarded, SearchPolicy((), 10000, 100, 100), io.StringIO())
            self.assertEqual(judge.states, [])
            self.assertTrue(result['cost_complete'])
            self.assertEqual(result['known_cost_usd'], 0)
            self.assertEqual(result['summary']['failed_queries'], 1)
