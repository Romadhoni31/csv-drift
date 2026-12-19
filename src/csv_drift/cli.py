from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
import sys
from typing import Any

from .profiler import DatasetProfile
from .reader import check_key_duplicates_sqlite, iter_csv_rows
from .rules import DriftThresholds, evaluate_drift


def _load_config(path: str | None) -> dict[str, Any]:
    if not path or not os.path.exists(path):
        return {}
    try:
        import tomllib  # Python 3.11+
        with open(path, "rb") as f:
            return tomllib.load(f)
    except Exception:
        return {}


def _build_thresholds(cfg: dict[str, Any], fail_on_warn: bool) -> DriftThresholds:
    gen = cfg.get("general", {})
    th = cfg.get("thresholds", {})
    return DriftThresholds(
        row_count_warn_pct=float(th.get("row_count_warn_pct", 0.30)),
        row_count_fail_pct=float(th.get("row_count_fail_pct", 0.70)),
        null_rate_delta_warn=float(th.get("null_rate_delta_warn", 0.10)),
        null_rate_delta_fail=float(th.get("null_rate_delta_fail", 0.25)),
        z_score_warn=float(th.get("z_score_warn", 2.5)),
        z_score_fail=float(th.get("z_score_fail", 4.0)),
        tail_breach_warn=float(th.get("tail_breach_warn", 0.05)),
        psi_warn=float(th.get("psi_warn", 0.10)),
        psi_fail=float(th.get("psi_fail", 0.25)),
        unseen_ratio_warn=float(th.get("unseen_ratio_warn", 0.05)),
        fail_on_warn=bool(fail_on_warn or gen.get("fail_on_warn", False)),
    )


def _profile_file(path: str, cfg: dict[str, Any], delimiter: str | None, locale: str) -> dict[str, Any]:
    gen = cfg.get("general", {})
    cols, rows = iter_csv_rows(path, delimiter=delimiter, number_locale=locale)
    prof = DatasetProfile()
    prof.ensure_columns(cols)
    prof.consume_rows(
        rows,
        sample_reservoir=int(gen.get("sample_reservoir", 2048)),
        max_categories=int(gen.get("max_categories", 50)),
    )
    snap = prof.to_snapshot()
    snap["source_file"] = os.path.basename(path)
    snap["created_at"] = datetime.now(timezone.utc).isoformat()
    return snap


def _render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"# CSV Drift Report: {report['file']}",
        f"- **Baseline:** `{report['baseline']}`",
        f"- **Status:** `{report['status']}` (exit_code={report['exit_code']})",
        f"- **Rows:** {s['rows_current']} (baseline: {s['rows_baseline']}, delta: {s['rows_delta_pct']:+.2%})",
        "",
        "| Column | Rule | Severity | Value | Threshold | Message |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for f in report["findings"]:
        lines.append(f"| `{f['column']}` | `{f['rule']}` | {f['severity']} | {f['value']} | {f['threshold']} | {f['message']} |")
    if not report["findings"]:
        lines.append("| - | - | OK | - | - | Tidak ada drift terdeteksi. |")
    return "\n".join(lines) + "\n"


def cmd_snap(args: argparse.Namespace) -> int:
    cfg = _load_config(args.config)
    snap = _profile_file(args.csv_path, cfg, args.delimiter, args.locale)
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=2)
    print(f"Baseline saved: {args.output} ({snap['row_count']} rows, {len(snap['columns'])} cols)")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    cfg = _load_config(args.config)
    with open(args.baseline, "r", encoding="utf-8") as f:
        baseline = json.load(f)

    curr = _profile_file(args.csv_path, cfg, args.delimiter, args.locale)
    col_rules = cfg.get("columns", {})
    key_cols = [c for c, r in col_rules.items() if isinstance(r, dict) and r.get("role") == "key"]
    dup_info = check_key_duplicates_sqlite(args.csv_path, key_cols, delimiter=args.delimiter) if key_cols else None

    thresholds = _build_thresholds(cfg, args.fail_on_warn)
    result = evaluate_drift(baseline, curr, thresholds=thresholds, column_rules=col_rules, key_dup_check=dup_info)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "file": os.path.basename(args.csv_path),
        "baseline": args.baseline,
        **result,
    }

    md = _render_markdown(report)
    print(md, end="")

    if args.report_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.report_json)), exist_ok=True)
        with open(args.report_json, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
    if args.report_md:
        os.makedirs(os.path.dirname(os.path.abspath(args.report_md)), exist_ok=True)
        with open(args.report_md, "w", encoding="utf-8") as f:
            f.write(md)

    return int(report["exit_code"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="csv-drift", description="CLI deteksi drift & kualitas CSV untuk Termux.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_snap = sub.add_parser("snap", help="Buat baseline JSON dari CSV.")
    p_snap.add_argument("csv_path")
    p_snap.add_argument("-o", "--output", required=True)
    p_snap.add_argument("--config", default="config/drift.toml")
    p_snap.add_argument("--delimiter", default=None)
    p_snap.add_argument("--locale", choices=["auto", "id", "en"], default="auto")
    p_snap.set_defaults(func=cmd_snap)

    p_check = sub.add_parser("check", help="Cek drift CSV terhadap baseline.")
    p_check.add_argument("csv_path")
    p_check.add_argument("--baseline", required=True)
    p_check.add_argument("--config", default="config/drift.toml")
    p_check.add_argument("--delimiter", default=None)
    p_check.add_argument("--locale", choices=["auto", "id", "en"], default="auto")
    p_check.add_argument("--report-json", default=None)
    p_check.add_argument("--report-md", default=None)
    p_check.add_argument("--fail-on-warn", action="store_true")
    p_check.set_defaults(func=cmd_check)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())

