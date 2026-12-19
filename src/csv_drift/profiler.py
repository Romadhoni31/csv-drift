from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import math
import random
from typing import Any, Iterable, Mapping

NULL_TOKENS = {"", "na", "n/a", "null", "none", "nan", "-"}


def _parse_number(raw: str) -> tuple[str, float | None]:
    cleaned = raw.strip()
    if not cleaned:
        return "null", None
    try:
        if cleaned.isdigit() or (cleaned.startswith(("+", "-")) and cleaned[1:].isdigit()):
            return "int", float(int(cleaned))
        val = float(cleaned)
        if math.isfinite(val):
            return "float", val
    except ValueError:
        pass
    return "string", None


@dataclass
class NumericStats:
    count: int = 0
    mean: float = 0.0
    m2: float = 0.0
    min_val: float | None = None
    max_val: float | None = None
    reservoir: list[float] = field(default_factory=list)
    cap: int = 2048
    _seen: int = 0

    def update(self, value: float, rng: random.Random) -> None:
        self.count += 1
        delta = value - self.mean
        self.mean += delta / self.count
        delta2 = value - self.mean
        self.m2 += delta * delta2

        self.min_val = value if self.min_val is None else min(self.min_val, value)
        self.max_val = value if self.max_val is None else max(self.max_val, value)

        self._seen += 1
        if len(self.reservoir) < self.cap:
            self.reservoir.append(value)
        else:
            j = rng.randrange(self._seen)
            if j < self.cap:
                self.reservoir[j] = value

    @property
    def std(self) -> float:
        if self.count < 2:
            return 0.0
        return math.sqrt(max(0.0, self.m2 / (self.count - 1)))

    def quantiles(self, probs: tuple[float, ...] = (0.01, 0.25, 0.5, 0.75, 0.99)) -> dict[str, float | None]:
        if not self.reservoir:
            return {f"q{int(p * 100):02d}": None for p in probs}
        s = sorted(self.reservoir)
        n = len(s)
        return {f"q{int(p * 100):02d}": s[min(n - 1, max(0, int(p * (n - 1))))] for p in probs}


@dataclass
class ColumnProfile:
    name: str
    total_rows: int = 0
    null_count: int = 0
    type_counts: Counter[str] = field(default_factory=Counter)
    categories: Counter[str] = field(default_factory=Counter)
    distinct_capped: set[str] = field(default_factory=set)
    distinct_overflow: bool = False
    numeric: NumericStats = field(default_factory=NumericStats)
    max_categories: int = 50
    max_distinct_track: int = 50_000

    def update(self, raw: Any, rng: random.Random) -> None:
        self.total_rows += 1
        text = "" if raw is None else str(raw).strip()
        if text.lower() in NULL_TOKENS:
            self.null_count += 1
            self.type_counts["null"] += 1
            return

        if not self.distinct_overflow:
            if len(self.distinct_capped) < self.max_distinct_track:
                self.distinct_capped.add(text)
            elif text not in self.distinct_capped:
                self.distinct_overflow = True

        kind, num = _parse_number(text)
        self.type_counts[kind] += 1

        if num is not None:
            self.numeric.update(num, rng)

        if kind == "string" or len(self.categories) < self.max_categories:
            self.categories[text] += 1
            if len(self.categories) > self.max_categories:
                for key, _ in self.categories.most_common()[self.max_categories :]:
                    del self.categories[key]

    @property
    def inferred_type(self) -> str:
        non_null = {k: v for k, v in self.type_counts.items() if k != "null"}
        if not non_null:
            return "null"
        if "string" in non_null and non_null["string"] / max(1, sum(non_null.values())) > 0.2:
            return "string"
        if "float" in non_null:
            return "float"
        if "int" in non_null:
            return "int"
        return "string"

    def to_dict(self) -> dict[str, Any]:
        non_null_total = max(1, self.total_rows - self.null_count)
        cat_dist = {
            k: round(v / non_null_total, 6)
            for k, v in self.categories.most_common(self.max_categories)
        }
        return {
            "name": self.name,
            "inferred_type": self.inferred_type,
            "total_rows": self.total_rows,
            "null_count": self.null_count,
            "null_rate": round(self.null_count / max(1, self.total_rows), 6),
            "unique_est": len(self.distinct_capped),
            "unique_overflow": self.distinct_overflow,
            "type_counts": dict(self.type_counts),
            "numeric": {
                "count": self.numeric.count,
                "mean": round(self.numeric.mean, 6) if self.numeric.count else None,
                "std": round(self.numeric.std, 6) if self.numeric.count else None,
                "min": self.numeric.min_val,
                "max": self.numeric.max_val,
                "quantiles": self.numeric.quantiles(),
                "reservoir": [round(x, 6) for x in self.numeric.reservoir],
            },
            "top_categories": cat_dist,
        }


@dataclass
class DatasetProfile:
    row_count: int = 0
    columns: list[str] = field(default_factory=list)
    profiles: dict[str, ColumnProfile] = field(default_factory=dict)
    seed: int = 42
    _rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def ensure_columns(self, fieldnames: Iterable[str]) -> None:
        if not self.columns:
            self.columns = list(fieldnames)
        for col in fieldnames:
            if col not in self.profiles:
                self.profiles[col] = ColumnProfile(name=col)
                if col not in self.columns:
                    self.columns.append(col)

    def consume_rows(
        self,
        rows: Iterable[Mapping[str, Any]],
        sample_reservoir: int = 2048,
        max_categories: int = 50,
    ) -> None:
        for row in rows:
            if not self.columns:
                self.ensure_columns(row.keys())
            self.row_count += 1
            for col in self.columns:
                prof = self.profiles[col]
                prof.numeric.cap = sample_reservoir
                prof.max_categories = max_categories
                prof.update(row.get(col), self._rng)

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "row_count": self.row_count,
            "columns": self.columns,
            "profiles": {col: self.profiles[col].to_dict() for col in self.columns},
        }
