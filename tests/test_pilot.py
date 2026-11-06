import io
import json
import ssl
import tempfile
import unittest
from pathlib import Path

import httpx

from decisionrag.data import Node, Query
from decisionrag.dialogue import DialogueQuery
from decisionrag.judge import Attempt, DecisionResult, Usage, ProviderError, OpenRouterJudge
from decisionrag.pilot import compare_navigation, main
from decisionrag.retrieve import SearchPolicy
from decisionrag.store import open_corpus, publish_corpus


class PilotJudge:
    """Use known synthetic costs to test stop conditions without network access."""

    def __init__(self):
        self.states = []
        self.fail = False

    async def judge_binary(self, state, questions):
        self.states.append(state)
        if self.fail:
            raise ProviderError(401, attempts=(Attempt(1, "http_error", 401),))
        usage = Usage(10, 1, 0.001)
        return DecisionResult({key: 0.9 for key in questions}, "request", "fixture-model", "fixture",
                              usage, (Attempt(1, "success", 200, usage=usage),))

    async def judge_choice(self, state, options):
        usage = Usage(10, 1, 0.001)
        self.states.append(state)
        return DecisionResult({key: 1 / len(options) for key in options}, "choice", "fixture-model", "fixture",
                              usage, (Attempt(1, "success", 200, usage=usage),))


class PilotRunnerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        nodes = [Node("page", None, "document", "Page", 0),
                 Node("a", "page", "passage", "Passage", 0, text="Exact evidence.", source_id="gold")]
        publish_corpus(root, "demo", nodes)
        self.corpus = open_corpus(root, "demo")
        self.addCleanup(self.corpus.close)
        self.example = DialogueQuery("dialogue", 1, Query("q", "demo", "query", 20), ())
        self.policy = SearchPolicy((1,), 10000, 100, 20)

    async def test_both_configurations_use_same_queries_and_labels_stay_out_of_context(self):
        judge = PilotJudge()
        output = io.StringIO()
        report = await compare_navigation(self.corpus, [self.example], {"q": {"gold": 1}},
                                          judge, self.policy, 0.1, output)
        self.assertTrue(report["comparison_complete"])
        self.assertEqual(report["configurations"]["binary"]["metrics"]["1"]["recall"], 1)
        self.assertAlmostEqual(report["known_reported_cost_usd"], 0.004)
        self.assertNotIn('"gold": 1', json.dumps(judge.states))
        self.assertEqual(len(output.getvalue().splitlines()), 2)

    async def test_budget_stops_new_queries_and_records_unattempted_ids(self):
        output = io.StringIO()
        report = await compare_navigation(self.corpus, [self.example], {"q": {"gold": 1}},
                                          PilotJudge(), self.policy, 0.001, output)
        self.assertFalse(report["comparison_complete"])
        self.assertEqual(report["configurations"]["choice"]["unattempted_query_ids"], ["q"])
        self.assertEqual(len(output.getvalue().splitlines()), 1)

    async def test_auth_failure_stops_and_stays_in_metrics_denominator(self):
        judge = PilotJudge()
        judge.fail = True
        report = await compare_navigation(self.corpus, [self.example], {"q": {"gold": 1}},
                                          judge, self.policy, 0.1, io.StringIO())
        self.assertEqual(report["configurations"]["binary"]["failed_queries"], 1)
        self.assertEqual(report["configurations"]["binary"]["metrics"]["1"]["recall"], 0)
        self.assertFalse(report["cost_complete"])
        self.assertEqual(len(judge.states), 1)

    async def test_spending_threshold_is_checked_between_stages_not_only_queries(self):
        judge = PilotJudge()
        report = await compare_navigation(self.corpus, [self.example], {"q": {"gold": 1}},
                                          judge, self.policy, 0.001, io.StringIO())
        self.assertEqual(len(judge.states), 1)
        self.assertEqual(report["configurations"]["binary"]["failed_queries"], 1)
        self.assertTrue(report["cost_complete"])

    async def test_ssl_failure_flushes_a_failed_query_and_returns_a_partial_report(self):
        def handle(request):
            raise ssl.SSLError("bad record mac secret-key")

        output = io.StringIO()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            report = await compare_navigation(self.corpus, [self.example], {"q": {"gold": 1}},
                                              OpenRouterJudge(client, "fixture-key", max_attempts=1),
                                              self.policy, 0.1, output)
        self.assertEqual(report["configurations"]["binary"]["failed_queries"], 1)
        self.assertFalse(report["comparison_complete"])
        self.assertFalse(report["cost_complete"])
        self.assertEqual(json.loads(output.getvalue())["error_type"], "ProviderError")
        self.assertNotIn("secret-key", output.getvalue())

    def test_command_without_live_flag_does_not_load_credentials(self):
        from contextlib import redirect_stdout
        from unittest.mock import patch
        with patch("decisionrag.pilot.load_api_key") as key, redirect_stdout(io.StringIO()):
            self.assertEqual(main([]), 0)
        key.assert_not_called()


if __name__ == "__main__":
    unittest.main()
