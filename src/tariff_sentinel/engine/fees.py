"""US entry fees: MPF (ad valorem with min/max per entry), HMF (ocean only), broker and bond.

Fees are computed per entry, then allocated per unit by `units_per_entry`.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from ..models import ZERO, AuditEntry, DutyRequest, Fees
from .valuation import money

USMCA_ORIGINS = {"MX", "CA"}


@dataclass
class FeeBreakdown:
    mpf: Decimal
    hmf: Decimal
    broker: Decimal
    bond: Decimal
    audit: list[AuditEntry]

    @property
    def total(self) -> Decimal:
        return self.mpf + self.hmf + self.broker + self.bond


def compute_fees(req: DutyRequest, customs_value_usd: Decimal, fees: Fees) -> FeeBreakdown:
    src = fees.source_urls[0] if fees.source_urls else ""
    audit: list[AuditEntry] = []
    if req.destination != "US" or not req.include_fees:
        return FeeBreakdown(ZERO, ZERO, ZERO, ZERO, audit)

    units = max(1, req.units_per_entry)
    entry_value = customs_value_usd * units

    if req.usmca_qualifies and req.origin in USMCA_ORIGINS and fees.mpf_usmca_exempt:
        mpf_entry = ZERO
        audit.append(AuditEntry(step="7-fees", rule_id="fee.mpf", status="excluded",
                                reason="MPF exempt: USMCA-originating goods", source_url=src))
    else:
        raw = entry_value * fees.mpf_rate
        mpf_entry = min(max(raw, fees.mpf_min), fees.mpf_max)
        why = "ad valorem"
        if raw < fees.mpf_min:
            why = f"raised to minimum {fees.mpf_min}"
        elif raw > fees.mpf_max:
            why = f"capped at maximum {fees.mpf_max}"
        audit.append(AuditEntry(step="7-fees", rule_id="fee.mpf", status="applied", rate=fees.mpf_rate,
                                amount=money(mpf_entry / units),
                                reason=f"MPF {fees.mpf_fiscal_year}: {why} on entry value {money(entry_value)}, {units} unit(s)/entry",
                                source_url=src))
    if req.mode == "ocean":
        hmf_entry = entry_value * fees.hmf_rate
        audit.append(AuditEntry(step="7-fees", rule_id="fee.hmf", status="applied", rate=fees.hmf_rate,
                                amount=money(hmf_entry / units), reason="HMF applies to ocean shipments",
                                source_url="https://www.cbp.gov/trade/basic-import-export/hmf"))
    else:
        hmf_entry = ZERO
        audit.append(AuditEntry(step="7-fees", rule_id="fee.hmf", status="excluded",
                                reason="HMF not charged: air shipment",
                                source_url="https://www.cbp.gov/trade/basic-import-export/hmf"))
    broker = fees.broker_fee_per_entry / units
    bond = fees.bond_per_entry / units
    audit.append(AuditEntry(step="7-fees", rule_id="fee.broker_bond", status="applied",
                            amount=money(broker + bond),
                            reason=f"ASSUMPTION: broker {fees.broker_fee_per_entry} + bond {fees.bond_per_entry} per entry",
                            source_url="https://github.com/Nainil30/tariff-sentinel/blob/main/rules/fees.yaml"))
    return FeeBreakdown(money(mpf_entry / units), money(hmf_entry / units), money(broker), money(bond), audit)
