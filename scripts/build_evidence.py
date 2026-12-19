"""Build the submission scenario CSV from the latest scenario-run report."""

import csv
import json
from pathlib import Path


def main() -> None:
    """Convert machine-readable scenario output into the checklist CSV."""

    root = Path(__file__).resolve().parents[1]
    report = json.loads((root / "output" / "scenario_runs" / "latest.json").read_text(encoding="utf-8"))
    destination = root / "evidence" / "scenario_results.csv"
    with destination.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["scenario_id", "expected_behavior", "actual_result", "status", "evidence_ref"])
        for result in report["results"]:
            actual = (
                f"affected_orders={result['affected_orders']}; "
                f"shortfall={json.dumps(result['shortfall'], sort_keys=True)}; "
                f"allocations={result['proposal']['allocation_count']}; "
                f"validation_valid={result['validation']['valid']}"
            )
            # Execution is not the same as proving the prose expectation; keep
            # that distinction visible for the final reviewer.
            status = "EXECUTED_STATIC" if result["status"] == "EXECUTED" else "PARTIAL_RUNTIME"
            writer.writerow([result["scenario_id"], result["expected_behaviour"], actual, status, "output/scenario_runs/latest.json"])
    print(json.dumps({"written": str(destination), "rows": len(report["results"])}))


if __name__ == "__main__":
    main()
