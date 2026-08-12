"""Spend ledger — per-day accumulated `claude -p` cost, JSON on disk.

Kept deliberately tiny: a `{ "YYYY-MM-DD": usd }` map under the gitignored
`.curia/` state dir. Only live runs record spend; dry-runs spend nothing.
"""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path


def _today() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")


def _read(path: Path) -> dict[str, float]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
        return {str(k): float(v) for k, v in data.items()}
    except (json.JSONDecodeError, ValueError, TypeError):
        return {}


def spent_today(path: Path, day: str | None = None) -> float:
    return _read(path).get(day or _today(), 0.0)


def record(path: Path, cost_usd: float, day: str | None = None) -> float:
    """Add cost to the day's total, persist, and return the new total."""
    day = day or _today()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = _read(path)
    data[day] = round(data.get(day, 0.0) + max(0.0, cost_usd), 6)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    return data[day]
