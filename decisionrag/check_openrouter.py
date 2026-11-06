"""Opt-in, one-shot contract check using only synthetic public text."""

import argparse
import asyncio
import json
import math
import sys
from dataclasses import asdict

import httpx

from .config import load_api_key
from .judge import JudgeError, OpenRouterJudge


STATE = {
    "query": "Where can I get a replacement membership card?",
    "candidates": {
        "a": "Request a replacement membership card at the membership desk.",
        "b": "The visitor parking lot closes at midnight.",
    },
}


async def check_contract(judge: OpenRouterJudge, max_cost_usd: float) -> None:
    if not math.isfinite(max_cost_usd) or max_cost_usd <= 0:
        raise ValueError("The live check requires a positive finite budget in USD.")
    reported_cost = 0.0
    questions = {key: "Does this candidate answer the query?" for key in STATE["candidates"]}
    stages = [("binary", judge.judge_binary, questions),
              ("choice", judge.judge_choice, STATE["candidates"])]
    for stage, method, candidates in stages:
        if reported_cost >= max_cost_usd:
            raise ValueError("The reported cost reached the live-check budget; no further requests were sent.")
        try:
            result = await method(STATE, candidates)
        except JudgeError as error:
            print(json.dumps({"stage": stage, "error": type(error).__name__,
                              "attempts": [asdict(a) for a in error.attempts],
                              "prior_reported_cost_usd": reported_cost}), flush=True)
            raise
        costs = [attempt.usage.cost if attempt.usage else None for attempt in result.attempts]
        known_cost = all(cost is not None for cost in costs)
        if known_cost:
            reported_cost += sum(costs)
        print(json.dumps({"stage": stage, "result": asdict(result),
                          "reported_cost_usd": reported_cost if known_cost else None}), flush=True)
        if not known_cost:
            raise ValueError("OpenRouter did not report complete cost accounting; inspect account usage before continuing.")
        if reported_cost > max_cost_usd:
            raise ValueError("The reported cost exceeded the live-check budget; inspect the OpenRouter key spending limit.")
        if not result.request_id or not result.provider:
            raise ValueError("The live contract requires a response ID and provider for tracing.")
        if result.probabilities["a"] <= result.probabilities["b"]:
            raise ValueError("The synthetic relevant passage did not outrank the unrelated passage; inspect the contract report.")


async def _run_live(max_cost_usd: float) -> None:
    api_key = load_api_key()
    async with httpx.AsyncClient() as client:
        judge = OpenRouterJudge(client, api_key, max_attempts=1)
        await check_contract(judge, max_cost_usd)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Send up to two paid synthetic requests to OpenRouter")
    parser.add_argument("--max-cost-usd", type=float, help="Stop at this reported spend; also set an OpenRouter key limit")
    args = parser.parse_args(argv)
    if not args.live:
        print("Live check disabled. Use --live --max-cost-usd AMOUNT after configuring an OpenRouter key spending limit.")
        return 0
    if args.max_cost_usd is None or not math.isfinite(args.max_cost_usd) or args.max_cost_usd <= 0:
        parser.error("--live requires a positive finite --max-cost-usd budget")
    try:
        asyncio.run(_run_live(args.max_cost_usd))
    except (JudgeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
