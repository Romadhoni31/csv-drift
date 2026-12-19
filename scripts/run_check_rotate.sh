#!/data/data/com.termux/files/usr/bin/sh
set -eu

PROJECT_DIR="/data/data/com.termux/files/home/projects/csv-drift"
CSV_PATH="${1:-$PROJECT_DIR/tests/today.csv}"
BASELINE="${2:-$PROJECT_DIR/snapshots/stok.baseline.json}"
KEEP_COUNT="${3:-30}"

cd "$PROJECT_DIR"
export PYTHONPATH="$PROJECT_DIR/src"
PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"

TS=$(date +%Y%m%d_%H%M%S)
set +e
"$PYTHON_BIN" -m csv_drift.cli check "$CSV_PATH" \
  --baseline "$BASELINE" \
  --config "$PROJECT_DIR/config/drift.toml" \
  --locale id \
  --report-json "$PROJECT_DIR/reports/latest.json" \
  --report-md "$PROJECT_DIR/reports/latest.md"
EXIT_CODE=$?
set -e

if [ -f "$PROJECT_DIR/reports/latest.json" ]; then
  cp "$PROJECT_DIR/reports/latest.json" "$PROJECT_DIR/reports/history_${TS}.json"
  if [ "$EXIT_CODE" -eq 2 ]; then
    "$PROJECT_DIR/scripts/notify_fail.sh" "$PROJECT_DIR/reports/latest.json" || true
  fi
fi

# Hapus arsip history_*.json yang melebihi KEEP_COUNT (urutkan terlama ke terbaru)
ls -1t "$PROJECT_DIR"/reports/history_*.json 2>/dev/null \
  | tail -n +"$((KEEP_COUNT + 1))" \
  | xargs -r rm -f

exit "$EXIT_CODE"
