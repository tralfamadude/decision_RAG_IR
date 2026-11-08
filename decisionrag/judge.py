import asyncio
import json
import math
import re
import ssl
from asyncio import sleep
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx


MODEL = "typesafe/jev-1.13"
ENDPOINT = "https://openrouter.ai/api/alpha/decisions"
RETRYABLE_STATUSES = {408, 429, 500, 502, 503, 504, 524, 529}


def binary_questions(questions: Mapping[str, str]) -> dict:
    """Build the typed binary questions shared by packing and transport."""
    return {
        key: {"type": "noul", "instructions": f"Candidate {key}: {instructions}",
              "criteria": {"true": "The candidate is relevant to the query.",
                           "false": "The candidate is not relevant to the query."}}
        for key, instructions in questions.items()
    }


def request_bytes(state, questions: dict) -> bytes:
    """Encode the complete request so packing measures exactly what is sent."""
    payload = {"model": MODEL, "state": state, "questions": questions,
               "provider": {"allow_fallbacks": False}}
    return json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")


def choice_questions(options: Mapping[str, str]) -> dict:
    """Share the complete choice envelope between sizing and transport."""
    return {"selection": {
        "type": "choice", "instructions": "Which candidate provides the most relevant evidence for the query?",
        "criteria": {key: f"Candidate {key}: {description}" for key, description in options.items()},
    }}


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cost: float | None


@dataclass(frozen=True)
class TransportErrorDetail:
    """Keep diagnostic codes without exception messages, URLs, or request data."""

    exception_type: str
    errno: int | None = None
    ssl_library: str | None = None
    ssl_reason: str | None = None


def _transport_errors(error: BaseException) -> tuple[TransportErrorDetail, ...]:
    """Retain nested socket/TLS causes while excluding free-form error text."""
    details, seen = [], set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        codes = {}
        if isinstance(error, ssl.SSLError):
            for field in ("library", "reason"):
                value = getattr(error, field, None)
                if isinstance(value, str) and re.fullmatch(r"[A-Z0-9_]{1,100}", value):
                    codes["ssl_" + field] = value
        number = getattr(error, "errno", None)
        details.append(TransportErrorDetail(f"{type(error).__module__}.{type(error).__name__}",
                                            number if type(number) is int else None, **codes))
        error = error.__cause__ or (error.__context__ if not error.__suppress_context__ else None)
    return tuple(details)


@dataclass(frozen=True)
class Attempt:
    """Keep billing and sanitized network diagnostics for one HTTP attempt."""

    number: int
    outcome: str
    status_code: int | None = None
    request_id: str | None = None
    model: str | None = None
    provider: str | None = None
    usage: Usage | None = None
    started_at_utc: str | None = None
    elapsed_seconds: float | None = None
    request_bytes: int | None = None
    transport_events: tuple[str, ...] = ()
    transport_errors: tuple[TransportErrorDetail, ...] = ()


@dataclass(frozen=True)
class DecisionResult:
    probabilities: dict[str, float]
    request_id: str | None
    model: str
    provider: str | None
    usage: Usage
    attempts: tuple[Attempt, ...]


class JudgeError(Exception):
    def __init__(self, message: str, *, attempts: tuple[Attempt, ...] = ()):
        super().__init__(message)
        self.attempts = attempts


class InvalidJudgment(JudgeError):
    pass


class ModelChanged(InvalidJudgment):
    pass


class JudgeDeadlineExceeded(JudgeError):
    pass


class ProviderError(JudgeError):
    def __init__(self, status_code: int | None, *, attempts: tuple[Attempt, ...] = ()):
        remedies = {
            401: "Set a valid OPENROUTER_API_KEY.",
            402: "Check OpenRouter credits and the API key spending limit.",
            403: "Check OpenRouter account permissions and budget restrictions.",
            404: "Verify that the configured Jev model is available on OpenRouter.",
            413: "Reduce the request size without truncating stored evidence.",
            429: "Check OpenRouter quotas and reduce request concurrency.",
        }
        if status_code is None:
            message = "OpenRouter transport failed; check connectivity and request timeout settings."
        else:
            message = f"OpenRouter returned status {status_code}. " + remedies.get(
                status_code, "Check the Decisions request contract and provider availability."
            )
        super().__init__(message, attempts=attempts)
        self.status_code = status_code


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _decode(response: httpx.Response) -> dict:
    try:
        value = json.loads(response.content, object_pairs_hook=_unique_object)
    except (ValueError, UnicodeError):
        raise InvalidJudgment("OpenRouter returned invalid JSON; verify the Decisions response contract.") from None
    if not isinstance(value, dict):
        raise InvalidJudgment("OpenRouter response must be an object.")
    return value


