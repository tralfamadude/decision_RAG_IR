import asyncio
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from decisionrag.data import Node, Query, ConversationTurn, RetrievalContext
from decisionrag.dialogue import DialogueSession, DialogueQuery
from decisionrag.judge import DecisionResult, Usage, ProviderError
from decisionrag.retrieve import SearchPolicy, RetrievalError, search
from decisionrag.store import publish_corpus, open_corpus


class ConversationJudge:
    """Expose context and keep binary and choice scores deliberately different."""

    def __init__(self):
        self.calls = []
        self.scores = {}
        self.choice = {}
        self.fail_choice = False

    async def judge_binary(self, state, questions):
        self.calls.append(("binary", state, tuple(questions)))
        return DecisionResult({key: self.scores.get(key, 0.9) for key in questions},
                              f"b-{len(self.calls)}", "fixture", "fixture", Usage(0, 0, None), ())

    async def judge_choice(self, state, options):
        self.calls.append(("choice", state, tuple(options)))
        if self.fail_choice:
            raise ProviderError(503)
        return DecisionResult({key: self.choice.get(key, 1 / len(options)) for key in options},
                              "choice-request", "fixture", "fixture", Usage(0, 0, None), ())


class ConversationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        nodes = []
        for i, center in enumerate("abc"):
            nodes.append(Node(center, None, "category", f"Center {center}", i))
            nodes.append(Node(f"{center}-page", center, "document", f"Page {center}", 0))
            nodes.extend(Node(f"{center}{n}", f"{center}-page", "passage", "Evidence", n,
                              text=f"Exact text {center}{n}", source_id=f"original-{center}{n}") for n in range(2))
        publish_corpus(self.root, "demo", nodes)
        self.corpus = open_corpus(self.root, "demo")
        self.addCleanup(self.corpus.close)
        self.policy = SearchPolicy((2, 1), 20000, 100, 20, multidoc2dial=True)
        self.query = Query("q1", "demo", "current user question", 10)

    async def test_choice_reorders_only_its_shortlist_and_keeps_binary_scores(self):
        judge = ConversationJudge()
        judge.scores = {"a": 0.9, "b": 0.2, "c": 0.1, "a0": 0.8, "a1": 0.9}
        judge.choice = {"a0": 0.95, "a1": 0.05}
        result = await search(self.corpus, replace(self.query, top_k=1), judge,
                              replace(self.policy, choice_size=2))
        self.assertEqual(result.results[0].node.node_id, "a0")
        self.assertEqual(result.results[0].binary_probability, 0.8)
        self.assertEqual(result.results[0].choice_probability, 0.95)
        self.assertEqual(result.results[0].choice_request_id, "choice-request")
        self.assertEqual(judge.calls[-1][2], ("a0", "a1"))
        self.assertEqual(result.stages[-1].kind, "choice")

    async def test_choice_prefix_preserves_binary_tail_without_mixing_scales(self):
        judge = ConversationJudge()
        judge.scores.update(a=0.7, b=0.6, c=0.1, a0=0.9, a1=0.8, b0=0.7, b1=0.6)
        judge.choice = {"a0": 0.01, "a1": 0.99}
        result = await search(self.corpus, self.query, judge,
                              replace(self.policy, branch_budgets=(2, 2), choice_size=2))
        self.assertEqual([r.node.node_id for r in result.results], ["a1", "a0", "b0", "b1"])
        self.assertIsNone(result.results[2].choice_probability)

    async def test_history_is_bounded_and_memory_only_appears_at_page_stage(self):
        history = tuple(ConversationTurn("user" if n % 2 else "agent", f"observed-{n}") for n in range(8))
        context = RetrievalContext(history=history, recent_pages=("c-page",))
        judge = ConversationJudge()
        judge.scores.update(a=0.95, b=0.3, c=0.1, **{"a-page": 0.9, "c-page": 0.1})
        result = await search(self.corpus, self.query, judge, self.policy, context=context)
        self.assertEqual(result.stages[0].retained_ids, ("a", "c"))
        self.assertEqual(result.stages[2].candidate_ids, ("a0", "a1", "c0", "c1"))
        for _, state, _ in judge.calls:
            self.assertEqual([turn["text"] for turn in state["history"]], [f"observed-{n}" for n in range(3, 8)])
        self.assertNotIn("recent_pages", judge.calls[0][1])
        self.assertEqual(judge.calls[1][1]["recent_pages"], ["c-page"])
        self.assertNotIn("recent_pages", judge.calls[2][1])

    async def test_center_threshold_and_recent_passages_are_deduplicated(self):
        for leader, expected in [(0.8, ("a",)), (0.799, ("a", "b"))]:
            judge = ConversationJudge()
            judge.scores.update(a=leader, b=0.2, c=0.1)
            result = await search(self.corpus, self.query, judge, self.policy,
                                  context=RetrievalContext(recent_pages=("a-page",)))
            self.assertEqual(result.stages[0].retained_ids, expected)
            self.assertEqual(result.stages[2].candidate_ids, ("a0", "a1"))

    async def test_sessions_isolate_memory_and_update_only_after_success(self):
        first = DialogueSession("first", self.corpus.revision)
        second = DialogueSession("second", self.corpus.revision)
        example = DialogueQuery("first", 1, self.query, ())
        judge = ConversationJudge()
        judge.scores.update(a=0.95, b=0.1, c=0.1)
        await first.retrieve(self.corpus, example, judge, self.policy)
        self.assertEqual(first.recent_pages, ("a-page",))
        self.assertEqual(second.recent_pages, ())
        judge.fail_choice = True
        with self.assertRaises(RetrievalError):
            await first.retrieve(self.corpus, replace(example, turn_id=3), judge,
                                 replace(self.policy, choice_size=2))
        self.assertEqual(first.recent_pages, ("a-page",))
        with self.assertRaises(ValueError):
            await second.retrieve(self.corpus, example, judge, self.policy)

    async def test_choice_overflow_and_call_budget_do_not_send_partial_choice(self):
        judge = ConversationJudge()
        judge.scores.update(a=0.95, b=0.1, c=0.1)
        with self.assertRaises(RetrievalError):
            await search(self.corpus, self.query, judge, replace(self.policy, choice_size=2, max_calls=3))
        self.assertTrue(all(kind == "binary" for kind, _, _ in judge.calls))

    async def test_session_moves_distinct_pages_to_front_and_keeps_only_two(self):
        session = DialogueSession("d", self.corpus.revision)
        judge = ConversationJudge()
        example = DialogueQuery("d", 1, self.query, ())
        for page in "abc":
            judge.scores = {center: 0.95 if center == page else 0.1 for center in "abc"}
            judge.scores.update({f"{center}0": 0.99 if center == page else 0.1 for center in "abc"})
            judge.scores.update({f"{center}-page": 0.95 if center == page else 0.1 for center in "abc"})
            await session.retrieve(self.corpus, example, judge, self.policy)
        self.assertEqual(session.recent_pages, ("c-page", "b-page"))
        self.assertIn("a0", judge.calls[-1][2])

    async def test_history_only_session_does_not_enable_page_memory(self):
        session = DialogueSession("d", self.corpus.revision)
        example = DialogueQuery("d", 1, self.query, ())
        policy = replace(self.policy, multidoc2dial=False)
        for _ in range(2):
            await session.retrieve(self.corpus, example, ConversationJudge(), policy)
        self.assertEqual(session.recent_pages, ())

    async def test_choice_byte_overflow_is_not_split_and_singletons_skip_choice(self):
        for count in (1, 2):
            nodes = [Node(f"flat{n}", None, "passage", "Evidence", n,
                          text="x" * 1500, source_id=f"original-{n}") for n in range(count)]
            publish_corpus(self.root, "flat", nodes)
            judge = ConversationJudge()
            policy = SearchPolicy((), 3000, 100, 20, choice_size=20)
            with open_corpus(self.root, "flat") as corpus:
                if count == 1:
                    result = await search(corpus, Query("q", "flat", "query", 1), judge, policy)
                    self.assertEqual(len(result.results), 1)
                else:
                    with self.assertRaises(RetrievalError) as caught:
                        await search(corpus, Query("q", "flat", "query", 1), judge, policy)
                    self.assertEqual(caught.exception.stages[-1].kind, "choice")
            self.assertTrue(all(kind == "binary" for kind, _, _ in judge.calls))

    async def test_separate_choice_ceiling_keeps_binary_batches_small_and_all_text_intact(self):
        nodes = [Node(f"flat{n}", None, "passage", "Evidence", n,
                      text="x" * 1500, source_id=f"original-{n}") for n in range(2)]
        publish_corpus(self.root, "flat", nodes)
        policy = SearchPolicy((), 3000, 100, 20, choice_size=20, max_choice_request_bytes=5000)
        judge = ConversationJudge()
        with open_corpus(self.root, "flat") as corpus:
            result = await search(corpus, Query("q", "flat", "query", 2), judge, policy)
        self.assertEqual(len(result.results), 2)
        self.assertTrue(all(batch.request_bytes <= 3000 for batch in result.stages[0].batches))
        choice = result.stages[-1].batches[0]
        self.assertGreater(choice.request_bytes, 3000)
        self.assertLessEqual(choice.request_bytes, 5000)
        self.assertEqual([c["text"] for c in judge.calls[-1][1]["candidates"]], ["x" * 1500] * 2)
        with self.assertRaises(ValueError):
            replace(policy, max_choice_request_bytes=0)


if __name__ == "__main__":
    unittest.main()
