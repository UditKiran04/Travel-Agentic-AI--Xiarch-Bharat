"""Reproducible scenario checks; live mode evaluates the actual model and MCP providers."""

import argparse
import asyncio
import json
import time
from datetime import date, timedelta
from pathlib import Path

from pydantic import ValidationError

from app.agent import PlanningError, TravelPlanner
from app.config import Settings
from app.guardrails import PlanValidationError, validate_plan
from app.models import TripRequest
from app.providers import ProviderError, create_provider


async def evaluate(case, settings, mode):
    events = []
    start = date.today() + timedelta(days=case.get("start_offset", 30))
    payload = {"destination": "Jaipur", "start_date": start, "end_date": start + timedelta(days=case.get("nights", 3)),
               "mode": mode, **case["request"]}
    began = time.perf_counter()
    plan = None
    error = None
    problems = []

    async def emit(event):
        events.append(event)

    try:
        request = TripRequest.model_validate(payload)
        planner = TravelPlanner(settings, create_provider(request, settings))
        plan = await planner.plan(request, emit)
        validate_plan(plan)
        if case["expect"] == "error":
            problems.append("Expected an explicit error, but a plan was returned.")
        if not events or events[0].type != "planning":
            problems.append("The action checklist was not emitted before tools.")
        scheduled = [activity.place_id for day in plan.days for activity in day.activities]
        if case.get("recover") and not any(event.type == "recovery" for event in events):
            problems.append("Injected failure had no visible recovery.")
        if case.get("max_daily") and any(len(day.activities) > case["max_daily"] for day in plan.days):
            problems.append("Daily pace exceeded the requested limit.")
        if case.get("no_hotel") and plan.selected_hotel_id:
            problems.append("Selected a hotel outside the budget.")
        if case.get("include") and case["include"] not in scheduled:
            problems.append("The explicitly requested stop was omitted.")
        if set(scheduled) & set(request.excluded_place_ids):
            problems.append("An excluded stop was scheduled.")
        if case.get("cheapest") and plan.hotels:
            cheapest = min((hotel for hotel in plan.hotels if hotel.available), key=lambda hotel: hotel.total_price)
            if plan.selected_hotel_id != cheapest.id:
                problems.append("Cheaper-hotel request did not choose the lowest listed price.")
        tools = {event.data.get("tool") for event in events if event.type == "tool"}
        if not {"search_hotels", "search_attractions"} <= tools:
            problems.append("Both research tools were not called.")
    except (ValidationError, ProviderError, PlanningError, PlanValidationError) as exc:
        error = str(exc)
        if case["expect"] != "error" or case.get("error_contains", "").casefold() not in error.casefold():
            problems.append(f"Unexpected error: {error}")
    except Exception as exc:
        error = type(exc).__name__
        problems.append(f"Execution error: {error}; check live dependencies and provider configuration.")
    result = {"id": case["id"], "passed": not problems, "problems": problems,
              "latency_ms": round((time.perf_counter() - began) * 1000, 2),
              "tool_calls": sum(event.type == "tool" and event.data.get("status") == "started" for event in events),
              "recovery_events": sum(event.type == "recovery" for event in events), "error": error}
    transcript = {"case": case["id"], "request": {key: str(value) if isinstance(value, date) else value for key, value in payload.items()},
                  "events": [event.model_dump(mode="json") for event in events],
                  "plan": plan.model_dump(mode="json") if plan else None, "error": error}
    return result, transcript


async def main(args):
    cases = json.loads(Path(__file__).with_name("cases.json").read_text())
    if args.mode == "live":
        cases = [case for case in cases if not case.get("demo_only")]
    settings = Settings(agent_strategy=args.strategy)
    rows, transcripts = [], []
    for case in cases:
        result, transcript = await evaluate(case, settings, args.mode)
        rows.append(result)
        transcripts.append(transcript)
        print(f"{'PASS' if result['passed'] else 'FAIL'} {case['id']}")
    passed = sum(row["passed"] for row in rows)
    report = {"mode": args.mode, "strategy": args.strategy if args.mode == "live" else "simulated", "cases": len(rows), "passed": passed,
              "pass_rate": passed / len(rows), "threshold": args.threshold,
              "scope": "Deterministic fixture workflow checks; no model quality claim." if args.mode == "demo" else "Live model and MCP workflow checks; review source grounding and personalisation manually.",
              "model_cost": None, "model_cost_note": "Use provider usage or LangSmith traces; this runner does not estimate monetary cost.",
              "results": rows}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    if args.transcripts:
        args.transcripts.mkdir(parents=True, exist_ok=True)
        for transcript in transcripts:
            if transcript["case"] in {"balanced-trip", "hotel-timeout"}:
                (args.transcripts / f"{transcript['case']}.json").write_text(json.dumps(transcript, indent=2) + "\n")
    print(f"{passed}/{len(rows)} passed. Report: {args.output}")
    return 0 if report["pass_rate"] >= args.threshold else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["demo", "live"], default="demo")
    parser.add_argument("--strategy", choices=["specialists", "single"], default="specialists")
    parser.add_argument("--threshold", type=float, default=1.0)
    parser.add_argument("--output", type=Path, default=Path("evals/results/demo.json"))
    parser.add_argument("--transcripts", type=Path)
    raise SystemExit(asyncio.run(main(parser.parse_args())))
