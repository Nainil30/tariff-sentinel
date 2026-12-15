"""The resolver: one HTS line x origin x destination x date -> duty, with a full audit trail.

Steps (see docs/RULE_ENGINE.md):
 1. flow and lane (component-to-CM lines only see content-based rules)
 2. customs value on the destination basis, FX for the entry date
 3. base rate: MFN, or USMCA (Free) when the lane qualifies
 4. candidate rules by HTS prefix, origin, destination, status and date window; in-transit rules
 5. knock-outs: exemption lists, exclusions, USMCA, end use, supersedes
 6. apply in fixed order: content_based, additive, net_of (higher of), cap_total
 7. fees per entry, allocated per unit
 8. audit entry for every candidate rule, applied or excluded, with its source URL
"""

from __future__ import annotations

from decimal import Decimal

from ..hts import HtsIndex, load_hts
from ..models import ZERO, AuditEntry, DutyRequest, DutyResult, LayerAmount, RateType, Rule, RuleStatus, Verification
from ..rules_store import RuleSet, match_any
from ..sources.fx import FxTable, load_fx
from .fees import USMCA_ORIGINS, compute_fees
from .valuation import customs_value, destination_cfg, money

ACTIVE_STATUSES = {RuleStatus.in_force, RuleStatus.expired, RuleStatus.struck_down, RuleStatus.needs_verification}
APPLY_ORDER = [RateType.content_based, RateType.additive, RateType.net_of, RateType.cap_total]


def _src(rule: Rule) -> str:
    return rule.source_urls[0] if rule.source_urls else ""


def _base_rate(req: DutyRequest, rs: RuleSet, hts: HtsIndex) -> tuple[Decimal, str, str]:
    if req.destination == "US":
        if req.usmca_qualifies and req.origin in USMCA_ORIGINS:
            return ZERO, "USMCA preferential rate (Free, special program S/S+)", "https://hts.usitc.gov/"
        rate, line = hts.mfn(req.hts)
        if line is None:
            return rate, "MFN not found in HTS snapshot; assumed Free", "https://hts.usitc.gov/"
        rel = hts.release.get("description", "HTS snapshot")
        return rate, f"MFN column 1 general '{line.general}' ({line.htsno}, {rel})", f"https://hts.usitc.gov/search?query={line.htsno}"
    cfg = destination_cfg(rs.foreign, req.destination)
    for line in cfg.get("lines", []) or []:
        if req.hts.startswith(line["hts_prefix"]):
            ver = line.get("verification", "verified")
            return Decimal(str(line["rate"])), f"{req.destination} base duty for {line['hts_prefix']} ({ver})", (rs.foreign.get("source_urls") or [""])[0]
    return Decimal(str(cfg.get("default_rate", 0))), f"{req.destination} base duty (ITA: Free)", (rs.foreign.get("source_urls") or [""])[0]


def _candidate_reason(rule: Rule, req: DutyRequest) -> str | None:
    """Return a reason string if the rule is out on status/date/flow/attributes, else None."""
    if req.flow not in rule.flows and not (req.flow == "component" and rule.rate_type == RateType.content_based):
        return f"flow '{req.flow}' not covered"
    if req.flow == "component" and rule.rate_type != RateType.content_based:
        return "component shipped to CM: not a US entry (only content-based rules can apply)"
    if rule.status == RuleStatus.proposed:
        return "proposed, not in force (use a scenario to model it)"
    if rule.status not in ACTIVE_STATUSES:
        return f"status {rule.status.value}"
    if not rule.in_window(req.entry_date):
        lo = rule.effective_from.isoformat() if rule.effective_from else "-"
        hi = rule.effective_to.isoformat() if rule.effective_to else "open"
        return f"entry date {req.entry_date} outside window [{lo}, {hi})"
    missing = [a for a in rule.requires_attributes if a not in req.attributes]
    if missing:
        return f"product scope requires attribute(s) {missing} (e.g. note 39 advanced chips)"
    it = rule.in_transit_rule
    if it and req.loading_date and req.loading_date < it.loaded_before and req.entry_date < it.entered_before:
        return (f"in-transit exemption ({it.ch99_code}): loaded {req.loading_date} before {it.loaded_before} "
                f"and entered before {it.entered_before}")
    return None


