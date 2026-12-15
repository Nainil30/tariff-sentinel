"""Load, validate and version the YAML rule store (rules/).

A tariff *action* YAML holds shared fields plus `variants`; each variant becomes one concrete
`Rule` with id `<action_id>.<variant_id>`. Scenarios are applied to a copy of the rule set and
never write back to disk. Only the review gate (agent/review.py) writes new rule files.
"""

from __future__ import annotations

import copy
import fnmatch
import hashlib
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

import yaml

from .config import RULES_DIR
from .models import (
    Exclusion,
    ExemptionList,
    Fees,
    Rule,
    RuleStatus,
    Scenario,
    Verification,
)

ACTION_ONLY_KEYS = {"variants", "action_id"}


@dataclass
class RuleSet:
    rules: list[Rule]
    exemptions: dict[str, ExemptionList]
    exclusions: list[Exclusion]
    fees: Fees
    foreign: dict
    scenarios: dict[str, Scenario]
    version: str = ""
    scenario_id: str = "baseline"
    params: dict = field(default_factory=dict)

    def rule(self, rule_id: str) -> Rule:
        for r in self.rules:
            if r.rule_id == rule_id:
                return r
        raise KeyError(rule_id)

    def needs_verification(self) -> list[dict]:
        out: list[dict] = []
        for r in self.rules:
            if r.verification == Verification.needs_verification or r.status == RuleStatus.needs_verification:
                out.append({"kind": "rule", "id": r.rule_id, "status": r.status.value, "notes": r.notes[:160]})
        for e in self.exemptions.values():
            if e.verification == Verification.needs_verification:
                out.append({"kind": "exemption_list", "id": e.list_id, "status": e.status.value, "notes": e.notes[:160]})
            for item, v in e.item_verification.items():
                if v == Verification.needs_verification:
                    out.append({"kind": "exemption_item", "id": f"{e.list_id}:{item}", "status": e.status.value, "notes": "list membership unconfirmed"})
        for x in self.exclusions:
            if x.verification == Verification.needs_verification:
                out.append({"kind": "exclusion", "id": x.exclusion_id, "status": "illustrative" if x.illustrative else "in_force", "notes": x.description})
        for dest, cfg in self.foreign.get("destinations", {}).items():
            for line in cfg.get("lines", []) or []:
                if line.get("verification") == "needs_verification":
                    out.append({"kind": "foreign_mfn", "id": f"{dest}:{line['hts_prefix']}", "status": "in_force", "notes": line.get("note", "")})
        for h in self.fees.history:
            if h.get("verification") == "needs_verification":
                out.append({"kind": "fee_history", "id": f"MPF {h.get('fiscal_year')}", "status": "historical", "notes": "prior-year MPF limits"})
        return out


def match_any(rule_id: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(rule_id, p) for p in patterns)


def flatten_action(doc: dict, source_file: str = "") -> list[Rule]:
    action_id = doc["action_id"]
    base = {k: v for k, v in doc.items() if k not in ACTION_ONLY_KEYS}
    variants = doc.get("variants") or [{"id": "main"}]
    rules = []
    for v in variants:
        merged = copy.deepcopy(base)
        vv = {k: val for k, val in v.items() if k != "id"}
        merged.update(vv)
        merged["rule_id"] = f"{action_id}.{v['id']}"
        merged["action_id"] = action_id
        if base.get("verification") == "needs_verification":
            merged["verification"] = "needs_verification"
        try:
            rules.append(Rule.model_validate(merged))
        except Exception as exc:  # re-raise with file context
            raise ValueError(f"{source_file}: {merged['rule_id']}: {exc}") from exc
    return rules


