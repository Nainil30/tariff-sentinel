"""FX rates from the Frankfurter API (ECB reference rates, no key), cached in fixtures.

Rates are stored as units of foreign currency per 1 USD. The rate used for a date is the
latest published rate on or before that date (ECB does not publish on weekends/holidays).
"""

from __future__ import annotations

import json
from bisect import bisect_right
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from ..config import FIXTURES_DIR

FX_FILE = FIXTURES_DIR / "fx" / "usd_rates.json"
CURRENCIES = ["EUR", "GBP", "INR", "JPY", "SGD", "CNY", "CAD", "MXN", "BRL", "MYR", "THB"]
FRANKFURTER = "https://api.frankfurter.dev/v1"


class FxTable:
    def __init__(self, data: dict[str, dict[str, float]]):
        self.dates = sorted(data)
        self.data = data

    def per_usd(self, currency: str, on: date) -> Decimal:
        if currency == "USD":
            return Decimal("1")
        if not self.dates:
            raise LookupError("FX table is empty; run `ts refresh --fx`")
        i = bisect_right(self.dates, on.isoformat())
        candidates = self.dates[: i] if i else self.dates[:1]
        for d in reversed(candidates):
            v = self.data[d].get(currency)
            if v:
                return Decimal(str(v))
        raise LookupError(f"no FX rate for {currency} on or before {on}")

    def to_usd(self, amount: Decimal, currency: str, on: date) -> Decimal:
        return amount / self.per_usd(currency, on)


@lru_cache(maxsize=2)
def load_fx(path: str | None = None) -> FxTable:
    p = Path(path) if path else FX_FILE
    if not p.exists():
        return FxTable({})
    return FxTable(json.loads(p.read_text(encoding="utf-8")))


def fetch_fx(start: date, end: date, path: Path = FX_FILE, every_n_days: int = 7) -> int:
    """Download a time series and keep every Nth business day to keep the fixture small."""
    import httpx

    url = f"{FRANKFURTER}/{start.isoformat()}..{end.isoformat()}"
    resp = httpx.get(url, params={"base": "USD", "symbols": ",".join(CURRENCIES)}, timeout=60)
    resp.raise_for_status()
    rates = resp.json()["rates"]
    keys = sorted(rates)
    kept = {k: rates[k] for i, k in enumerate(keys) if i % every_n_days == 0 or k == keys[-1]}
    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    existing.update(kept)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(sorted(existing.items())), indent=0), encoding="utf-8")
    load_fx.cache_clear()
    return len(kept)