def resolve(
    req: DutyRequest,
    rs: RuleSet,
    hts: HtsIndex | None = None,
    fx: FxTable | None = None,
) -> DutyResult:
    hts = hts or load_hts()
    fx = fx or load_fx()
    audit: list[AuditEntry] = []
    warnings: list[str] = []

    # 1. lane
    audit.append(AuditEntry(step="1-lane", rule_id="lane", status="info",
                            reason=f"{req.flow} | HTS {req.hts} | origin {req.origin} -> {req.destination} | "
                                   f"{req.mode} | entry {req.entry_date}"
                                   + (f" | loaded {req.loading_date}" if req.loading_date else "")
                                   + (" | USMCA-qualifying" if req.usmca_qualifies else "")))
    # 2. value
    val = customs_value(req, rs.foreign, fx)
    audit.append(AuditEntry(step="2-value", rule_id="valuation", status="info",
                            reason=f"{val.basis}: {val.note}; customs value USD {val.value_usd}"
                                   + (f" = {val.local_currency} {val.value_local}" if val.local_currency != "USD" else "")))
    # 3. base
    base_rate, base_note, base_src = _base_rate(req, rs, hts)
    if req.flow == "component":
        base_rate, base_note = ZERO, "component shipped to CM: no import duty modeled at the CM country"
    base_duty = money(val.value_usd * base_rate)
    audit.append(AuditEntry(step="3-base", rule_id="base", status="applied", rate=base_rate, amount=base_duty,
                            reason=base_note, source_url=base_src))

    # 4. candidates
    candidates = [r for r in rs.rules
                  if r.destination == req.destination and r.matches_hts(req.hts) and r.matches_country(req.origin)]
    live: list[Rule] = []
    for r in candidates:
        why = _candidate_reason(r, req)
        if why:
            audit.append(AuditEntry(step="4-select", rule_id=r.rule_id, ch99_codes=r.ch99_codes, status="excluded",
                                    reason=why, rate=r.rate, source_url=_src(r), verification=r.verification.value))
        else:
            live.append(r)

    # 5. knock-outs
    survivors: list[Rule] = []
    for r in live:
        why = None
        for list_id in r.exemption_lists:
            lst = rs.exemptions[list_id]
            if lst.covers(req.hts):
                code = f" ({lst.ch99_code})" if lst.ch99_code else ""
                why = f"exempt: {lst.name}{code}, list version {lst.version}"
                break
        if not why:
            for x in rs.exclusions:
                if (x.origin == req.origin and req.hts.startswith(x.hts) and match_any(r.rule_id, x.applies_to)
                        and x.effective_from <= req.entry_date < x.effective_to):
                    tag = " [ILLUSTRATIVE]" if x.illustrative else ""
                    why = f"product exclusion {x.exclusion_id}{tag} valid until {x.effective_to} (exclusive)"
                    break
        if not why and r.usmca_exempt and req.usmca_qualifies and req.origin in USMCA_ORIGINS:
            why = "USMCA-qualifying goods exempt"
        if not why and req.end_use and req.end_use in r.end_use_exemptions:
            why = f"end-use exemption: {req.end_use}"
        if why:
            audit.append(AuditEntry(step="5-knockout", rule_id=r.rule_id, ch99_codes=r.ch99_codes, status="excluded",
                                    reason=why, rate=r.rate, source_url=_src(r), verification=r.verification.value))
        else:
            survivors.append(r)

    superseded: dict[str, str] = {}
    for r in survivors:
        for other in survivors:
            if other is not r and match_any(other.rule_id, r.supersedes):
                superseded.setdefault(other.rule_id, r.rule_id)
    final_rules = []
    for r in survivors:
        if r.rule_id in superseded:
            audit.append(AuditEntry(step="5-knockout", rule_id=r.rule_id, ch99_codes=r.ch99_codes, status="excluded",
                                    reason=f"superseded by {superseded[r.rule_id]}", rate=r.rate,
                                    source_url=_src(r), verification=r.verification.value))
        else:
            final_rules.append(r)

    # 6. apply
    def standalone(r: Rule) -> Decimal:
        if r.rate_type == RateType.additive:
            return r.rate
        if r.rate_type == RateType.cap_total:
            return max(ZERO, (r.cap or ZERO) - base_rate)
        if r.rate_type == RateType.content_based:
            share = Decimal(str(req.metal_content.get(r.content_metal or "", 0)))
            return r.rate * share if share >= r.min_content_share else ZERO
        own = (r.cap - base_rate) if r.cap is not None else r.rate
        return max(ZERO, own)

    offset_pct = Decimal(str(rs.params.get("offset_credit_pct", 0) or 0))
    offset_actions = str(rs.params.get("offset_actions", "s232_semis_p2")).split(",")

    layers: list[LayerAmount] = []
    for rate_type in APPLY_ORDER:
        for r in [x for x in final_rules if x.rate_type == rate_type]:
            eff = standalone(r)
            reason = {
                RateType.additive: f"additive {r.rate:.2%}",
                RateType.cap_total: f"total capped at {(r.cap or ZERO):.2%} incl. base {base_rate:.2%}",
                RateType.content_based: f"{r.rate:.0%} x {r.content_metal} share {req.metal_content.get(r.content_metal or '', 0)} of value",
            }.get(rate_type, "")
            if rate_type == RateType.net_of:
                others = [x for x in final_rules if x is not r and match_any(x.rule_id, r.net_of)]
                other_rate = sum((standalone(x) for x in others), ZERO)
                own = eff
                eff = max(ZERO, own - other_rate)
                names = ", ".join(x.rule_id for x in others) or "none"
                reason = (f"net of {names}: pay the higher of {own:.2%} and {other_rate:.2%}; adds {eff:.2%}"
                          + (" (net of MFN)" if r.cap is not None else ""))
            amount = money(val.value_usd * eff)
            if r.action_id in offset_actions and offset_pct > 0:
                credit = money(amount * offset_pct)
                amount -= credit
                reason += f"; offset program credit {offset_pct:.0%} (-{credit})"
            layers.append(LayerAmount(rule_id=r.rule_id, action_id=r.action_id, authority=r.authority,
                                      rate_type=r.rate_type.value, effective_rate=eff, amount=amount, source_url=_src(r)))
            audit.append(AuditEntry(step="6-apply", rule_id=r.rule_id, ch99_codes=r.ch99_codes, status="applied",
                                    reason=reason, rate=eff, amount=amount, source_url=_src(r),
                                    verification=r.verification.value))
            if r.verification == Verification.needs_verification:
                warnings.append(f"{r.rule_id} is marked needs_verification")
            if r.status in {RuleStatus.struck_down, RuleStatus.expired}:
                warnings.append(f"{r.rule_id} is {r.status.value}: historical duty")

    overlay = sum((x.amount for x in layers), ZERO)
    duty_total = base_duty + overlay

    # 7. fees
    fb = compute_fees(req, val.value_usd, rs.fees)
    audit.extend(fb.audit)
    total = duty_total + fb.total
    eff_rate = (duty_total / val.value_usd) if val.value_usd else ZERO

    return DutyResult(
        request=req,
        customs_value_usd=val.value_usd,
        customs_value_local=val.value_local,
        local_currency=val.local_currency,
        fx_rate=val.fx_per_usd,
        valuation_basis=val.basis,
        base_rate=base_rate,
        base_rate_source=base_note,
        base_duty=base_duty,
        layers=layers,
        overlay_duty=overlay,
        duty_total=duty_total,
        mpf=fb.mpf,
        hmf=fb.hmf,
        broker=fb.broker,
        bond=fb.bond,
        fees_total=fb.total,
        total=total,
        effective_rate=eff_rate.quantize(Decimal("0.0001")),
        audit=audit,
        warnings=sorted(set(warnings)),
    )