def _yaml_docs(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return [d for d in yaml.safe_load_all(fh) if d]


def load_ruleset(rules_dir: Path | None = None) -> RuleSet:
    rules_dir = Path(rules_dir or RULES_DIR)
    rules: list[Rule] = []
    hasher = hashlib.sha256()
    for f in sorted((rules_dir / "layers").glob("*.yaml")):
        hasher.update(f.read_bytes())
        for doc in _yaml_docs(f):
            rules.extend(flatten_action(doc, f.name))
    ids = [r.rule_id for r in rules]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate rule ids: {sorted(dupes)}")

    exemptions = {}
    for f in sorted((rules_dir / "exemptions").glob("*.yaml")):
        hasher.update(f.read_bytes())
        e = ExemptionList.model_validate(_yaml_docs(f)[0])
        exemptions[e.list_id] = e

    exclusions = []
    for f in sorted((rules_dir / "exclusions").glob("*.yaml")):
        hasher.update(f.read_bytes())
        for doc in _yaml_docs(f):
            exclusions.extend(Exclusion.model_validate(x) for x in doc.get("exclusions", []))

    fees_path = rules_dir / "fees.yaml"
    hasher.update(fees_path.read_bytes())
    fees = Fees.model_validate(_yaml_docs(fees_path)[0])
    foreign = _yaml_docs(rules_dir / "foreign_mfn.yaml")[0]

    scenarios = {}
    for f in sorted((rules_dir / "scenarios").glob("*.yaml")):
        s = Scenario.model_validate(_yaml_docs(f)[0])
        scenarios[s.scenario_id] = s

    rs = RuleSet(rules, exemptions, exclusions, fees, foreign, scenarios, version=hasher.hexdigest()[:12])
    errors = validate_ruleset(rs)
    if errors:
        raise ValueError("rule store invalid:\n  " + "\n  ".join(errors))
    return rs


def validate_ruleset(rs: RuleSet) -> list[str]:
    errors = []
    all_ids = [r.rule_id for r in rs.rules]
    for r in rs.rules:
        for lst in r.exemption_lists:
            if lst not in rs.exemptions:
                errors.append(f"{r.rule_id}: unknown exemption list '{lst}'")
        for pat in r.supersedes + r.net_of:
            if not any(fnmatch.fnmatchcase(i, pat) for i in all_ids):
                errors.append(f"{r.rule_id}: pattern '{pat}' matches no rule")
        for url in r.source_urls:
            if not url.startswith("https://"):
                errors.append(f"{r.rule_id}: source_url must be https: {url}")
    for x in rs.exclusions:
        for pat in x.applies_to:
            if not any(fnmatch.fnmatchcase(i, pat) for i in all_ids):
                errors.append(f"{x.exclusion_id}: applies_to '{pat}' matches no rule")
    for s in rs.scenarios.values():
        for pat in s.activate_rules + s.deactivate_rules + list(s.rule_overrides):
            if not any(fnmatch.fnmatchcase(i, pat) for i in all_ids):
                errors.append(f"scenario {s.scenario_id}: '{pat}' matches no rule")
        for lst in s.exemption_overrides:
            if lst not in rs.exemptions:
                errors.append(f"scenario {s.scenario_id}: unknown exemption list '{lst}'")
    return errors


def apply_scenario(rs: RuleSet, scenario: Scenario | str, immediate: bool = False) -> RuleSet:
    """Return a copy of the rule set with a scenario's overrides applied. Never touches disk.

    immediate=True makes every scenario change effective on any evaluation date. The exposure
    roll-up uses this and pro-rates each quarter by the share of days on/after the scenario's
    effective_date, so the baseline stays frozen at the run date.
    """
    if isinstance(scenario, str):
        scenario = rs.scenarios[scenario]
    new = copy.deepcopy(rs)
    new.scenario_id = scenario.scenario_id
    new.params = dict(scenario.params)
    eff = scenario.effective_date

    for doc in scenario.extra_rules:
        for r in flatten_action(doc, f"scenario:{scenario.scenario_id}"):
            new.rules.append(r)
            scenario.activate_rules = list({*scenario.activate_rules, r.rule_id})

    updated = []
    for r in new.rules:
        data = r.model_dump()
        if match_any(r.rule_id, scenario.activate_rules):
            data["status"] = RuleStatus.in_force
            if immediate:
                data["effective_from"] = None
                data["effective_to"] = None
            elif data.get("effective_from") is None and eff:
                data["effective_from"] = eff
        if match_any(r.rule_id, scenario.deactivate_rules):
            data["status"] = RuleStatus.expired
            data["effective_to"] = date.min if immediate else (eff or date.min)
        for pat, ov in scenario.rule_overrides.items():
            if fnmatch.fnmatchcase(r.rule_id, pat):
                for k, v in ov.items():
                    data[k] = Decimal(str(v)) if k in {"rate", "cap"} else v
        updated.append(Rule.model_validate(data))
    new.rules = updated

    for list_id, ov in scenario.exemption_overrides.items():
        e = new.exemptions[list_id]
        remove = {p for p in ov.get("remove_prefixes", [])}
        add = list(ov.get("add_prefixes", []))
        e.hts_prefixes = [p for p in e.hts_prefixes if p not in remove] + add
        e.version = f"{e.version}+{scenario.scenario_id}"

    if scenario.expire_exclusions_on:
        cutoff = date.min if immediate else scenario.expire_exclusions_on
        for x in new.exclusions:
            if x.effective_to > cutoff:
                x.effective_to = cutoff
    return new
