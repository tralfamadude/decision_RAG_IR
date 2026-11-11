import asyncio
import json
import ssl
import unittest
from unittest.mock import AsyncMock, patch
from dataclasses import asdict
from datetime import datetime, timezone

import httpx

from decisionrag.judge import (
    MODEL, OpenRouterJudge, InvalidJudgment, ModelChanged,
    ProviderError, JudgeDeadlineExceeded,
)


def response_body(answers=None):
    return {
        "id": "request-1", "model": MODEL + "-20260917", "provider": "TypeSafe",
        "usage": {"input_tokens": 30, "output_tokens": 4, "cost": 0.00002},
        "answers": answers if answers is not None else {
            "b": {"type": "noul", "noul": 0.2},
            "a": {"type": "noul", "noul": 0.9},
        },
    }


class JudgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.responses = []

        async def handle(request):
            self.requests.append(request)
            response = self.responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(self.client.aclose)
        self.state = "Query: replace card. Candidate a: replacement desk. Candidate b: opening hours."
        self.questions = {"a": "Is this relevant to replacing a card?", "b": "Is this relevant to replacing a card?"}

    def judge(self, **options):
        return OpenRouterJudge(self.client, "test-key", **options)

    async def test_direct_ssl_read_failure_is_sanitized_and_keeps_unknown_billing(self):
        self.responses.append(ssl.SSLError("bad record mac secret-test-key"))
        with self.assertRaises(ProviderError) as caught:
            await self.judge(max_attempts=1).judge_binary(self.state, self.questions)
        self.assertIsNone(caught.exception.attempts[0].usage)
        self.assertEqual(caught.exception.attempts[0].outcome, "transport_error")
        self.assertNotIn("secret-test-key", str(caught.exception))

    async def test_transport_diagnostics_preserve_ssl_cause_and_network_phase_without_secrets(self):
        failure = ssl.SSLError(1, "secret-test-key query-text")
        failure.library = "SSL"
        failure.reason = "DECRYPTION_FAILED_OR_BAD_RECORD_MAC"

        async def handle(request):
            trace = request.extensions["trace"]
            await trace("http11.send_request_body.complete", {"request": request})
            await trace("http11.receive_response_headers.failed", {"exception": failure})
            raise httpx.ReadError("secret-test-key query-text", request=request) from failure

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            with self.assertRaises(ProviderError) as caught:
                await OpenRouterJudge(client, "test-key", max_attempts=1).judge_binary(self.state, self.questions)
        attempt = caught.exception.attempts[0]
        self.assertEqual(attempt.transport_events, ("http11.send_request_body.complete", "http11.receive_response_headers.failed"))
        self.assertEqual([detail.exception_type for detail in attempt.transport_errors], ["httpx.ReadError", "ssl.SSLError"])
        detail = attempt.transport_errors[-1]
        self.assertEqual((detail.errno, detail.ssl_library, detail.ssl_reason), (1, "SSL", "DECRYPTION_FAILED_OR_BAD_RECORD_MAC"))
        self.assertEqual(datetime.fromisoformat(attempt.started_at_utc).tzinfo, timezone.utc)
        self.assertGreaterEqual(attempt.elapsed_seconds, 0)
        self.assertGreater(attempt.request_bytes, len(self.state))
        serialized = json.dumps(asdict(attempt))
        self.assertNotIn("test-key", serialized)
        self.assertNotIn("query-text", serialized)
        self.assertNotIn(self.state, serialized)

    async def test_timeout_protocol_and_socket_errors_remain_distinguishable(self):
        for failure in (httpx.ReadTimeout("secret"), httpx.PoolTimeout("secret"),
                        httpx.RemoteProtocolError("secret"), httpx.ConnectError("secret"),
                        ConnectionResetError(54, "secret")):
            # Socket errors are normally wrapped by HTTPX; retain their cause too.
            error = failure if isinstance(failure, httpx.TransportError) else httpx.ReadError("secret")
            if error is not failure:
                error.__cause__ = failure
            self.responses.append(error)
            with self.subTest(error=type(failure).__name__), self.assertRaises(ProviderError) as caught:
                await self.judge(max_attempts=1).judge_binary(self.state, self.questions)
            detail = caught.exception.attempts[0].transport_errors[-1]
            self.assertTrue(detail.exception_type.endswith(type(failure).__name__))
            self.assertNotIn("secret", json.dumps(asdict(caught.exception.attempts[0])))

    async def test_successful_retry_keeps_each_attempts_own_diagnostics(self):
        self.responses.extend([httpx.ReadError("secret"), httpx.Response(200, json=response_body())])
        with patch("decisionrag.judge.sleep", new_callable=AsyncMock):
            result = await self.judge().judge_binary(self.state, self.questions)
        self.assertEqual(len(result.attempts[0].transport_errors), 1)
        self.assertEqual(result.attempts[1].transport_errors, ())
        self.assertEqual(result.attempts[0].request_bytes, len(self.requests[0].content))
        self.assertEqual(result.attempts[1].request_bytes, len(self.requests[1].content))
        self.assertIsNotNone(result.attempts[1].elapsed_seconds)

    async def test_bad_record_mac_retries_raw_and_httpx_wrapped_ssl_errors(self):
        """Recover the observed TLS alert without changing request bytes or losing failed billing uncertainty."""
        for wrapped in (False, True):
            with self.subTest(wrapped=wrapped):
                self.requests.clear()
                for _ in range(2):
                    failure = ssl.SSLError(1, "private transport message")
                    failure.library, failure.reason = "SSL", "SSLV3_ALERT_BAD_RECORD_MAC"
                    error = httpx.ReadError("private transport message") if wrapped else failure
                    if wrapped:
                        error.__cause__ = failure
                    self.responses.append(error)
                self.responses.append(httpx.Response(200, json=response_body()))
                with patch("decisionrag.judge.sleep", new_callable=AsyncMock) as sleep:
                    result = await self.judge().judge_binary(self.state, self.questions)
                self.assertEqual([attempt.outcome for attempt in result.attempts],
                                 ["transport_error", "transport_error", "success"])
                self.assertEqual([call.args[0] for call in sleep.await_args_list], [.5, 1.])
                self.assertEqual(len(self.requests), 3)
                self.assertEqual(len({request.content for request in self.requests}), 1)
                for attempt in result.attempts[:2]:
                    self.assertEqual(attempt.transport_errors[-1].ssl_reason, "SSLV3_ALERT_BAD_RECORD_MAC")
                    self.assertIsNone(attempt.usage)
                self.assertEqual(result.probabilities, {"a": .9, "b": .2})

    async def test_persistent_bad_record_mac_stops_after_three_total_attempts(self):
        """A persistent TLS alert exhausts the default retry allowance rather than looping."""
        for _ in range(3):
            failure = ssl.SSLError(1, "private transport message")
            failure.library, failure.reason = "SSL", "SSLV3_ALERT_BAD_RECORD_MAC"
            self.responses.append(failure)
        with patch("decisionrag.judge.sleep", new_callable=AsyncMock) as sleep:
            with self.assertRaises(ProviderError) as caught:
                await self.judge().judge_binary(self.state, self.questions)
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(sleep.await_count, 2)
        self.assertEqual([attempt.outcome for attempt in caught.exception.attempts], ["transport_error"] * 3)
        self.assertTrue(all(attempt.usage is None for attempt in caught.exception.attempts))
        self.assertNotIn("private transport message", str(caught.exception))

    async def test_binary_serialization_and_shuffled_answer_mapping(self):
        self.responses.append(httpx.Response(200, json=response_body()))
        result = await self.judge().judge_binary(self.state, self.questions)
        request = self.requests[0]
        self.assertEqual(str(request.url), "https://openrouter.ai/api/alpha/decisions")
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.headers["authorization"], "Bearer test-key")
        payload = json.loads(request.content)
        self.assertEqual(payload["model"], MODEL)
        self.assertEqual(payload["provider"], {"allow_fallbacks": False})
        self.assertEqual(payload["state"], self.state)
        self.assertEqual(list(payload["questions"]), ["a", "b"])
        self.assertEqual(payload["questions"]["a"], {
            "type": "noul", "instructions": "Candidate a: " + self.questions["a"],
            "criteria": {"true": "The candidate is relevant to the query.",
                         "false": "The candidate is not relevant to the query."},
        })
        self.assertEqual(result.probabilities, {"a": 0.9, "b": 0.2})
        self.assertEqual(result.request_id, "request-1")
        self.assertEqual(result.model, MODEL + "-20260917")
        self.assertEqual(result.provider, "TypeSafe")
        self.assertEqual(result.usage.input_tokens, 30)
        self.assertEqual(result.usage.output_tokens, 4)
        self.assertEqual(result.usage.cost, 0.00002)
        self.assertEqual(len(result.attempts), 1)
        self.assertFalse(self.client.is_closed)

    async def test_choice_is_one_distribution_with_explicit_option_labels(self):
        body = response_body({"selection": {"type": "choice", "choice": "a", "confidence": 0.9,
                                             "probabilities": {"b": 0.1, "a": 0.9}}})
        self.responses.append(httpx.Response(200, json=body))
        result = await self.judge().judge_choice(self.state, {"a": "replacement desk", "b": "opening hours"})
        question = json.loads(self.requests[0].content)["questions"]["selection"]
        self.assertEqual(question["type"], "choice")
        self.assertEqual(question["criteria"], {"a": "Candidate a: replacement desk", "b": "Candidate b: opening hours"})
        self.assertEqual(result.probabilities, {"a": 0.9, "b": 0.1})

    async def test_missing_extra_wrong_type_and_invalid_binary_probabilities_fail(self):
        invalid = []
        body = response_body()
        del body["answers"]["a"]
        invalid.append(body)
        body = response_body()
        body["answers"]["extra"] = {"type": "noul", "noul": 0.5}
        invalid.append(body)
        for value in [None, True, "0.7", -0.1, 1.1, float("nan"), float("inf"), 10 ** 400]:
            body = response_body()
            body["answers"]["a"]["noul"] = value
            invalid.append(body)
        body = response_body()
        body["answers"]["a"]["type"] = "choice"
        invalid.append(body)
        for body in invalid:
            with self.subTest(body=body):
                before = len(self.requests)
                self.responses.append(httpx.Response(200, content=json.dumps(body)))
                with self.assertRaises(InvalidJudgment):
                    await self.judge().judge_binary(self.state, self.questions)
                self.assertEqual(len(self.requests), before + 1)

    async def test_choice_requires_exact_options_finite_probabilities_and_unit_sum(self):
        for probabilities in [{"a": 1.0}, {"a": 0.8, "b": 0.1}, {"a": 0.9, "b": 0.1, "c": 0},
                              {"a": True, "b": 0}, {"a": -0.1, "b": 1.1}]:
            with self.subTest(probabilities=probabilities):
                body = response_body({"selection": {"type": "choice", "probabilities": probabilities}})
                self.responses.append(httpx.Response(200, json=body))
                with self.assertRaises(InvalidJudgment):
                    await self.judge().judge_choice(self.state, {"a": "desk", "b": "hours"})

    async def test_duplicate_json_keys_are_rejected_before_mapping(self):
        content = json.dumps(response_body()).replace('"noul": 0.9', '"noul": 0.9, "noul": 0.1')
        self.responses.append(httpx.Response(200, content=content))
        with self.assertRaises(InvalidJudgment):
            await self.judge().judge_binary(self.state, self.questions)

    async def test_untyped_choice_selection_is_rejected(self):
        body = response_body({"selection": {"type": "choice", "choice": ["a"],
                                             "probabilities": {"a": 0.9, "b": 0.1}}})
        self.responses.append(httpx.Response(200, json=body))
        with self.assertRaises(InvalidJudgment):
            await self.judge().judge_choice(self.state, {"a": "desk", "b": "hours"})

    async def test_invalid_response_retains_reported_cost_without_exposing_body(self):
        body = response_body()
        body["answers"] = {"secret-query-test-key": {"type": "noul", "noul": 0.7}}
        self.responses.append(httpx.Response(200, json=body))
        with self.assertRaises(InvalidJudgment) as caught:
            await self.judge().judge_binary(self.state, self.questions)
        self.assertEqual(caught.exception.attempts[-1].usage.cost, 0.00002)
        self.assertNotIn("secret-query-test-key", str(caught.exception))

    async def test_absent_cost_and_optional_request_metadata_remain_unknown(self):
        body = response_body()
        for key in ["id", "provider"]:
            del body[key]
        del body["usage"]["cost"]
        self.responses.append(httpx.Response(200, json=body))
        result = await self.judge().judge_binary(self.state, self.questions)
        self.assertIsNone(result.usage.cost)
        self.assertIsNone(result.request_id)
        self.assertIsNone(result.provider)

    async def test_valid_cost_is_retained_when_other_metadata_is_invalid(self):
        body = response_body()
        body["model"] = None
        self.responses.append(httpx.Response(200, json=body))
        with self.assertRaises(InvalidJudgment) as caught:
            await self.judge().judge_binary(self.state, self.questions)
        self.assertIsNotNone(caught.exception.attempts[0].usage)
        self.assertEqual(caught.exception.attempts[0].usage.cost, 0.00002)

    async def test_invalid_json_metadata_and_usage_fail(self):
        bodies = [[], None]
        for key, value in [("model", 1), ("usage", None), ("id", 3), ("provider", [])]:
            body = response_body()
            body[key] = value
            bodies.append(body)
        for key, value in [("input_tokens", -1), ("output_tokens", True), ("cost", "0.1"),
                           ("cost", -1), ("cost", 10 ** 400)]:
            body = response_body()
            body["usage"][key] = value
            bodies.append(body)
        for body in bodies:
            with self.subTest(body=body):
                self.responses.append(httpx.Response(200, content=json.dumps(body)))
                with self.assertRaises(InvalidJudgment):
                    await self.judge().judge_binary(self.state, self.questions)
        self.responses.append(httpx.Response(200, content="not-json test-key"))
        with self.assertRaises(InvalidJudgment):
            await self.judge().judge_binary(self.state, self.questions)

    async def test_different_model_or_model_change_is_fatal(self):
        judge = self.judge()
        self.responses.append(httpx.Response(200, json=response_body()))
        await judge.judge_binary(self.state, self.questions)
        for model in [MODEL + "-20261001", "another/model"]:
            body = response_body()
            body["model"] = model
            self.responses.append(httpx.Response(200, json=body))
            with self.assertRaises(ModelChanged):
                await judge.judge_binary(self.state, self.questions)

    async def test_rate_limit_and_transient_failure_retries_preserve_attempts(self):
        self.responses.extend([
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(503), httpx.Response(200, json=response_body()),
        ])
        with patch("decisionrag.judge.sleep", new_callable=AsyncMock) as sleep:
            result = await self.judge().judge_binary(self.state, self.questions)
        self.assertEqual([attempt.status_code for attempt in result.attempts], [429, 503, 200])
        self.assertIsNone(result.attempts[0].usage)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [2.0, 1.0])
        self.assertEqual(len({r.content for r in self.requests}), 1)

    async def test_transport_timeouts_are_retried_and_attempt_count_is_bounded(self):
        self.responses.extend([httpx.ReadTimeout("secret-test-key")] * 3)
        with patch("decisionrag.judge.sleep", new_callable=AsyncMock):
            with self.assertRaises(ProviderError) as caught:
                await self.judge().judge_binary(self.state, self.questions)
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(len(caught.exception.attempts), 3)
        self.assertNotIn("test-key", str(caught.exception))

    async def test_permanent_http_errors_and_redirects_are_not_retried(self):
        self.client.follow_redirects = True
        for status in [302, 400, 401, 402, 403, 404, 413, 422, 501]:
            with self.subTest(status=status):
                self.responses.append(httpx.Response(status, headers={"Location": "https://example.org"},
                                                     text="secret-test-key"))
                with self.assertRaises(ProviderError) as caught:
                    await self.judge().judge_binary(self.state, self.questions)
                self.assertEqual(caught.exception.status_code, status)
                self.assertEqual(len(caught.exception.attempts), 1)
                self.assertNotIn("test-key", str(caught.exception))

    async def test_error_envelope_with_http_200_does_not_become_a_success(self):
        self.responses.append(httpx.Response(200, json={"error": {"code": 402, "message": "secret"}}))
        with self.assertRaises(ProviderError) as caught:
            await self.judge().judge_binary(self.state, self.questions)
        self.assertEqual(caught.exception.status_code, 402)

    async def test_retry_after_beyond_deadline_makes_no_second_call(self):
        self.responses.append(httpx.Response(429, headers={"Retry-After": "120"}))
        with self.assertRaises(JudgeDeadlineExceeded) as caught:
            await self.judge(total_timeout=0.1).judge_binary(self.state, self.questions)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(caught.exception.attempts[0].status_code, 429)

    async def test_retry_after_http_date_is_honored(self):
        from datetime import datetime, timedelta, timezone
        from email.utils import format_datetime

        retry_at = datetime.now(timezone.utc) + timedelta(seconds=5)
        self.responses.extend([httpx.Response(503, headers={"Retry-After": format_datetime(retry_at)}),
                               httpx.Response(200, json=response_body())])
        with patch("decisionrag.judge.sleep", new_callable=AsyncMock) as sleep:
            await self.judge().judge_binary(self.state, self.questions)
        self.assertGreater(sleep.await_args.args[0], 0)
        self.assertLessEqual(sleep.await_args.args[0], 5)

    async def test_total_deadline_cancels_inflight_request(self):
        cancelled = asyncio.Event()

        async def slow(request):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
            judge = OpenRouterJudge(client, "test-key", total_timeout=0.02)
            with self.assertRaises(JudgeDeadlineExceeded) as caught:
                await judge.judge_binary(self.state, self.questions)
            self.assertTrue(cancelled.is_set())
            self.assertEqual(len(caught.exception.attempts), 1)

    async def test_caller_cancellation_propagates_without_retry(self):
        entered = asyncio.Event()
        calls = 0

        async def slow(request):
            nonlocal calls
            calls += 1
            entered.set()
            await asyncio.Event().wait()

        async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
            task = asyncio.create_task(OpenRouterJudge(client, "test-key").judge_binary(self.state, self.questions))
            await entered.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError) as caught:
                await task
            self.assertEqual(caught.exception.attempts[0].outcome, "cancelled")
            self.assertIsNotNone(caught.exception.attempts[0].elapsed_seconds)
        self.assertEqual(calls, 1)

    async def test_cancellation_during_retry_wait_retains_the_completed_failed_attempt(self):
        waiting = asyncio.Event()

        async def backoff(delay):
            waiting.set()
            await asyncio.Event().wait()

        self.responses.append(httpx.ReadError("secret"))
        with patch("decisionrag.judge.sleep", backoff):
            task = asyncio.create_task(self.judge().judge_binary(self.state, self.questions))
            await waiting.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError) as caught:
                await task
        self.assertEqual(len(caught.exception.attempts), 1)
        self.assertEqual(caught.exception.attempts[0].outcome, "transport_error")
        self.assertEqual(len(self.requests), 1)

    async def test_invalid_local_inputs_make_no_request(self):
        for questions in [{}, {"a": ""}, {"": "question"}]:
            with self.subTest(questions=questions), self.assertRaises(ValueError):
                await self.judge().judge_binary(self.state, questions)
        with self.assertRaises(ValueError):
            await self.judge().judge_choice(self.state, {"a": "only one"})
        with self.assertRaises(ValueError):
            OpenRouterJudge(self.client, "")
        for options in [{"max_attempts": 0}, {"max_attempts": True}, {"request_timeout": -1},
                        {"total_timeout": float("inf")}]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.judge(**options)
        self.assertEqual(self.requests, [])


if __name__ == "__main__":
    unittest.main()
