from __future__ import annotations

import glob
import json
import os
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, redirect, render_template_string, request

DEFAULT_REPORTS_DIR = Path(
    os.environ.get(
        "CSV_DRIFT_REPORTS_DIR",
        "/data/data/com.termux/files/home/projects/csv-drift/reports",
    )
)

HISTORY_HTML = """<!doctype html>
<html lang="id">
<head>
  <meta charset="utf-8">
  <title>csv-drift Status & Riwayat</title>
  <style>
    body { font-family: system-ui, sans-serif; margin: 24px; background: #111; color: #eee; }
    .card { background: #1b1b1b; border: 1px solid #333; border-radius: 8px; padding: 16px; margin-bottom: 20px; }
    table { width: 100%; border-collapse: collapse; margin-top: 10px; }
    th, td { border: 1px solid #333; padding: 8px; text-align: left; font-size: 14px; }
    th { background: #242424; }
    .OK { color: #4ade80; font-weight: 700; }
    .WARN { color: #facc15; font-weight: 700; }
    .FAIL { color: #f87171; font-weight: 700; }
    code { color: #93c5fd; }
    a { color: #93c5fd; text-decoration: none; }
    a:hover { text-decoration: underline; }
    .meta { color: #aaa; font-size: 13px; margin-bottom: 10px; }
    .filters { display: flex; gap: 8px; margin: 10px 0; flex-wrap: wrap; }
    .btn { display: inline-block; padding: 5px 10px; border: 1px solid #444; border-radius: 6px; background: #222; color: #eee; font-size: 13px; }
    .btn.active { background: #2563eb; border-color: #3b82f6; color: #fff; }
  </style>
</head>
<body>
  <div class="card">
    <h2>Detail Laporan: <code>{{ active_name }}</code></h2>
    <div class="meta">
      <a href="/drift?sev={{ sev }}">Kembali ke latest.json</a> |
      <a href="/drift/api/history">JSON API</a>
    </div>
    {% if active %}
      <p>
        <strong>File:</strong> <code>{{ active.file }}</code> |
        <strong>Status:</strong> <span class="{{ active.status }}">{{ active.status }}</span> (exit={{ active.exit_code }}) |
        <strong>Waktu:</strong> {{ active.generated_at }}
      </p>
      <p>
        <strong>Rows:</strong> {{ active.summary.rows_current }}
        (baseline: {{ active.summary.rows_baseline }}, delta: {{ "%.2f"|format(active.summary.rows_delta_pct * 100) }}%)
      </p>

      <h3>Findings ({{ filtered_findings|length }} / {{ active.findings|length }})</h3>
      <div class="filters">
        {% for s in ["ALL", "FAIL", "WARN"] %}
          <a class="btn {% if sev == s %}active{% endif %}"
             href="/drift?{% if report_param %}report={{ report_param }}&{% endif %}sev={{ s }}">{{ s }}</a>
        {% endfor %}
      </div>
      <table>
        <thead>
          <tr>
            <th>Kolom</th>
            <th>Rule</th>
            <th>Severity</th>
            <th>Value</th>
            <th>Threshold</th>
            <th>Pesan</th>
          </tr>
        </thead>
        <tbody>
          {% for f in filtered_findings %}
          <tr>
            <td><code>{{ f.column }}</code></td>
            <td><code>{{ f.rule }}</code></td>
            <td class="{{ f.severity }}">{{ f.severity }}</td>
            <td>{{ f.value }}</td>
            <td>{{ f.threshold }}</td>
            <td>{{ f.message }}</td>
          </tr>
          {% else %}
          <tr><td colspan="6">Tidak ada findings untuk filter <code>{{ sev }}</code>.</td></tr>
          {% endfor %}
        </tbody>
      </table>
    {% else %}
      <p>Belum ada laporan <code>reports/latest.json</code>.</p>
    {% endif %}
  </div>

  <div class="card">
    <h2>Riwayat Status Drift</h2>
    <table>
      <thead>
        <tr>
          <th>Waktu</th>
          <th>Laporan</th>
          <th>File CSV</th>
          <th>Status</th>
          <th>Exit</th>
          <th>Findings</th>
        </tr>
      </thead>
      <tbody>
        {% for item in history %}
        <tr>
          <td>{{ item.generated_at }}</td>
          <td><a href="/drift?report={{ item.report_name }}&sev={{ sev }}"><code>{{ item.report_name }}</code></a></td>
          <td><code>{{ item.file }}</code></td>
          <td class="{{ item.status }}">{{ item.status }}</td>
          <td>{{ item.exit_code }}</td>
          <td>{{ item.findings_count }}</td>
        </tr>
        {% else %}
        <tr><td colspan="6">Belum ada riwayat laporan.</td></tr>
        {% endfor %}
      </tbody>
    </table>
  </div>
</body>
</html>
"""