def _probability(value) -> float:
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise InvalidJudgment("OpenRouter returned a non-finite or out-of-range probability.")
    return float(value)


def _usage(value) -> Usage:
    if not isinstance(value, dict):
        raise InvalidJudgment("OpenRouter response is missing usage accounting.")
    for key in ("input_tokens", "output_tokens"):
        if type(value.get(key)) is not int or value[key] < 0:
            raise InvalidJudgment("OpenRouter returned invalid token usage accounting.")
    cost = value.get("cost")
    if cost is not None:
        try:
            if type(cost) not in (int, float) or cost < 0:
                raise ValueError
            cost = float(cost)
            if not math.isfinite(cost):
                raise ValueError
        except (ValueError, OverflowError):
            raise InvalidJudgment("OpenRouter returned invalid cost accounting.") from None
    return Usage(value["input_tokens"], value["output_tokens"], cost)


def _metadata(body: dict, attempt: Attempt) -> Attempt:
    model = body.get("model")
    if not isinstance(model, str) or not model.strip():
        raise InvalidJudgment("OpenRouter response is missing the returned model identity.")
    for key in ("id", "provider"):
        value = body.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise InvalidJudgment("OpenRouter returned invalid request/provider metadata.")
    return replace(attempt, request_id=body.get("id"), model=model, provider=body.get("provider"))


def _retry_delay(header: str | None, attempt_number: int) -> float:
    if header is not None:
        try:
            delay = float(header)
        except ValueError:
            try:
                date = parsedate_to_datetime(header)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                delay = max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                delay = -1
        if math.isfinite(delay) and delay >= 0:
            return delay
    return min(0.5 * 2 ** min(attempt_number - 1, 4), 8.0)


