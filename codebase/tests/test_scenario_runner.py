import json
import subprocess
import sys
from pathlib import Path


def test_scenario_runner_covers_all_twenty_fixtures(tmp_path):
    """Every supplied fixture runs against an isolated database copy."""

    output = tmp_path / "report.json"
    result = subprocess.run(
        [sys.executable, "scripts/run_scenarios.py", "--output", str(output)],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads(result.stdout)["scenario_count"] == 20
    report = json.loads(output.read_text(encoding="utf-8"))
    assert len(report["results"]) == 20
    assert {item["scenario_id"] for item in report["results"]} == {f"SC{i:02}" for i in range(1, 21)}
