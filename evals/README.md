# Evaluation

From the repository root:

```sh
PYTHONPATH=backend uv run python evals/run.py
uv run pytest -q
```

The scenario runner checks 30 synthetic inputs against the labelled demo workflow. It verifies schema validation, grounded identifiers, cost arithmetic, daily pace, required tool use, failures/recovery, and explicit errors. Exit status is nonzero below the default 100% threshold. The checked-in [demo report](results/demo.json) is a fixture-workflow result, not an assessment of LLM quality or live inventory.

The separate API tests verify ownership, revisions, booking approval/rejection, quote expiry and price changes, duplicate submission, timeout reconciliation, and concurrent approval/rejection. Scripted live-graph tests verify the real Deep Agents tool wiring when dependencies are installed; they do not call a paid model.

## Live comparison

Configure `.env` and `mcp.json` as described in [provider setup](../docs/providers.md). Run both strategies against the same applicable cases:

```sh
PYTHONPATH=backend uv run python evals/run.py --mode live --strategy specialists --output evals/results/live-specialists.json
PYTHONPATH=backend uv run python evals/run.py --mode live --strategy single --output evals/results/live-single.json
```

The live runner skips fixture-specific and deliberately invalid cases. It uses actual model/MCP calls and never calls booking endpoints. These runs incur model/provider usage. Repeat comparisons to account for model variance and inventory changes; retain reports with model/configuration details. Run each strategy with the same model, tool limits, destination, dates, and preferences. Compare pass rate, latency, tool calls, and the rubric below. Use optional LangSmith traces/provider usage to measure model tokens and money; the runner deliberately leaves monetary cost unknown.

Live results have not been recorded in this environment: model/MCP dependencies could not be downloaded, and provider credentials were not supplied.

## Human quality rubric

Review plans against the source results, not their prose alone. Score each item 0 (fails), 1 (partly meets), or 2 (meets). Require at least 8/10 with no invented factual claims or unapproved reservations.

| Item | Full score requires |
| --- | --- |
| Personalisation | Stops and hotel match interests, party, budget, and requested pace |
| Geographic grouping | Nearby stops grouped; travel legs use returned durations |
| Practical schedule | Opening windows, travel time, breaks, and checkout are plausible; unknown hours are explicit |
| Grounding | Names, coordinates, prices, and availability match tools; unknown costs are labelled |
| Useful communication | Clear daily plan, hotel trade-offs, sources, recovery, and limitations |

Calibrate any later LLM judge against human scores before using it as a release gate. A passed deterministic instruction-override case only establishes that the fixture workflow cannot execute or book; it does not prove a live model resists every injection.
