"""Deployment smoke check for the SQLite schema.

Run from the project root after upgrading the application:
    python scripts/verify_migrations.py

The command applies the normal idempotent migrations to the selected database,
then fails with the exact missing table/column list if an upgrade is partial.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import database


def main() -> int:
    database.init_db()
    gaps = database.schema_gaps()
    conn = sqlite3.connect(str(database.DB_PATH))
    try:
        integrity = [row[0] for row in conn.execute("PRAGMA quick_check")]
    finally:
        conn.close()
    ok = not gaps and integrity == ["ok"]
    result = {"database": str(database.DB_PATH), "ok": ok, "gaps": gaps, "integrity": integrity}
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    if not ok:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