def _read_json_safe(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _resolve_report_safe(reports_dir: Path, name: str | None) -> tuple[str, str | None, dict[str, Any] | None]:
    if not name:
        return "latest.json", None, _read_json_safe(reports_dir / "latest.json")
    clean_name = Path(name).name
    if clean_name != name or not clean_name.endswith(".json"):
        return "latest.json", None, _read_json_safe(reports_dir / "latest.json")
    target = (reports_dir / clean_name).resolve()
    if target.parent != reports_dir.resolve() or not target.exists():
        return "latest.json", None, _read_json_safe(reports_dir / "latest.json")
    return clean_name, clean_name, _read_json_safe(target)


def load_latest_report(reports_dir: Path = DEFAULT_REPORTS_DIR) -> dict[str, Any] | None:
    return _read_json_safe(reports_dir / "latest.json")


def load_drift_history(reports_dir: Path = DEFAULT_REPORTS_DIR, limit: int = 30) -> list[dict[str, Any]]:
    if not reports_dir.exists():
        return []
    paths = sorted(
        (Path(p) for p in glob.glob(str(reports_dir / "*.json"))),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    items: list[dict[str, Any]] = []
    for p in paths:
        if p.name == "latest.json":
            continue
        data = _read_json_safe(p)
        if not data:
            continue
        summary = data.get("summary") or {}
        findings = data.get("findings") or []
        items.append(
            {
                "report_name": p.name,
                "generated_at": data.get("generated_at") or "-",
                "file": data.get("file") or "-",
                "status": data.get("status") or "UNKNOWN",
                "exit_code": data.get("exit_code", -1),
                "findings_count": summary.get("findings_count", len(findings)),
            }
        )
        if len(items) >= limit:
            break
    return items


def create_app(reports_dir: Path = DEFAULT_REPORTS_DIR) -> Flask:
    app = Flask(__name__)

    @app.get("/")
    def index():
        return redirect("/drift", code=302)

    @app.get("/favicon.ico")
    def favicon():
        return ("", 204)

    @app.get("/drift")
    def drift_dashboard() -> str:
        selected = request.args.get("report")
        sev = (request.args.get("sev") or "ALL").upper()
        if sev not in {"ALL", "FAIL", "WARN"}:
            sev = "ALL"

        active_name, report_param, active = _resolve_report_safe(reports_dir, selected)
        findings = (active or {}).get("findings") or []
        if sev == "ALL":
            filtered_findings = findings
        else:
            filtered_findings = [f for f in findings if str(f.get("severity", "")).upper() == sev]

        history = load_drift_history(reports_dir)
        return render_template_string(
            HISTORY_HTML,
            active_name=active_name,
            report_param=report_param,
            active=active,
            filtered_findings=filtered_findings,
            sev=sev,
            history=history,
        )

    @app.get("/drift/api/history")
    def drift_api_history():
        return jsonify(
            {
                "latest": load_latest_report(reports_dir),
                "history": load_drift_history(reports_dir),
            }
        )

    return app
