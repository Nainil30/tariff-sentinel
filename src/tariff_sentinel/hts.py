"""HTS snapshot: MFN (column 1 general) rates and Chapter 99 headings.

Offline it reads the committed fixtures in data/fixtures/hts/. `ts hts sync` refreshes them from
the USITC REST API (no key) and records the revision in release.json.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from .config import FIXTURES_DIR
from .models import norm_hts

HTS_FIXTURES = FIXTURES_DIR / "hts"

_PCT = re.compile(r"^\s*(\d+(?:\.\d+)?)%\s*$")


def parse_general_rate(text: str) -> Decimal | None:
    """'Free' -> 0, '2.3%' -> 0.023. Returns None for compound or specific rates."""
    t = (text or "").strip()
    if not t:
        return None
    if t.lower() == "free":
        return Decimal("0")
    m = _PCT.match(t)
    if m:
        return Decimal(m.group(1)) / Decimal(100)
    return None


@dataclass(frozen=True)
class HtsLine:
    htsno: str
    code: str
    description: str
    general: str
    special: str
    indent: int


class HtsIndex:
    def __init__(self, lines: list[HtsLine], release: dict):
        self.lines = lines
        self.release = release
        self.by_code: dict[str, HtsLine] = {}
        for ln in lines:
            if ln.code and ln.code not in self.by_code:
                self.by_code[ln.code] = ln

    def mfn(self, hts: str) -> tuple[Decimal, HtsLine | None]:
        """Most specific line with a parsable general rate. Unknown codes return 0 and None."""
        h = norm_hts(hts)
        for n in (10, 8, 6, 4):
            ln = self.by_code.get(h[:n])
            if ln and ln.general:
                r = parse_general_rate(ln.general)
                if r is not None:
                    return r, ln
        return Decimal("0"), None

    def heading(self, ch99: str) -> HtsLine | None:
        return self.by_code.get(norm_hts(ch99))

    def describe(self, hts: str) -> str:
        h = norm_hts(hts)
        for n in (10, 8, 6, 4):
            ln = self.by_code.get(h[:n])
            if ln and ln.description:
                return ln.description
        return ""

    def to_records(self) -> list[dict]:
        rel = self.release.get("name", "")
        return [
            {
                "release": rel,
                "htsno": ln.htsno,
                "code": ln.code,
                "description": ln.description,
                "general": ln.general,
                "special": ln.special,
                "indent": ln.indent,
            }
            for ln in self.lines
        ]


def _read_lines(folder: Path) -> list[HtsLine]:
    out: list[HtsLine] = []
    for f in sorted(folder.glob("*.json")):
        if f.name == "release.json":
            continue
        for r in json.loads(f.read_text(encoding="utf-8")):
            htsno = r.get("htsno") or ""
            out.append(
                HtsLine(
                    htsno=htsno,
                    code=norm_hts(htsno),
                    description=(r.get("description") or "").strip(),
                    general=(r.get("general") or "").strip(),
                    special=(r.get("special") or "").strip(),
                    indent=int(r.get("indent") or 0),
                )
            )
    return out


@lru_cache(maxsize=4)
def load_hts(folder: str | None = None) -> HtsIndex:
    path = Path(folder) if folder else HTS_FIXTURES
    rel_file = path / "release.json"
    release = json.loads(rel_file.read_text(encoding="utf-8")) if rel_file.exists() else {}
    return HtsIndex(_read_lines(path), release)
