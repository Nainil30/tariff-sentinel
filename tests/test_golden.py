"""Golden cases: hand-computed expectations, exact to the cent (tests/golden/golden_cases.yaml)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from tariff_sentinel.engine.resolver import resolve
from tariff_sentinel.models import DutyRequest
from tariff_sentinel.rules_store import apply_scenario, load_ruleset

CASES_FILE = Path(__file__).parent / "golden" / "golden_cases.yaml"
SPEC = yaml.safe_load(CASES_FILE.read_text(encoding="utf-8"))
BASE = load_ruleset()


def _request(case: dict) -> DutyRequest:
    data = {**SPEC["defaults"], **case["request"]}
    return DutyRequest.model_validate(data)


@pytest.mark.parametrize("case", SPEC["cases"], ids=[c["id"] for c in SPEC["cases"]])
def test_golden(case):
    rs = apply_scenario(BASE, case["scenario"]) if case.get("scenario") else BASE
    res = resolve(_request(case), rs)
    exp = case["expect"]
    for field in ("duty_total", "base_duty", "mpf", "hmf", "customs_value_usd"):
        if field in exp:
            assert getattr(res, field) == Decimal(exp[field]), f"{field}: {getattr(res, field)} != {exp[field]}"
    for rule_id, amount in (exp.get("layers") or {}).items():
        got = sum((x.amount for x in res.layers if x.rule_id == rule_id), Decimal("0"))
        assert got == Decimal(amount), f"layer {rule_id}: {got} != {amount}"
    for rule_id, needle in (exp.get("excluded") or {}).items():
        hits = [a for a in res.audit if a.rule_id == rule_id and a.status == "excluded"]
        assert hits, f"{rule_id} not excluded; audit: {[(a.rule_id, a.status, a.reason) for a in res.audit]}"
        assert any(needle.lower() in a.reason.lower() for a in hits), f"{rule_id} reason lacks '{needle}': {hits[0].reason}"


def test_every_candidate_has_a_source_url():
    req = DutyRequest(hts="8504.40.95.40", origin="CN", entry_date="2026-12-14", value=Decimal("100"))
    res = resolve(req, BASE)
    for a in res.audit:
        if a.step in {"4-select", "5-knockout", "6-apply"}:
            assert a.source_url.startswith("https://"), a
