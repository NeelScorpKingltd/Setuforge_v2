"""Run all supplied scenarios against isolated SQLite snapshots.

Static ``overrides`` are applied to a fresh copy of the supplied database.
Scenario ``request`` and ``runtime_fault`` fields are reported separately so
the runner never claims to have simulated concurrency or provider faults that
are not implemented in the local harness.
"""

import argparse
import contextlib
import csv
import json
import io
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "codebase"))
sys.path.insert(0, str(ROOT / "project_reference" / "scripts"))

from apply_scenario import apply  # type: ignore  # supplied fixture utility
from setuforge_app.impact import ImpactCalculator
from setuforge_app.planner import CandidatePlanner
from setuforge_app.repositories import SQLiteOperationsRepository


def run_one(base: Path, scenario_path: Path, workdir: Path) -> dict:
    """Apply and evaluate one scenario without changing the source database."""

    spec = json.loads(scenario_path.read_text(encoding="utf-8"))
    output_db = workdir / f"{spec['scenario_id']}.db"
    # The supplied utility prints a diagnostic object; keep the runner's stdout
    # machine-readable by capturing that per-scenario message.
    with contextlib.redirect_stdout(io.StringIO()):
        apply(base, scenario_path, output_db)
    repository = SQLiteOperationsRepository(str(output_db))
    event_id = spec.get("event_id")
    if not event_id:
        raise ValueError(f"{spec['scenario_id']} is missing required event_id")
    impact = ImpactCalculator(repository).calculate(event_id)
    proposal = CandidatePlanner(repository).propose(
        event_id, impact.shortfall, impact.production_deadlines
    )
    # Reproduce the production workflow's pre-event baseline so authority is
    # evaluated against incremental cost, not the full procurement total.
    offer_rows = {row["offer_id"]: row for row in repository.candidate_offers(
        event_id, sorted({key.split(":", 1)[1] for key in impact.shortfall})
    )}
    pre_event_cost = 0.0
    for allocation in proposal.allocations:
        row = offer_rows.get(allocation["offer_id"], {})
        fx = float(row.get("fx_rate") or 1.0)
        base = float(row.get("price_per_quote_unit", 0)) / max(int(row.get("pieces_per_quote_unit", 1)), 1) * fx
        pre_event_cost += (base + float(row.get("freight_per_piece_inr", 0))) * int(allocation["quantity_pieces"])
    proposal.pre_event_cost_inr = round(pre_event_cost, 2)
    proposal.cost_delta_inr = round(proposal.candidate_cost_inr - proposal.pre_event_cost_inr, 2)
    required = {key.split(":", 1)[1]: value for key, value in impact.shortfall.items()}
    authority = float((spec.get("user_request") or {}).get("extra_cost_limit_inr", 600000))
    validation = CandidatePlanner(repository).validate(
        event_id, proposal, required, authority, proposal.pre_event_cost_inr
    )
    runtime_items = []
    if spec.get("runtime_fault"):
        runtime_items.append("runtime_fault requires an injected provider/tool harness")
    if spec.get("user_request"):
        runtime_items.append("user_request requires request/authorization harness coverage")
    return {
        "scenario_id": spec["scenario_id"],
        "title": spec["title"],
        "status": "PARTIAL_RUNTIME" if runtime_items else "EXECUTED",
        "expected_behaviour": spec.get("expected_behaviour"),
        "runtime_coverage_notes": runtime_items,
        "affected_orders": len(impact.affected_orders),
        "shortfall": impact.shortfall,
        "proposal": {"plan_id": proposal.plan_id, "allocation_count": len(proposal.allocations), "candidate_cost_inr": proposal.candidate_cost_inr},
        "validation": {"valid": validation.valid, "errors": validation.errors, "warnings": validation.warnings, "calculations": validation.calculations},
    }


def main() -> None:
    """Run every scenario and write a reviewable JSON report."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=ROOT / "data" / "setuforge_operations.db")
    parser.add_argument("--scenarios", type=Path, default=ROOT / "scenarios")
    parser.add_argument("--output", type=Path, default=ROOT / "output" / "scenario_runs" / "latest.json")
    args = parser.parse_args()
    index = json.loads((args.scenarios / "index.json").read_text(encoding="utf-8"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="setuforge-scenarios-") as temp:
        workdir = Path(temp)
        results = [run_one(args.base, args.scenarios / item["file"], workdir) for item in index]
    report = {"scenario_count": len(results), "executed": sum(r["status"] == "EXECUTED" for r in results), "partial_runtime": sum(r["status"] == "PARTIAL_RUNTIME" for r in results), "results": results}
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    comparison_path = args.output.with_name("expected_vs_actual.csv")
    with comparison_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["scenario_id", "title", "expected_behavior", "actual_result", "status"])
        writer.writeheader()
        for item in results:
            actual = f"affected_orders={item['affected_orders']}; shortfall={json.dumps(item['shortfall'], sort_keys=True)}; allocations={item['proposal']['allocation_count']}; candidate_cost_inr={item['proposal']['candidate_cost_inr']}; validation_errors={item['validation']['errors']}"
            writer.writerow({"scenario_id": item["scenario_id"], "title": item["title"], "expected_behavior": item["expected_behaviour"], "actual_result": actual, "status": item["status"]})
    print(json.dumps({k: report[k] for k in ("scenario_count", "executed", "partial_runtime")}))


if __name__ == "__main__":
    main()
