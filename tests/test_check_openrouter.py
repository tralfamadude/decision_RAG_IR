import io
import json
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

import httpx

from decisionrag.check_openrouter import check_contract, main
from decisionrag.judge import MODEL, OpenRouterJudge, ProviderError


class LiveCheckCommandTests(unittest.IsolatedAsyncioTestCase):
    async def run_check(self, *, cost=0.00002, budget=0.01, fail_choice=False):
        calls = []
        output = io.StringIO()

        def handle(request):
            calls.append(request)
            questions = json.loads(request.content)["questions"]
            if "selection" in questions:
                if fail_choice:
                    return httpx.Response(401, text="secret-key")
                answers = {"selection": {"type": "choice", "probabilities": {"a": 0.9, "b": 0.1}}}
            else:
                answers = {"a": {"type": "noul", "noul": 0.9}, "b": {"type": "noul", "noul": 0.1}}
            return httpx.Response(200, json={
                "id": f"request-{len(calls)}", "model": MODEL + "-20260917", "provider": "TypeSafe",
                "answers": answers, "usage": {"input_tokens": 50, "output_tokens": 4, "cost": cost},
            })

        self.calls = calls
        self.output = output
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            with redirect_stdout(output):
                await check_contract(OpenRouterJudge(client, "test-key", max_attempts=1), budget)

    async def test_synthetic_contract_uses_two_calls_and_reports_usage(self):
        await self.run_check()
        rows = [json.loads(line) for line in self.output.getvalue().splitlines()]
        self.assertEqual(len(self.calls), 2)
        self.assertEqual([row["stage"] for row in rows], ["binary", "choice"])
        self.assertAlmostEqual(rows[-1]["reported_cost_usd"], 0.00004)
        self.assertEqual(rows[0]["result"]["request_id"], "request-1")
        self.assertNotIn("test-key", self.output.getvalue())

    async def test_unknown_cost_stops_before_the_second_call(self):
        with self.assertRaisesRegex(ValueError, "cost"):
            await self.run_check(cost=None)
        self.assertEqual(len(self.calls), 1)
        self.assertIn('"cost": null', self.output.getvalue())

    async def test_exhausted_budget_stops_before_the_second_call(self):
        with self.assertRaisesRegex(ValueError, "budget"):
            await self.run_check(budget=0.00001)
        self.assertEqual(len(self.calls), 1)

    async def test_second_stage_failure_preserves_first_stage_report(self):
        with self.assertRaises(ProviderError):
            await self.run_check(fail_choice=True)
        rows = [json.loads(line) for line in self.output.getvalue().splitlines()]
        self.assertEqual(rows[0]["stage"], "binary")
        self.assertEqual(rows[1]["stage"], "choice")
        self.assertEqual(rows[1]["attempts"][0]["status_code"], 401)
        self.assertNotIn("secret-key", self.output.getvalue())

    def test_command_is_disabled_by_default_without_loading_credentials(self):
        with patch("decisionrag.check_openrouter.load_api_key") as key:
            with patch("decisionrag.check_openrouter.httpx.AsyncClient") as client:
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(main([]), 0)
        key.assert_not_called()
        client.assert_not_called()

    def test_live_command_requires_explicit_positive_budget(self):
        for args in [["--live"], ["--live", "--max-cost-usd", "0"], ["--live", "--max-cost-usd", "nan"]]:
            with self.subTest(args=args), patch("decisionrag.check_openrouter.load_api_key") as key:
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    main(args)
                key.assert_not_called()


if __name__ == "__main__":
    unittest.main()