class OpenRouterJudge:
    def __init__(
        self, client: httpx.AsyncClient, api_key: str, *,
        max_attempts: int = 3, request_timeout: float = 30.0, total_timeout: float = 60.0,
    ):
        if not isinstance(api_key, str) or not api_key or any(c.isspace() for c in api_key):
            raise ValueError("Set a nonempty OPENROUTER_API_KEY without whitespace.")
        if type(max_attempts) is not int or max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        for value in (request_timeout, total_timeout):
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError("Request and total timeouts must be positive finite seconds")
        self._client = client
        self._api_key = api_key
        self._max_attempts = max_attempts
        self._request_timeout = request_timeout
        self._total_timeout = total_timeout
        self._returned_model = None

    @staticmethod
    def _validate_inputs(state, candidates: Mapping[str, str]) -> None:
        if not isinstance(state, (str, dict, list)) or not state:
            raise ValueError("state must be nonempty text, an object, or an array")
        if not candidates or any(not isinstance(k, str) or not k.strip()
                                 or not isinstance(v, str) or not v.strip() for k, v in candidates.items()):
            raise ValueError("Candidates must have nonempty string identifiers and descriptions")

    async def judge_binary(self, state, questions: Mapping[str, str]) -> DecisionResult:
        """Judge each candidate independently against the supplied shared state."""
        self._validate_inputs(state, questions)
        return await self._request(state, binary_questions(questions))

    async def judge_choice(self, state, options: Mapping[str, str]) -> DecisionResult:
        """Compare every supplied option in one competitive distribution."""
        self._validate_inputs(state, options)
        if not 2 <= len(options) <= 255:
            raise ValueError("Choice requires between 2 and 255 options")
        return await self._request(state, choice_questions(options))

    def _probabilities(self, body: dict, questions: dict) -> dict[str, float]:
        answers = body.get("answers")
        if not isinstance(answers, dict) or answers.keys() != questions.keys():
            raise InvalidJudgment("OpenRouter answer IDs do not exactly match the requested questions.")
        probabilities = {}
        for question_id, question in questions.items():
            answer = answers[question_id]
            if not isinstance(answer, dict) or answer.get("type") != question["type"]:
                raise InvalidJudgment("OpenRouter returned an incorrect answer type.")
            if question["type"] == "noul":
                probabilities[question_id] = _probability(answer.get("noul"))
            else:
                options = question["criteria"]
                values = answer.get("probabilities")
                if not isinstance(values, dict) or values.keys() != options.keys():
                    raise InvalidJudgment("OpenRouter choice probabilities do not exactly cover the options.")
                probabilities = {key: _probability(values[key]) for key in options}
                if not math.isclose(math.fsum(probabilities.values()), 1.0, rel_tol=0, abs_tol=1e-6):
                    raise InvalidJudgment("OpenRouter choice probabilities do not sum to one.")
                if "choice" in answer and (not isinstance(answer["choice"], str) or answer["choice"] not in options):
                    raise InvalidJudgment("OpenRouter returned an unknown selected option.")
                if "confidence" in answer:
                    _probability(answer["confidence"])
        return probabilities

    async def _request(self, state, questions: dict) -> DecisionResult:
        """Send a typed request within the adapter's attempt and deadline bounds."""
        content = request_bytes(state, questions)
        attempts = []
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._total_timeout
        try:
            async with asyncio.timeout_at(deadline):
                for number in range(1, self._max_attempts + 1):
                    started = loop.time()
                    events = []
                    attempts.append(Attempt(number, "in_flight", started_at_utc=datetime.now(timezone.utc).isoformat(),
                                            request_bytes=len(content)))

                    async def trace(name, info):
                        """Record SDK event names only; info can contain headers and payloads."""
                        events.append(name)

                    def finish_attempt(**changes):
                        """Freeze timing and transport progress before returning or propagating failure."""
                        attempts[-1] = replace(attempts[-1], elapsed_seconds=loop.time() - started,
                                               transport_events=tuple(events), **changes)

                    retry_after = None
                    try:
                        async with asyncio.timeout(self._request_timeout):
                            response = await self._client.post(
                                ENDPOINT, content=content,
                                headers={"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"},
                                timeout=self._request_timeout, follow_redirects=False, auth=None,
                                extensions={"trace": trace},
                            )
                    except asyncio.CancelledError:
                        finish_attempt(outcome="cancelled")
                        raise
                    except (httpx.TransportError, ssl.SSLError, TimeoutError) as cause:
                        finish_attempt(outcome="transport_error", transport_errors=_transport_errors(cause))
                        error = ProviderError(None)
                    else:
                        finish_attempt()
                        status = response.status_code
                        attempts[-1] = replace(attempts[-1], status_code=status, outcome="http_error")
                        if status == 200:
                            try:
                                body = _decode(response)
                                if "error" in body:
                                    envelope = body["error"]
                                    status = envelope.get("code") if isinstance(envelope, dict) else None
                                    if type(status) is not int or not 400 <= status <= 599:
                                        raise InvalidJudgment("OpenRouter returned an invalid error envelope.")
                                    attempts[-1] = replace(attempts[-1], status_code=status)
                                else:
                                    attempts[-1] = replace(attempts[-1], usage=_usage(body.get("usage")))
                                    attempts[-1] = _metadata(body, attempts[-1])
                                    model = attempts[-1].model
                                    if (not re.fullmatch(re.escape(MODEL) + r"(?:-\d{8})?", model)
                                            or self._returned_model not in (None, model)):
                                        raise ModelChanged("OpenRouter returned a different model; stop the run and verify model availability.")
                                    probabilities = self._probabilities(body, questions)
                                    self._returned_model = model
                                    attempts[-1] = replace(attempts[-1], outcome="success")
                                    meta = attempts[-1]
                                    return DecisionResult(probabilities, meta.request_id, model, meta.provider,
                                                          meta.usage, tuple(attempts))
                            except InvalidJudgment as error:
                                attempts[-1] = replace(attempts[-1], outcome="invalid_response")
                                error.attempts = tuple(attempts)
                                raise error from None
                        error = ProviderError(status)
                        if status not in RETRYABLE_STATUSES:
                            error.attempts = tuple(attempts)
                            raise error
                        retry_after = response.headers.get("Retry-After")
                    if number == self._max_attempts:
                        error.attempts = tuple(attempts)
                        raise error from None
                    delay = _retry_delay(retry_after, number)
                    if delay >= deadline - asyncio.get_running_loop().time():
                        raise JudgeDeadlineExceeded("OpenRouter retry would exceed the total deadline.", attempts=tuple(attempts))
                    await sleep(delay)
        except asyncio.CancelledError as error:
            error.attempts = tuple(attempts)
            raise
        except TimeoutError:
            if attempts and attempts[-1].outcome in ("in_flight", "cancelled"):
                attempts[-1] = replace(attempts[-1], outcome="deadline")
            raise JudgeDeadlineExceeded("OpenRouter request exceeded its total deadline.", attempts=tuple(attempts)) from None
