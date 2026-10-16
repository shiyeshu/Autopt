import sqlite3
import tempfile
import unittest
from pathlib import Path

import database


class DatabaseMigrationTests(unittest.TestCase):
    def test_fresh_database_has_no_schema_gaps(self):
        with tempfile.TemporaryDirectory(prefix="autopt-schema-") as tmp:
            path = Path(tmp) / "fresh.db"
            old_path = database.DB_PATH
            database.DB_PATH = path
            try:
                database.init_db()
                self.assertEqual({}, database.schema_gaps(path))
                database.verify_schema(path)
            finally:
                database.DB_PATH = old_path

    def test_legacy_assets_and_tasks_columns_are_migrated(self):
        with tempfile.TemporaryDirectory(prefix="autopt-legacy-") as tmp:
            path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(path)
            try:
                conn.executescript("""
                    CREATE TABLE tasks (
                        id INTEGER PRIMARY KEY, title TEXT NOT NULL,
                        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    );
                    CREATE TABLE assets (
                        id INTEGER PRIMARY KEY, project_id INTEGER,
                        asset_type TEXT NOT NULL, value TEXT NOT NULL,
                        detail TEXT DEFAULT '', source TEXT DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    INSERT INTO tasks(id,title,created_at,updated_at)
                        VALUES(42,'existing task','2020-01-01','2020-01-01');
                    INSERT INTO assets(id,project_id,asset_type,value,created_at)
                        VALUES(12,1,'domain','fixture.invalid','2020-01-01');
                """)
            finally:
                conn.close()
            old_path = database.DB_PATH
            database.DB_PATH = path
            try:
                database.init_db()
                database.init_db()
                self.assertEqual({}, database.schema_gaps(path))
                self.assertEqual("existing task", database.get_task(42)["title"])
                conn = sqlite3.connect(path)
                try:
                    task_columns = {row[1] for row in conn.execute("PRAGMA table_info(tasks)")}
                    asset_columns = {row[1] for row in conn.execute("PRAGMA table_info(assets)")}
                    self.assertEqual("2020-01-01", conn.execute(
                        "SELECT updated_at FROM assets WHERE id=12").fetchone()[0])
                finally:
                    conn.close()
                self.assertIn("requirements", task_columns)
                self.assertIn("debate_limit", task_columns)
                self.assertIn("updated_at", asset_columns)
            finally:
                database.DB_PATH = old_path

    def test_partial_schema_is_rejected_with_missing_columns(self):
        with tempfile.TemporaryDirectory(prefix="autopt-partial-") as tmp:
            path = Path(tmp) / "partial.db"
            conn = sqlite3.connect(path)
            try:
                conn.execute("CREATE TABLE mission_runtime(task_id INTEGER)")
            finally:
                conn.close()
            gaps = database.schema_gaps(path)
            self.assertIn("checkpoint_json", gaps["mission_runtime"])
            with self.assertRaisesRegex(RuntimeError, "migration incomplete"):
                database.verify_schema(path)


if __name__ == "__main__":
    unittest.main()
