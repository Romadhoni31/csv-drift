from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Mapping

SEVERITY_RANK = {"OK": 0, "WARN": 1, "FAIL": 2}


@dataclass
class Finding:
    column: str
    rule: str
    severity: str
    value: float | str | None
    threshold: float | str | None
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "column": self.column,
            "rule": self.rule,
            "severity": self.severity,
            "value": self.value,
            "threshold": self.threshold,
            "message": self.message,
            "details": self.details,
        }


@dataclass
class DriftThresholds:
    row_count_warn_pct: float = 0.30
    row_count_fail_pct: float = 0.70
    null_rate_delta_warn: float = 0.10
    null_rate_delta_fail: float = 0.25
    z_score_warn: float = 2.5
    z_score_fail: float = 4.0
    tail_breach_warn: float = 0.05
    psi_warn: float = 0.10
    psi_fail: float = 0.25
    unseen_ratio_warn: float = 0.05
    fail_on_warn: bool = False


def compute_psi(base_dist: Mapping[str, float], curr_dist: Mapping[str, float], eps: float = 1e-4) -> tuple[float, float]:
    keys = set(base_dist.keys()) | set(curr_dist.keys())
    if not keys:
        return 0.0, 0.0
    psi = 0.0
    unseen_mass = 0.0
    for k in keys:
        p_base = max(base_dist.get(k, 0.0), eps)
        p_curr = max(curr_dist.get(k, 0.0), eps)
        psi += (p_curr - p_base) * math.log(p_curr / p_base)
        if k not in base_dist and curr_dist.get(k, 0.0) > 0:
            unseen_mass += curr_dist[k]
    return round(psi, 6), round(min(1.0, unseen_mass), 6)


def _tail_breach_ratio(base_reservoir: list[float], curr_reservoir: list[float]) -> float | None:
    if len(base_reservoir) < 20 or not curr_reservoir:
        return None
    s = sorted(base_reservoir)
    q01 = s[max(0, int(0.01 * (len(s) - 1)))]
    q99 = s[min(len(s) - 1, int(0.99 * (len(s) - 1)))]
    outside = sum(1 for x in curr_reservoir if x < q01 or x > q99)
    return round(outside / len(curr_reservoir), 6)


