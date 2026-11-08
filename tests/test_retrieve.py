import asyncio
import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import httpx

from decisionrag.data import Node, Query
from decisionrag.ingest import import_jsonl
from decisionrag.judge import Attempt, DecisionResult, OpenRouterJudge, ProviderError, Usage
from decisionrag.retrieve import SearchPolicy, RetrievalError, search
from decisionrag.store import open_corpus, publish_corpus


class FakeJudge:
    """Return fixed scores while retaining the contexts actually judged."""

    def __init__(self, scores):
        self.scores = scores
        self.calls = []
        self.active = 0
        self.peak = 0
        self.cancelled = 0
        self.fail_id = None
        self.block_id = None
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def judge_binary(self, state, questions):
        self.calls.append((state, questions))
        request_id = f"request-{len(self.calls)}"
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            if self.block_id in questions:
                self.entered.set()
                await self.release.wait()
            await asyncio.sleep(0)
            if self.fail_id in questions:
                raise ProviderError(503, attempts=(Attempt(1, "http_error", 503),))
            values = {key: self.scores.get(key, 0.1) for key in reversed(questions)}
            return DecisionResult(values, request_id, "fixture-model", "fixture-provider",
                                  Usage(10, 2, None), (Attempt(1, "success", 200),))
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self.active -= 1


class NavigatorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.nodes = []
        for index, name in enumerate(("a", "b", "c")):
            self.nodes.append(Node(name, None, "document", f"Page {name}", index))
            self.nodes.extend(Node(f"{name}{n}", name, "passage", f"Passage {name}{n}", n,
                                   text=f"Exact text {name}{n}.\n原文", source_id=f"original-{name}{n}")
                              for n in range(2))
        publish_corpus(self.root, "demo", self.nodes)
        self.corpus = open_corpus(self.root, "demo")
        self.addCleanup(self.corpus.close)
        self.query = Query("q1", "demo", "Find replacement instructions", 10)
        self.policy = SearchPolicy(branch_budgets=(2,), max_request_bytes=10000,
                                   max_stage_candidates=100, max_calls=20, max_concurrency=2)

    async def test_global_pruning_exact_ids_and_no_ancestor_score_multiplication(self):
        judge = FakeJudge({"a": 0.99, "b": 0.4, "c": 0.1,
                           "a0": 0.2, "a1": 0.2, "b0": 0.9, "b1": 0.3})
        result = await search(self.corpus, self.query, judge, self.policy)
        self.assertEqual([r.node.source_id for r in result.results],
                         ["original-b0", "original-b1", "original-a0", "original-a1"])
        self.assertEqual([r.rank for r in result.results], [1, 2, 3, 4])
        self.assertEqual(result.results[0].binary_probability, 0.9)
        self.assertEqual(result.corpus_revision, self.corpus.revision)
        scored = [key for _, questions in judge.calls for key in questions]
        self.assertEqual(sorted(scored), ["a", "a0", "a1", "b", "b0", "b1", "c"])
        self.assertEqual(len(scored), len(set(scored)))
        self.assertEqual(result.stages[0].retained_ids, ("a", "b"))

    async def test_split_batches_apply_one_global_budget_and_preserve_source_order(self):
        baseline_judge = FakeJudge({})
        baseline = await search(self.corpus, self.query, baseline_judge, self.policy)
        leaf_bytes = baseline.stages[1].batches[0].request_bytes
        policy = replace(self.policy, max_request_bytes=leaf_bytes - 1)
        judge = FakeJudge({"a": 0.1, "b": 0.8, "c": 0.9, "b0": 0.2, "c0": 0.95})
        result = await search(self.corpus, self.query, judge, policy)
        self.assertEqual(result.stages[0].retained_ids, ("c", "b"))
        self.assertEqual(result.stages[1].candidate_ids, ("b0", "b1", "c0", "c1"))
        self.assertGreater(len(result.stages[1].batches), 1)
        self.assertEqual([b.candidate_ids for b in result.stages[1].batches], [("b0", "b1"), ("c0", "c1")])
        self.assertEqual(result.results[0].node.node_id, "c0")
        self.assertTrue(all(b.request_bytes <= policy.max_request_bytes for s in result.stages for b in s.batches))

    async def test_context_contains_exact_candidates_text_ancestors_and_query(self):
        judge = FakeJudge({})
        result = await search(self.corpus, self.query, judge, self.policy)
        for state, questions in judge.calls:
            self.assertEqual(state["query"], self.query.text)
            self.assertEqual([c["candidate_id"] for c in state["candidates"]], list(questions))
            for candidate in state["candidates"]:
                node = self.corpus.get_node(candidate["candidate_id"])
                if node.text is not None:
                    self.assertEqual(candidate["text"], node.text)
                    self.assertEqual(candidate["ancestors"][0]["node_id"], node.parent_id)
                else:
                    self.assertEqual(candidate["description"], node.description)
        for row in result.results:
            batch = next(b for s in result.stages for b in s.batches if row.node.node_id in b.candidate_ids)
            self.assertEqual(row.binary_request_id, batch.decision.request_id)
            self.assertEqual(row.context_hash, batch.context_hash)

    async def test_empty_single_leaf_ties_and_shortlist_independent_of_top_k(self):
        for count in (0, 1, 25):
            leaves = [Node(f"leaf-{n:02}", None, "passage", "Evidence", n,
                           text=f"Text {n}", source_id=f"evidence-{n}") for n in range(count)]
            publish_corpus(self.root, "flat", leaves)
            with open_corpus(self.root, "flat") as corpus:
                judge = FakeJudge({})
                result = await search(corpus, Query("q", "flat", "query", 1), judge,
                                      replace(self.policy, branch_budgets=()))
            self.assertEqual(sum(len(questions) for _, questions in judge.calls), count)
            self.assertEqual(len(result.results), int(count > 0))
            if count:
                self.assertEqual(result.results[0].node.node_id, "leaf-00")
                self.assertEqual(len(result.stages[-1].retained_ids), min(20, count))

    async def test_oversized_candidate_and_stage_or_call_limits_fail_before_stage_inference(self):
        for changes in ({"max_request_bytes": 1}, {"max_stage_candidates": 2}, {"max_calls": 1, "max_request_bytes": 1000}):
            judge = FakeJudge({})
            with self.subTest(changes=changes), self.assertRaises(RetrievalError):
                await search(self.corpus, self.query, judge, replace(self.policy, **changes))
            self.assertEqual(judge.active, 0)
            if changes.get("max_calls") != 1:
                self.assertEqual(judge.calls, [])

    async def test_invalid_query_or_policy_fails_before_inference(self):
        for query in [replace(self.query, corpus_id="other"), replace(self.query, text=" "),
                      replace(self.query, top_k=0), replace(self.query, top_k=21)]:
            judge = FakeJudge({})
            with self.assertRaises(ValueError):
                await search(self.corpus, query, judge, self.policy)
            self.assertEqual(judge.calls, [])
        for changes in ({"branch_budgets": (0,)}, {"max_calls": 0}, {"max_concurrency": True}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.policy, **changes)

    async def test_later_stage_call_budget_preserves_prior_diagnostics(self):
        judge = FakeJudge({})
        with self.assertRaisesRegex(RetrievalError, "max_calls") as caught:
            await search(self.corpus, self.query, judge, replace(self.policy, max_calls=1))
        self.assertEqual(len(judge.calls), 1)
        self.assertEqual(len(caught.exception.stages), 2)
        self.assertIsNotNone(caught.exception.stages[0].batches[0].decision)
        self.assertEqual(caught.exception.stages[1].batches, ())

    async def test_failed_batch_cancels_siblings_and_returns_no_partial_ranking(self):
        baseline = await search(self.corpus, self.query, FakeJudge({}), self.policy)
        limit = baseline.stages[1].batches[0].request_bytes - 1
        judge = FakeJudge({})
        judge.fail_id = "a0"
        judge.block_id = "b0"
        with self.assertRaises(RetrievalError) as caught:
            await search(self.corpus, self.query, judge, replace(self.policy, max_request_bytes=limit))
        self.assertIsInstance(caught.exception.__cause__, ProviderError)
        self.assertEqual(judge.active, 0)
        self.assertEqual(judge.cancelled, 1)
        self.assertTrue(any(b.error_type == "ProviderError" for b in caught.exception.stages[-1].batches))

    async def test_real_adapter_retains_cancelled_sibling_attempt_separately_from_network_failure(self):
        nodes = [Node(name, None, "passage", "Evidence", index, text="x" * 1500, source_id=name)
                 for index, name in enumerate(("first", "second"))]
        publish_corpus(self.root, "cancel", nodes)
        entered = asyncio.Event()

        async def handle(request):
            await request.extensions["trace"]("http11.receive_response_headers.started", {})
            if "first" in json.loads(request.content)["questions"]:
                await entered.wait()
                raise httpx.ReadError("secret")
            entered.set()
            await asyncio.Event().wait()

        with open_corpus(self.root, "cancel") as corpus:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
                with self.assertRaises(RetrievalError) as caught:
                    await search(corpus, Query("q", "cancel", "query", 2),
                                 OpenRouterJudge(client, "fake-key", max_attempts=1),
                                 SearchPolicy((), 3000, 100, 10, max_concurrency=2))
        failed, cancelled = caught.exception.stages[0].batches
        self.assertEqual(failed.failed_attempts[0].outcome, "transport_error")
        self.assertEqual(cancelled.error_type, "CancelledError")
        self.assertEqual(cancelled.failed_attempts[0].outcome, "cancelled")
        self.assertEqual(cancelled.failed_attempts[0].transport_errors, ())
        self.assertEqual(cancelled.failed_attempts[0].transport_events, ("http11.receive_response_headers.started",))

    async def test_caller_cancellation_drains_workers(self):
        judge = FakeJudge({})
        judge.block_id = "a"
        task = asyncio.create_task(search(self.corpus, self.query, judge, self.policy))
        await judge.entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(judge.active, 0)

    async def test_split_branch_selection_waits_for_the_whole_stage(self):
        baseline = await search(self.corpus, self.query, FakeJudge({}), self.policy)
        limit = baseline.stages[0].batches[0].request_bytes - 1
        judge = FakeJudge({"a": 0.1, "b": 0.8, "c": 0.9})
        judge.block_id = "b"
        task = asyncio.create_task(search(self.corpus, self.query, judge,
                                          replace(self.policy, max_request_bytes=limit)))
        try:
            await judge.entered.wait()
            for _ in range(3):
                await asyncio.sleep(0)
            self.assertFalse(task.done())
            self.assertEqual({key for _, questions in judge.calls for key in questions}, {"a", "b", "c"})
            judge.release.set()
            result = await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(result.stages[0].retained_ids, ("c", "b"))
        self.assertEqual(result.stages[1].candidate_ids, ("b0", "b1", "c0", "c1"))
        self.assertEqual(judge.peak, 2)
        self.assertEqual([b.candidate_ids for b in result.stages[0].batches], [("a", "b"), ("c",)])

    async def test_concurrency_limit_one_is_respected_for_split_requests(self):
        baseline = await search(self.corpus, self.query, FakeJudge({}), self.policy)
        judge = FakeJudge({})
        await search(self.corpus, self.query, judge, replace(
            self.policy, max_concurrency=1, max_request_bytes=baseline.stages[0].batches[0].request_bytes - 1))
        self.assertEqual(judge.peak, 1)

    async def test_byte_boundary_is_inclusive_and_overflow_is_preflighted(self):
        node = Node("leaf", None, "passage", "Evidence", 0, text=" 原文\n", source_id="original")
        publish_corpus(self.root, "flat", [node])
        with open_corpus(self.root, "flat") as corpus:
            query = Query("q", "flat", "query", 10)
            policy = replace(self.policy, branch_budgets=())
            baseline = await search(corpus, query, FakeJudge({}), policy)
            size = baseline.stages[0].batches[0].request_bytes
            result = await search(corpus, query, FakeJudge({}), replace(policy, max_request_bytes=size))
            self.assertEqual(result.results[0].node.text, node.text)
            judge = FakeJudge({})
            with self.assertRaises(RetrievalError):
                await search(corpus, query, judge, replace(policy, max_request_bytes=size - 1))
            self.assertEqual(judge.calls, [])

    async def test_late_oversized_leaf_aborts_before_any_leaf_scoring(self):
        nodes = [self.nodes[0], self.nodes[1], replace(self.nodes[2], text="X" * 10000)]
        publish_corpus(self.root, "large", nodes)
        with open_corpus(self.root, "large") as corpus:
            judge = FakeJudge({})
            with self.assertRaisesRegex(RetrievalError, "a1") as caught:
                await search(corpus, Query("q", "large", "query", 10), judge,
                             replace(self.policy, max_request_bytes=4096))
            self.assertEqual(len(judge.calls), 1)
            self.assertEqual(len(caught.exception.stages), 2)
            self.assertEqual(caught.exception.stages[1].batches, ())
            self.assertEqual(corpus.get_node("a1").text, "X" * 10000)

    async def test_real_adapter_wire_bytes_and_trace_hash_match_packing(self):
        wire = []

        def handle(request):
            wire.append(request.content)
            keys = json.loads(request.content)["questions"]
            return httpx.Response(200, json={"id": f"req-{len(wire)}", "model": "typesafe/jev-1.13",
                "provider": "fixture", "usage": {"input_tokens": 5, "output_tokens": 1},
                "answers": {key: {"type": "noul", "noul": 0.5} for key in keys}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            result = await search(self.corpus, self.query, OpenRouterJudge(client, "fake-key"), self.policy)
        traces = [b for stage in result.stages for b in stage.batches]
        self.assertEqual([b.request_bytes for b in traces], [len(payload) for payload in wire])
        self.assertEqual([b.context_hash for b in traces], [hashlib.sha256(payload).hexdigest() for payload in wire])

    async def test_imported_provenance_and_captured_revision_survive_publication(self):
        import io
        record = {"source_id": "doc", "title": "Source title", "source_locator": "fixture://doc",
                  "passages": [{"source_id": "evidence", "text": " Original text.\n", "section_path": ["Section"],
                                "source_locator": "fixture://doc#1"}]}
        prepared = import_jsonl(io.StringIO(json.dumps(record)))
        publish_corpus(self.root, "source", prepared.nodes, documents=prepared.documents)
        with open_corpus(self.root, "source") as corpus:
            revision = corpus.revision
            publish_corpus(self.root, "source", [])
            result = await search(corpus, Query("q", "source", "query", 10), FakeJudge({}), self.policy)
        self.assertEqual(result.corpus_revision, revision)
        self.assertEqual(result.results[0].node.text, " Original text.\n")
        self.assertEqual(result.results[0].document.title, "Source title")
        self.assertEqual(result.results[0].node.section_path, ("Section",))


if __name__ == "__main__":
    unittest.main()
