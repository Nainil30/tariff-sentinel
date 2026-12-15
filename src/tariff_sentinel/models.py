"""Pydantic models for rules, requests, results and the notice agent.

Money is Decimal (rounded to cents only at the end of each component).
Rates are Decimal fractions: 0.125 means 12.5%.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

ZERO = Decimal("0")
CENT = Decimal("0.01")


def norm_hts(code: str) -> str:
    """Digits only: '8517.62.00.20' -> '8517620020'."""
    return "".join(ch for ch in str(code) if ch.isdigit())


class RateType(StrEnum):
    additive = "additive"
    cap_total = "cap_total"
    net_of = "net_of"
    content_based = "content_based"


class RuleStatus(StrEnum):
    in_force = "in_force"
    proposed = "proposed"
    expired = "expired"
    struck_down = "struck_down"
    needs_verification = "needs_verification"


class Verification(StrEnum):
    verified = "verified"
    needs_verification = "needs_verification"


class InTransitRule(BaseModel):
    loaded_before: date
    entered_before: date
    ch99_code: str | None = None


class Rule(BaseModel):
    """One concrete tariff rule (a single variant of a tariff action)."""

    rule_id: str
    action_id: str
    name: str
    authority: str
    ch99_codes: list[str] = Field(default_factory=list)
    hts_scope: list[str] = Field(default_factory=lambda: ["*"])
    hts_exclude: list[str] = Field(default_factory=list)
    country_scope: list[str] = Field(default_factory=lambda: ["*"])
    country_exclude: list[str] = Field(default_factory=list)
    destination: str = "US"
    rate: Decimal = ZERO
    rate_type: RateType = RateType.additive
    cap: Decimal | None = None
    content_metal: str | None = None
    min_content_share: Decimal = ZERO
    net_of: list[str] = Field(default_factory=list)
    supersedes: list[str] = Field(default_factory=list)
    exemption_lists: list[str] = Field(default_factory=list)
    usmca_exempt: bool = False
    end_use_exemptions: list[str] = Field(default_factory=list)
    requires_attributes: list[str] = Field(default_factory=list)
    flows: list[str] = Field(default_factory=lambda: ["finished", "spare"])
    status: RuleStatus = RuleStatus.in_force
    verification: Verification = Verification.verified
    effective_from: date | None = None
    effective_to: date | None = None  # exclusive
    in_transit_rule: InTransitRule | None = None
    source_urls: list[str] = Field(default_factory=list)
    last_verified: date | None = None
    notes: str = ""

    @field_validator("hts_scope", "hts_exclude", mode="before")
    @classmethod
    def _norm_prefixes(cls, v: list[str]) -> list[str]:
        return [p if p == "*" else norm_hts(p) for p in (v or [])]

    @model_validator(mode="after")
    def _check(self) -> Rule:
        if not self.source_urls:
            raise ValueError(f"rule {self.rule_id}: source_urls is required")
        if self.last_verified is None:
            raise ValueError(f"rule {self.rule_id}: last_verified is required")
        if self.rate_type == RateType.cap_total and self.cap is None:
            raise ValueError(f"rule {self.rule_id}: cap_total needs cap")
        if self.rate_type == RateType.content_based and not self.content_metal:
            raise ValueError(f"rule {self.rule_id}: content_based needs content_metal")
        if self.rate_type == RateType.net_of and not self.net_of:
            raise ValueError(f"rule {self.rule_id}: net_of needs a net_of list")
        if self.rate < 0:
            raise ValueError(f"rule {self.rule_id}: negative rate")
        return self

    def matches_hts(self, hts: str) -> bool:
        h = norm_hts(hts)
        if any(h.startswith(p) for p in self.hts_exclude):
            return False
        return any(p == "*" or h.startswith(p) for p in self.hts_scope)

    def matches_country(self, origin: str) -> bool:
        if origin in self.country_exclude:
            return False
        return "*" in self.country_scope or origin in self.country_scope

    def in_window(self, d: date) -> bool:
        if self.effective_from and d < self.effective_from:
            return False
        return not (self.effective_to and d >= self.effective_to)


class ExemptionList(BaseModel):
    list_id: str
    name: str
    ch99_code: str | None = None
    status: RuleStatus = RuleStatus.in_force
    verification: Verification = Verification.verified
    version: str
    hts_prefixes: list[str]
    hts_prefix_exceptions: list[str] = Field(default_factory=list)
    item_verification: dict[str, Verification] = Field(default_factory=dict)
    source_urls: list[str]
    last_verified: date
    history: list[dict] = Field(default_factory=list)
    notes: str = ""

    @field_validator("hts_prefixes", "hts_prefix_exceptions", mode="before")
    @classmethod
    def _norm(cls, v: list[str]) -> list[str]:
        return [norm_hts(p) for p in (v or [])]

    def covers(self, hts: str) -> bool:
        h = norm_hts(hts)
        if any(h.startswith(p) for p in self.hts_prefix_exceptions):
            return False
        return any(h.startswith(p) for p in self.hts_prefixes)


class Exclusion(BaseModel):
    exclusion_id: str
    hts: str
    description: str
    origin: str = "CN"
    applies_to: list[str]
    effective_from: date
    effective_to: date  # exclusive
    illustrative: bool = False
    verification: Verification = Verification.verified
    source_urls: list[str]
    last_verified: date

    @field_validator("hts", mode="before")
    @classmethod
    def _n(cls, v: str) -> str:
        return norm_hts(v)


class Fees(BaseModel):
    mpf_rate: Decimal
    mpf_min: Decimal
    mpf_max: Decimal
    mpf_fiscal_year: str
    mpf_usmca_exempt: bool = True
    hmf_rate: Decimal
    broker_fee_per_entry: Decimal
    bond_per_entry: Decimal
    units_per_entry: dict[str, int]
    source_urls: list[str]
    last_verified: date
    history: list[dict] = Field(default_factory=list)


class Scenario(BaseModel):
    scenario_id: str
    title: str
    description: str
    effective_date: date | None = None
    activate_rules: list[str] = Field(default_factory=list)
    deactivate_rules: list[str] = Field(default_factory=list)
    rule_overrides: dict[str, dict] = Field(default_factory=dict)
    exemption_overrides: dict[str, dict] = Field(default_factory=dict)
    expire_exclusions_on: date | None = None
    lane_overrides: dict[str, dict] = Field(default_factory=dict)
    extra_rules: list[dict] = Field(default_factory=list)
    params: dict[str, float | str | bool] = Field(default_factory=dict)
    refund_mode: bool = False
    assumptions: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- requests / results


class DutyRequest(BaseModel):
    hts: str
    origin: str
    destination: str = "US"
    entry_date: date
    loading_date: date | None = None
    value: Decimal  # transaction value (FOB) in `currency`, per unit
    currency: str = "USD"
    freight: Decimal = ZERO  # per unit, USD
    insurance: Decimal = ZERO  # per unit, USD
    mode: Literal["air", "ocean"] = "air"
    flow: Literal["finished", "component", "spare"] = "finished"
    usmca_qualifies: bool = False
    end_use: str | None = None
    metal_content: dict[str, Decimal] = Field(default_factory=dict)  # metal -> share of value
    attributes: list[str] = Field(default_factory=list)
    units_per_entry: int = 1
    include_fees: bool = True
    label: str = ""

    @field_validator("hts", mode="before")
    @classmethod
    def _n(cls, v: str) -> str:
        return norm_hts(v)


class AuditEntry(BaseModel):
    step: str
    rule_id: str
    ch99_codes: list[str] = Field(default_factory=list)
    status: Literal["applied", "excluded", "info"]
    reason: str
    rate: Decimal | None = None
    amount: Decimal = ZERO
    source_url: str = ""
    verification: str = "verified"


class LayerAmount(BaseModel):
    rule_id: str
    action_id: str
    authority: str
    rate_type: str
    effective_rate: Decimal
    amount: Decimal
    source_url: str


class DutyResult(BaseModel):
    request: DutyRequest
    customs_value_usd: Decimal
    customs_value_local: Decimal
    local_currency: str
    fx_rate: Decimal
    valuation_basis: str
    base_rate: Decimal
    base_rate_source: str
    base_duty: Decimal
    layers: list[LayerAmount]
    overlay_duty: Decimal
    duty_total: Decimal
    mpf: Decimal = ZERO
    hmf: Decimal = ZERO
    broker: Decimal = ZERO
    bond: Decimal = ZERO
    fees_total: Decimal = ZERO
    total: Decimal
    effective_rate: Decimal
    audit: list[AuditEntry]
    warnings: list[str] = Field(default_factory=list)

    def layer(self, action_prefix: str) -> Decimal:
        return sum((x.amount for x in self.layers if x.rule_id.startswith(action_prefix)), ZERO)


# --------------------------------------------------------------------------- notice agent


class ExtractedNotice(BaseModel):
    """Strict schema every extraction provider must return."""

    authority: Literal[
        "section_301", "section_232", "ieepa", "section_122", "hts_technical", "other"
    ]
    action_type: Literal[
        "proposed",
        "final",
        "extension",
        "suspension",
        "investigation",
        "correction",
        "continuation",
        "termination",
        "other",
    ]
    countries: list[str] = Field(default_factory=list)
    hts_prefixes: list[str] = Field(default_factory=list)
    rates: list[Decimal] = Field(default_factory=list)
    rate_type: Literal["additive", "cap_total", "net_of", "content_based", "unknown"] = "unknown"
    status: Literal["in_force", "proposed", "expired", "struck_down", "unknown"] = "unknown"
    effective_date: date | None = None
    in_transit_clause: bool = False
    exemption_list_changes: list[str] = Field(default_factory=list)
    source_url: str
    document_number: str = ""
    title: str = ""
    provider: str = "none"


class RuleDiff(BaseModel):
    diff_id: str
    created: date
    notice: ExtractedNotice
    proposed_yaml: str
    target_file: str
    impact_usd: dict[str, float] = Field(default_factory=dict)
    status: Literal["pending", "approved", "rejected"] = "pending"
    reviewer: str = ""
    review_note: str = ""
