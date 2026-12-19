from __future__ import annotations

import csv
import math
import os
import re
import sqlite3
import tempfile
from typing import Any, Iterator


_NUM_RE = re.compile(r"^[+-]?[\d.,]+$")


def detect_delimiter(sample_text: str) -> str:
    try:
        dialect = csv.Sniffer().sniff(sample_text, delimiters=",;\t|")
        return dialect.delimiter
    except csv.Error:
        return ";" if sample_text.count(";") > sample_text.count(",") else ","


def normalize_number_token(raw: str, locale: str = "auto") -> str:
    s = raw.strip()
    if not s or not _NUM_RE.match(s):
        return s

    has_dot = "." in s
    has_comma = "," in s

    if has_dot and has_comma:
        if locale == "id" or (locale == "auto" and s.rfind(",") > s.rfind(".")):
            return s.replace(".", "").replace(",", ".")
        return s.replace(",", "")

    if has_comma:
        if locale == "id":
            return s.replace(",", ".")
        parts = s.split(",")
        if len(parts[-1]) == 3 and all(len(p) == 3 for p in parts[1:]):
            return "".join(parts)
        return s.replace(",", ".")

    if has_dot and locale == "id":
        parts = s.split(".")
        if len(parts[-1]) == 3 and all(len(p) == 3 for p in parts[1:]):
            return "".join(parts)
    return s


def iter_csv_rows(
    path: str,
    delimiter: str | None = None,
    encoding: str = "utf-8-sig",
    number_locale: str = "auto",
) -> tuple[list[str], Iterator[dict[str, Any]]]:
    f = open(path, "r", encoding=encoding, errors="replace", newline="")
    peek = f.read(8192)
    f.seek(0)
    delim = delimiter or detect_delimiter(peek)
    reader = csv.DictReader(f, delimiter=delim)
    fieldnames = list(reader.fieldnames or [])

    def _gen() -> Iterator[dict[str, Any]]:
        try:
            for row in reader:
                cleaned: dict[str, Any] = {}
                for k in fieldnames:
                    val = row.get(k)
                    if isinstance(val, str):
                        val = normalize_number_token(val, locale=number_locale)
                    cleaned[k] = val
                yield cleaned
        finally:
            f.close()

    return fieldnames, _gen()


def check_key_duplicates_sqlite(
    path: str,
    key_columns: list[str],
    delimiter: str | None = None,
    encoding: str = "utf-8-sig",
) -> dict[str, Any]:
    if not key_columns:
        return {"checked": False}

    fd, db_path = tempfile.mkstemp(suffix=".sqlite")
    os.close(fd)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=OFF;")
        conn.execute("PRAGMA synchronous=OFF;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        conn.execute("CREATE TABLE keys_seen (k TEXT PRIMARY KEY, cnt INTEGER NOT NULL DEFAULT 1);")

        fieldnames, rows = iter_csv_rows(path, delimiter=delimiter, encoding=encoding, number_locale="en")
        missing = [c for c in key_columns if c not in fieldnames]
        if missing:
            return {"checked": False, "missing_keys": missing}

        total = 0
        batch: list[tuple[str]] = []
        for row in rows:
            total += 1
            key_val = "\x1f".join("" if row.get(c) is None else str(row.get(c)).strip() for c in key_columns)
            batch.append((key_val,))
            if len(batch) >= 5000:
                conn.executemany(
                    "INSERT INTO keys_seen(k, cnt) VALUES(?, 1) "
                    "ON CONFLICT(k) DO UPDATE SET cnt = cnt + 1;",
                    batch,
                )
                batch.clear()

        if batch:
            conn.executemany(
                "INSERT INTO keys_seen(k, cnt) VALUES(?, 1) "
                "ON CONFLICT(k) DO UPDATE SET cnt = cnt + 1;",
                batch,
            )
        conn.commit()

        unique_rows = conn.execute("SELECT COUNT(*) FROM keys_seen;").fetchone()[0]
        dup_keys = conn.execute("SELECT COUNT(*) FROM keys_seen WHERE cnt > 1;").fetchone()[0]
        dup_rows = max(0, total - unique_rows)
        dup_rate = (dup_rows / total) if total else 0.0
        return {
            "checked": True,
            "key_columns": key_columns,
            "total_rows": total,
            "unique_keys": unique_rows,
            "duplicate_key_groups": dup_keys,
            "duplicate_rows": dup_rows,
            "dup_rate": round(dup_rate, 6),
        }
    finally:
        conn.close()
        if os.path.exists(db_path):
            os.remove(db_path)


def is_finite_float(v: Any) -> bool:
    return isinstance(v, (int, float)) and math.isfinite(float(v))
