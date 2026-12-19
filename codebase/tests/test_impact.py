"""Tests for deterministic impact calculation over the copied source snapshot."""

from setuforge_app.impact import ImpactCalculator
from setuforge_app.repositories import SQLiteOperationsRepository


def test_evt001_has_pune_component_shortfalls():
    """The base incident should reproduce the known C01/C02 exposure."""

    impact = ImpactCalculator(SQLiteOperationsRepository("data/setuforge_operations.db")).calculate("EVT001")
    assert len(impact.affected_orders) == 8
    assert impact.requirements["PL01:C01"] == 8000
    assert impact.requirements["PL01:C02"] == 4000
    assert impact.shortfall["PL01:C01"] == 6000
    assert impact.shortfall["PL01:C02"] == 3000
