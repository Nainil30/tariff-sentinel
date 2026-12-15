"""Customs value on the destination's basis.

US and Canada: transaction value, roughly FOB (international freight and insurance excluded).
EU, UK, India and the other destinations here: CIF (cost + insurance + freight).
Values are converted to USD with the FX rate for the entry date.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from ..models import CENT, DutyRequest
from ..sources.fx import FxTable

US_CFG = {"basis": "FOB", "currency": "USD", "default_rate": 0.0}


def money(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Valuation:
    value_usd: Decimal
    value_local: Decimal
    local_currency: str
    fx_per_usd: Decimal
    basis: str
    note: str


def destination_cfg(foreign: dict, destination: str) -> dict:
    if destination == "US":
        return US_CFG
    return foreign.get("destinations", {}).get(destination, {"basis": "CIF", "currency": "USD", "default_rate": 0.0})


def customs_value(req: DutyRequest, foreign: dict, fx: FxTable) -> Valuation:
    cfg = destination_cfg(foreign, req.destination)
    goods_usd = req.value if req.currency == "USD" else fx.to_usd(req.value, req.currency, req.entry_date)
    basis = cfg.get("basis", "CIF")
    if basis == "CIF":
        value_usd = goods_usd + req.freight + req.insurance
        note = f"CIF = goods {money(goods_usd)} + freight {req.freight} + insurance {req.insurance} (USD)"
    else:
        value_usd = goods_usd
        note = "Transaction value (FOB basis): international freight and insurance excluded"
    if req.currency != "USD":
        note += f"; converted from {req.currency} at {fx.per_usd(req.currency, req.entry_date)} per USD"
    local = cfg.get("currency", "USD")
    rate = fx.per_usd(local, req.entry_date) if local != "USD" and fx.dates else Decimal("1")
    if local != "USD" and not fx.dates:
        local = "USD"
    value_usd = money(value_usd)
    return Valuation(value_usd, money(value_usd * rate), local, rate, basis, note)
