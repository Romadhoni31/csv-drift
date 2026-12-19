#!/data/data/com.termux/files/usr/bin/sh
set -eu

PROJECT_DIR="/data/data/com.termux/files/home/projects/csv-drift"
REPORT_JSON="${1:-$PROJECT_DIR/reports/latest.json}"
LOG_FILE="$PROJECT_DIR/reports/notify.log"
PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"

[ -f "$REPORT_JSON" ] || exit 0

META=$("$PYTHON_BIN" - "$REPORT_JSON" <<'PY'
import json, sys
p = sys.argv[1]
try:
    d = json.load(open(p, encoding="utf-8"))
except Exception:
    print("UNKNOWN|0|-|0")
    sys.exit(0)
status = str(d.get("status", "UNKNOWN"))
exit_code = str(d.get("exit_code", 0))
file_name = str(d.get("file", "-"))
findings = d.get("findings") or []
summary = d.get("summary") or {}
count = str(summary.get("findings_count", len(findings)))
print(f"{status}|{exit_code}|{file_name}|{count}")
PY
)

STATUS=$(printf '%s' "$META" | cut -d'|' -f1)
EXIT_CODE=$(printf '%s' "$META" | cut -d'|' -f2)
FILE_NAME=$(printf '%s' "$META" | cut -d'|' -f3)
FINDINGS_COUNT=$(printf '%s' "$META" | cut -d'|' -f4)

[ "$STATUS" = "FAIL" ] || [ "$EXIT_CODE" = "2" ] || exit 0

TS=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
MSG="csv-drift FAIL: ${FILE_NAME} (exit=${EXIT_CODE}, findings=${FINDINGS_COUNT})"
printf '%s %s\n' "$TS" "$MSG" >> "$LOG_FILE"

# 1. Notifikasi lokal Termux (memerlukan paket termux-api jika dipakai)
if command -v termux-notification >/dev/null 2>&1; then
  termux-notification \
    --id "csv-drift-fail" \
    --title "csv-drift FAIL" \
    --content "$FILE_NAME | findings=$FINDINGS_COUNT | exit=$EXIT_CODE" >/dev/null 2>&1 || true
fi

# 2. Webhook opsional (ntfy / Discord / Telegram proxy)
if [ -n "${DRIFT_WEBHOOK_URL:-}" ] && command -v curl >/dev/null 2>&1; then
  PAYLOAD=$(printf '{"text":"%s","status":"%s","file":"%s","exit_code":%s,"findings":%s}' \
    "$MSG" "$STATUS" "$FILE_NAME" "$EXIT_CODE" "$FINDINGS_COUNT")
  curl -fsS -m 10 -X POST -H "Content-Type: application/json" -d "$PAYLOAD" "$DRIFT_WEBHOOK_URL" >/dev/null 2>&1 || true
fi