def evaluate_drift(
    baseline: Mapping[str, Any],
    current: Mapping[str, Any],
    thresholds: DriftThresholds | None = None,
    column_rules: Mapping[str, Mapping[str, Any]] | None = None,
    key_dup_check: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    th = thresholds or DriftThresholds()
    col_rules = column_rules or {}
    findings: list[Finding] = []

    base_rows = int(baseline.get("row_count", 0))
    curr_rows = int(current.get("row_count", 0))
    base_cols = list(baseline.get("columns", []))
    curr_cols = list(current.get("columns", []))

    missing_cols = [c for c in base_cols if c not in curr_cols]
    added_cols = [c for c in curr_cols if c not in base_cols]

    for col in missing_cols:
        sev = "WARN" if col_rules.get(col, {}).get("optional", False) else "FAIL"
        findings.append(Finding(col, "schema_missing", sev, "missing", "present", f"Kolom '{col}' hilang."))

    for col in added_cols:
        findings.append(Finding(col, "schema_added", "WARN", "present", "baseline", f"Kolom baru '{col}' terdeteksi."))

    if curr_rows == 0:
        findings.append(Finding("__dataset__", "row_count_empty", "FAIL", 0, ">0", "Dataset kosong (0 baris)."))
    elif base_rows > 0:
        delta_pct = abs(curr_rows - base_rows) / base_rows
        if delta_pct >= th.row_count_fail_pct:
            sev = "FAIL"
        elif delta_pct >= th.row_count_warn_pct:
            sev = "WARN"
        else:
            sev = "OK"
        if sev != "OK":
            findings.append(
                Finding("__dataset__", "row_count_shift", sev, round(delta_pct, 4), th.row_count_warn_pct, f"Perubahan baris {delta_pct:.2%}.")
            )

    if key_dup_check and key_dup_check.get("checked") and key_dup_check.get("duplicate_rows", 0) > 0:
        cols_label = "+".join(key_dup_check.get("key_columns", []))
        findings.append(
            Finding(
                cols_label,
                "key_duplicate_exact",
                "FAIL",
                key_dup_check["dup_rate"],
                0.0,
                f"Ditemukan {key_dup_check['duplicate_rows']} baris duplikat pada kunci '{cols_label}'.",
                dict(key_dup_check),
            )
        )

    base_profiles = baseline.get("profiles", {})
    curr_profiles = current.get("profiles", {})

    for col in [c for c in base_cols if c in curr_cols]:
        bp = base_profiles.get(col, {})
        cp = curr_profiles.get(col, {})
        cfg = col_rules.get(col, {})

        b_type = bp.get("inferred_type")
        c_type = cp.get("inferred_type")
        if b_type and c_type and b_type != c_type and "null" not in (b_type, c_type):
            findings.append(Finding(col, "type_change", "FAIL", c_type, b_type, f"Tipe berubah {b_type} -> {c_type}."))

        null_delta = float(cp.get("null_rate", 0.0)) - float(bp.get("null_rate", 0.0))
        if null_delta >= th.null_rate_delta_fail:
            findings.append(Finding(col, "null_delta", "FAIL", round(null_delta, 4), th.null_rate_delta_fail, f"Null +{null_delta:.2%}."))
        elif null_delta >= th.null_rate_delta_warn:
            findings.append(Finding(col, "null_delta", "WARN", round(null_delta, 4), th.null_rate_delta_warn, f"Null +{null_delta:.2%}."))

        b_num = bp.get("numeric", {})
        c_num = cp.get("numeric", {})
        if b_num.get("count", 0) >= 2 and c_num.get("count", 0) >= 1:
            b_mean = float(b_num["mean"])
            b_std = max(float(b_num.get("std") or 0.0), 1e-6)
            c_mean = float(c_num["mean"])
            z_score = abs(c_mean - b_mean) / b_std
            if z_score >= th.z_score_fail:
                findings.append(Finding(col, "numeric_shift", "FAIL", round(z_score, 4), th.z_score_fail, f"Z-score {z_score:.2f}."))
            elif z_score >= th.z_score_warn:
                findings.append(Finding(col, "numeric_shift", "WARN", round(z_score, 4), th.z_score_warn, f"Z-score {z_score:.2f}."))

            tail = _tail_breach_ratio(b_num.get("reservoir", []), c_num.get("reservoir", []))
            if tail is not None and tail >= th.tail_breach_warn:
                findings.append(Finding(col, "tail_breach", "WARN", tail, th.tail_breach_warn, f"Tail breach {tail:.2%}."))

            if "min" in cfg and c_num.get("min") is not None and float(c_num["min"]) < float(cfg["min"]):
                findings.append(Finding(col, "range_min", "FAIL", c_num["min"], cfg["min"], "Nilai di bawah batas minimum."))

        b_cat = bp.get("top_categories", {})
        c_cat = cp.get("top_categories", {})
        if b_cat and c_cat and b_type == "string" and cfg.get("role") != "key":
            psi, unseen = compute_psi(b_cat, c_cat)
            allowed_unseen = float(cfg.get("allow_unseen_ratio", th.unseen_ratio_warn))
            if psi >= th.psi_fail:
                findings.append(Finding(col, "categorical_psi", "FAIL", psi, th.psi_fail, f"PSI {psi:.3f}.", {"unseen_ratio": unseen}))
            elif psi >= th.psi_warn or unseen > allowed_unseen:
                findings.append(Finding(col, "categorical_psi", "WARN", psi, th.psi_warn, f"PSI {psi:.3f} (unseen {unseen:.2%}).", {"unseen_ratio": unseen}))

    max_rank = max((SEVERITY_RANK[f.severity] for f in findings), default=0)
    if max_rank == 2:
        status, exit_code = "FAIL", 2
    elif max_rank == 1:
        status, exit_code = ("FAIL", 2) if th.fail_on_warn else ("WARN", 1)
    else:
        status, exit_code = "OK", 0

    return {
        "status": status,
        "exit_code": exit_code,
        "summary": {
            "rows_baseline": base_rows,
            "rows_current": curr_rows,
            "rows_delta_pct": round((curr_rows - base_rows) / max(1, base_rows), 6),
            "columns_missing": missing_cols,
            "columns_added": added_cols,
            "findings_count": len(findings),
        },
        "findings": [f.to_dict() for f in findings],
    }
