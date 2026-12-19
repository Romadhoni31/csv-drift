# csv-drift Detektor Anomali & Schema Drift CLI

CLI & Flask dashboard ringan untuk deteksi **schema drift**, **statistical drift**, dan **key uniqueness** pada file CSV di lingkungan terbatas (seperti Termux / ARM Android) menggunakan Python standard library.

## Fitur
- **Streaming & hemat RAM:** `csv.DictReader`, Welford online stats (`mean`, `std`), reservoir sampling (`q01`–`q99`), dan bounded category tracking.
- **Deteksi drift:** schema missing/added, volume shift, type change, null delta, numeric Z-score, tail breach, categorical PSI (otomatis dilewati untuk kolom `role = "key"`), range check, dan exact duplicate key check via SQLite temp table.
- **Exit code jelas:** `0` (OK), `1` (WARN), `2` (FAIL), `3` (error).
- **Dashboard Flask (`/drift`):** melihat `latest.json`, detail `findings` dengan filter `ALL` / `FAIL` / `WARN`, inspeksi arsip `history_*.json`, serta endpoint JSON `/drift/api/history`.
- **Rotasi arsip:** skrip `scripts/run_check_rotate.sh` menyimpan `N` riwayat terakhir.

## Struktur Folder
- `config/drift.toml` — threshold & aturan per kolom
- `src/csv_drift/reader.py` — deteksi delimiter, normalisasi angka (`auto`/`id`/`en`), SQLite key check
- `src/csv_drift/profiler.py` — statistik online & reservoir quantile
- `src/csv_drift/rules.py` — evaluator drift & PSI
- `src/csv_drift/cli.py` — subcommand `snap` dan `check`
- `src/csv_drift/web.py` — dashboard Flask (`/drift`)
- `scripts/run_check_rotate.sh` — runner + rotasi `history_*.json`

## Penggunaan Cepat (Termux)
```bash
cd ~/projects/csv-drift
python -m venv .venv
source .venv/bin/activate
pip install flask

PYTHONPATH=src python -m csv_drift.cli snap tests/base.csv -o snapshots/stok.baseline.json --locale id
./scripts/run_check_rotate.sh tests/today.csv snapshots/stok.baseline.json 30

# Dashboard
PYTHONPATH=src .venv/bin/python -c "from csv_drift.web import create_app; create_app().run(host='127.0.0.1', port=5050)"

