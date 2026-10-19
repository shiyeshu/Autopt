# database.py - SQLite 数据层
# 管理项目(Project)/任务(Task)/会话消息(Message)/资产(Asset)/设置(Setting)
# 模块3/4/5/6 的数据基础
import json
import os
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

DATA_DIR = Path(__file__).resolve().parent / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = Path(os.environ.get("AUTOPT_DB_PATH") or DATA_DIR / "autopt.db").resolve()
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

_lock = threading.Lock()
RUNTIME_COUNTERS = ("actions", "tool_calls", "tokens", "model_calls", "target_requests",
                    "target_actions", "preparation_calls", "repair_calls", "test_units", "report_runs", "network_tool_actions", "unmetered_model_calls")

# Columns that must exist after all migrations.  This is also used by the
# deployment smoke check so a partially upgraded SQLite file fails visibly.
REQUIRED_SCHEMA: dict[str, tuple[str, ...]] = {
    "projects": ("id", "name", "description", "created_at", "updated_at"),
    "tasks": ("id", "project_id", "title", "target", "status", "max_rounds",
              "current_round", "requirements", "debate_limit", "created_at", "updated_at",
              "engine", "shadow_review", "effective_config_json", "task_contract_json", "report_status", "report_json"),
    "messages": ("id", "task_id", "role", "agent_name", "content", "round", "created_at"),
    "assets": ("id", "project_id", "task_id", "asset_type", "value", "detail", "source", "created_at", "updated_at"),
    "settings": ("key", "value", "updated_at"),
    "scenes": ("id", "name", "description", "prompt", "is_builtin", "created_at", "updated_at"),
    "users": ("username", "password_hash", "salt", "created_at"),
    "api_keys": ("id", "name", "key_hash", "prefix", "scopes", "created_by", "created_at", "last_used_at", "enabled"),
    "call_logs": ("id", "api_key_id", "action", "task_id", "ip", "path", "status", "created_at"),
    "mission_events": ("id", "task_id", "event_id", "cursor", "kind", "actor", "parent_action_id", "payload_json", "summary", "artifact_dir", "content_sha256", "created_at"),
    "tool_capabilities": ("id", "tool_id", "fingerprint", "entrypoint", "profile_json", "status", "source_event_ids", "last_verified_at", "created_at", "updated_at"),
    "tool_adaptation_leases": ("id", "lease_id", "tool_id", "fingerprint", "task_id", "status", "budget_json", "expires_at", "created_at", "updated_at"),
    "shadow_reviews": ("id", "task_id", "review_id", "from_cursor", "to_cursor", "trigger_json", "status", "output_json", "shadow_tokens", "created_at", "completed_at"),
    "decision_locks": ("id", "task_id", "lock_id", "action_id", "requested_by", "reason_json", "status", "resolution_event_id", "expires_at", "created_at", "updated_at"),
    "mission_actions": ("id", "task_id", "action_id", "hypothesis_id", "kind", "intent", "payload_json", "status", "expected_json", "fingerprint", "retry_of", "created_at", "completed_at"),
    "mission_runtime": ("task_id", "config_json", "checkpoint_json", *RUNTIME_COUNTERS, "updated_at"),
    "mission_hypotheses": ("id", "task_id", "hypothesis_id", "claim", "status", "version", "evidence_json", "reason", "updated_at"),
    "mission_findings": ("id", "task_id", "finding_id", "title", "status", "severity", "evidence_json", "verification_json", "report_refs", "updated_at"),
}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _conn() -> sqlite3.Connection:
    # 性能优化: PRAGMA journal_mode=WAL 是持久设置，仅在 init_db 设置一次；
    # 每次连接重复执行会引入额外开销（连接池场景影响明显）
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """初始化所有表结构（幂等）。"""
    with _lock, _conn() as conn:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except Exception:
            pass
        # Upgrade columns that are referenced by the CREATE INDEX statements
        # below before running the idempotent schema script.  Older releases
        # created these tables with a smaller shape, and SQLite cannot create
        # an index on a column that is added only afterwards.
        legacy_columns = {
            "tasks": {
                "project_id": "INTEGER",
                "target": "TEXT DEFAULT ''",
                "status": "TEXT DEFAULT 'running'",
                "max_rounds": "INTEGER DEFAULT 3",
                "current_round": "INTEGER DEFAULT 0",
                "requirements": "TEXT DEFAULT ''",
                "debate_limit": "INTEGER DEFAULT 3",
            },
            "assets": {
                "project_id": "INTEGER",
                "task_id": "INTEGER",
                "updated_at": "TEXT DEFAULT ''",
            },
        }
        for table, columns in legacy_columns.items():
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if not exists:
                continue
            present = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            for column, definition in columns.items():
                if column not in present:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                    if table == "assets" and column == "updated_at":
                        conn.execute("UPDATE assets SET updated_at=created_at")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                description TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER,
                title TEXT NOT NULL,
                target TEXT DEFAULT '',
                status TEXT DEFAULT 'running',  -- running/completed/stopped/failed
                max_rounds INTEGER DEFAULT 3,   -- 对话式循环安全上限（默认50由server层决定）
                current_round INTEGER DEFAULT 0,
                requirements TEXT DEFAULT '',   -- 用户需求（插话/继续统一持久化，追加式）
                debate_limit INTEGER DEFAULT 3, -- 指挥官/副官谏言回炉重试上限
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                role TEXT NOT NULL,       -- user/assistant/system/tool
                agent_name TEXT DEFAULT '',
                content TEXT NOT NULL,
                round INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS assets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                task_id INTEGER,
                asset_type TEXT NOT NULL,  -- domain/ip/port/url/vuln/credential
                value TEXT NOT NULL,
                detail TEXT DEFAULT '',
                source TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE,
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE SET NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS scenes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                description TEXT DEFAULT '',
                prompt TEXT DEFAULT '',
                is_builtin INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                password_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS api_keys (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,               -- 用途标识：如 jenkins-prod
                key_hash TEXT NOT NULL UNIQUE,    -- sha256(完整 key)，不存明文
                prefix TEXT NOT NULL,             -- "apt_" + 8 位，仅用于后台展示识别
                scopes TEXT DEFAULT 'mission',    -- mission/report/consult/cve/read（逗号分隔）
                created_by TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                last_used_at TEXT DEFAULT '',
                enabled INTEGER DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS call_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                api_key_id INTEGER,
                action TEXT DEFAULT '',
                task_id INTEGER,
                ip TEXT DEFAULT '',
                path TEXT DEFAULT '',
                status INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS mission_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                event_id TEXT NOT NULL UNIQUE,
                cursor INTEGER NOT NULL,
                kind TEXT NOT NULL,
                actor TEXT NOT NULL DEFAULT 'system',
                parent_action_id TEXT DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}',
                summary TEXT DEFAULT '',
                artifact_dir TEXT DEFAULT '',
                content_sha256 TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(task_id, cursor),
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_mission_events_task_cursor
                ON mission_events(task_id, cursor);
            CREATE TABLE IF NOT EXISTS tool_capabilities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tool_id TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                entrypoint TEXT NOT NULL,
                profile_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'unknown',
                source_event_ids TEXT NOT NULL DEFAULT '[]',
                last_verified_at TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(tool_id, fingerprint)
            );
            CREATE INDEX IF NOT EXISTS idx_tool_capabilities_tool
                ON tool_capabilities(tool_id, status);
            CREATE TABLE IF NOT EXISTS tool_adaptation_leases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lease_id TEXT NOT NULL UNIQUE,
                tool_id TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                task_id INTEGER,
                status TEXT NOT NULL DEFAULT 'active',
                budget_json TEXT NOT NULL DEFAULT '{}',
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE SET NULL
            );
            CREATE INDEX IF NOT EXISTS idx_tool_leases_lookup
                ON tool_adaptation_leases(tool_id, fingerprint, status);
            CREATE TABLE IF NOT EXISTS shadow_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                review_id TEXT NOT NULL UNIQUE,
                from_cursor INTEGER NOT NULL DEFAULT 0,
                to_cursor INTEGER NOT NULL DEFAULT 0,
                trigger_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'queued',
                output_json TEXT NOT NULL DEFAULT '{}',
                shadow_tokens INTEGER,
                created_at TEXT NOT NULL,
                completed_at TEXT DEFAULT '',
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_shadow_reviews_task_status
                ON shadow_reviews(task_id, status, id);
            CREATE TABLE IF NOT EXISTS decision_locks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                lock_id TEXT NOT NULL UNIQUE,
                action_id TEXT NOT NULL,
                requested_by TEXT NOT NULL DEFAULT 'shadow',
                reason_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'requested',
                resolution_event_id TEXT DEFAULT '',
                expires_at TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_decision_locks_task_status
                ON decision_locks(task_id, status);
            CREATE TABLE IF NOT EXISTS mission_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                action_id TEXT NOT NULL UNIQUE,
                hypothesis_id TEXT DEFAULT '',
                kind TEXT NOT NULL DEFAULT 'tool',
                intent TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'planned',
                expected_json TEXT NOT NULL DEFAULT '{}',
                fingerprint TEXT NOT NULL DEFAULT '',
                retry_of TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                completed_at TEXT DEFAULT '',
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_actions_task_status
                ON mission_actions(task_id, status, id);
            CREATE TABLE IF NOT EXISTS mission_runtime (
                task_id INTEGER PRIMARY KEY,
                config_json TEXT NOT NULL DEFAULT '{}',
                checkpoint_json TEXT NOT NULL DEFAULT '{}',
                actions INTEGER NOT NULL DEFAULT 0,
                tool_calls INTEGER NOT NULL DEFAULT 0,
                tokens INTEGER NOT NULL DEFAULT 0,
                model_calls INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS mission_hypotheses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                hypothesis_id TEXT NOT NULL,
                claim TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                version INTEGER NOT NULL DEFAULT 1,
                evidence_json TEXT NOT NULL DEFAULT '[]',
                reason TEXT DEFAULT '',
                updated_at TEXT NOT NULL,
                UNIQUE(task_id, hypothesis_id),
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS mission_findings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                finding_id TEXT NOT NULL,
                title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'uncertain',
                severity TEXT DEFAULT '',
                evidence_json TEXT NOT NULL DEFAULT '[]',
                verification_json TEXT NOT NULL DEFAULT '{}',
                report_refs TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL,
                UNIQUE(task_id, finding_id),
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_hypotheses_task_status
                ON mission_hypotheses(task_id, status);
            CREATE INDEX IF NOT EXISTS idx_findings_task_status
                ON mission_findings(task_id, status);
            CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);
            CREATE INDEX IF NOT EXISTS idx_messages_task ON messages(task_id);
            CREATE INDEX IF NOT EXISTS idx_assets_project ON assets(project_id);
            """
        )
        # 轻量迁移: 老版本 assets 表缺 updated_at 列时补齐
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(assets)").fetchall()}
        if "updated_at" not in cols:
            conn.execute(
                "ALTER TABLE assets ADD COLUMN updated_at TEXT DEFAULT ''"
            )
            conn.execute("UPDATE assets SET updated_at=created_at")

        # 轻量迁移: tasks 表新增 requirements / debate_limit 列（幂等）
        tcols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        if "requirements" not in tcols:
            conn.execute(
                "ALTER TABLE tasks ADD COLUMN requirements TEXT DEFAULT ''"
            )
        if "debate_limit" not in tcols:
            conn.execute(
                "ALTER TABLE tasks ADD COLUMN debate_limit INTEGER DEFAULT 3"
            )
        # Preserve old task semantics; new tasks explicitly select continuous.
        for column, default in {
            "engine": "legacy", "shadow_review": "off",
            "effective_config_json": "{}", "task_contract_json": "{}",
            "report_status": "pending", "report_json": "{}",
        }.items():
            if column not in tcols:
                conn.execute(f"ALTER TABLE tasks ADD COLUMN {column} TEXT NOT NULL DEFAULT '{default}'")
        runtime_cols = {r["name"] for r in conn.execute("PRAGMA table_info(mission_runtime)")}
        for counter in RUNTIME_COUNTERS:
            if counter not in runtime_cols:
                conn.execute(f"ALTER TABLE mission_runtime ADD COLUMN {counter} INTEGER NOT NULL DEFAULT 0")


def schema_gaps(db_path: str | os.PathLike | None = None) -> dict[str, list[str]]:
    """Return missing tables/columns without mutating the database.

    The result is intentionally JSON-serializable for deployment checks and
    health diagnostics.  Call :func:`init_db` first when checking a new file.
    """
    path = Path(db_path) if db_path is not None else DB_PATH
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        gaps: dict[str, list[str]] = {}
        for table, required in REQUIRED_SCHEMA.items():
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchall()
            if not rows:
                gaps[table] = list(required)
                continue
            columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            missing = [column for column in required if column not in columns]
            if missing:
                gaps[table] = missing
        return gaps
    finally:
        conn.close()


def verify_schema(db_path: str | os.PathLike | None = None) -> None:
    """Raise a clear error when a database is not at the current schema."""
    gaps = schema_gaps(db_path)
    if gaps:
        details = "; ".join(f"{table}: {', '.join(columns)}" for table, columns in gaps.items())
        raise RuntimeError(f"database schema migration incomplete: {details}")


# ==================== 项目 ====================
def create_project(name: str, description: str = "") -> int:
    with _lock, _conn() as conn:
        cur = conn.execute(
            "INSERT INTO projects(name, description, created_at, updated_at) VALUES(?,?,?,?)",
            (name, description, _now(), _now()),
        )
        return cur.lastrowid


def list_projects() -> list[dict]:
    with _lock, _conn() as conn:
        rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
        return [dict(r) for r in rows]


def get_project(project_id: int) -> Optional[dict]:
    with _lock, _conn() as conn:
        r = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        return dict(r) if r else None


def get_or_create_project(name: str) -> int:
    """按名称获取项目，不存在则创建（用于快速按名分组）。"""
    with _lock, _conn() as conn:
        r = conn.execute("SELECT id FROM projects WHERE name=?", (name,)).fetchone()
        if r:
            conn.execute(
                "UPDATE projects SET updated_at=? WHERE id=?", (_now(), r["id"])
            )
            return r["id"]
        cur = conn.execute(
            "INSERT INTO projects(name, created_at, updated_at) VALUES(?,?,?)",
            (name, _now(), _now()),
        )
        return cur.lastrowid


def update_project(project_id: int, description: str | None = None, name: str | None = None):
    with _lock, _conn() as conn:
        if name is not None:
            conn.execute("UPDATE projects SET name=?, updated_at=? WHERE id=?", (name, _now(), project_id))
        if description is not None:
            conn.execute("UPDATE projects SET description=?, updated_at=? WHERE id=?", (description, _now(), project_id))


def delete_project(project_id: int):
    with _lock, _conn() as conn:
        conn.execute("DELETE FROM projects WHERE id=?", (project_id,))


def batch_delete_projects(project_ids: list[int]) -> int:
    """批量删除项目（其任务/资产级联删除），返回删除条数。"""
    ids = [int(i) for i in (project_ids or []) if i]
    if not ids:
        return 0
    marks = ",".join("?" * len(ids))
    with _lock, _conn() as conn:
        cur = conn.execute(f"DELETE FROM projects WHERE id IN ({marks})", ids)
        return cur.rowcount


# ==================== 任务 ====================
def create_task(project_id: int | None, title: str, target: str = "", max_rounds: int = 3) -> int:
    with _lock, _conn() as conn:
        cur = conn.execute(
            """INSERT INTO tasks(project_id, title, target, status, max_rounds, created_at, updated_at)
               VALUES(?,?,?,?,?,?,?)""",
            (project_id, title, target, "running", max_rounds, _now(), _now()),
        )
        return cur.lastrowid


def list_tasks(project_id: int | None = None) -> list[dict]:
    with _lock, _conn() as conn:
        if project_id is not None:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE project_id=? ORDER BY created_at DESC", (project_id,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM tasks ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def get_task(task_id: int) -> Optional[dict]:
    with _lock, _conn() as conn:
        r = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return dict(r) if r else None


def update_task(task_id: int, **fields):
    allowed = {"title", "target", "status", "max_rounds", "current_round", "debate_limit",
               "engine", "shadow_review", "effective_config_json", "task_contract_json", "report_status", "report_json"}
    sets = [f"{k}=?" for k in fields if k in allowed]
    if not sets:
        return
    values = [fields[k] for k in fields if k in allowed]
    values.append(_now())
    with _lock, _conn() as conn:
        conn.execute(f"UPDATE tasks SET {', '.join(sets)}, updated_at=? WHERE id=?", (*values, task_id))


def append_task_requirement(task_id: int, text: str):
    """向任务的用户需求追加一条（插话/继续统一持久化）。"""
    text = (text or "").strip()
    if not text:
        return
    with _lock, _conn() as conn:
        row = conn.execute(
            "SELECT requirements FROM tasks WHERE id=?", (task_id,)
        ).fetchone()
        cur = row["requirements"] or "" if row else ""
        new = (cur.rstrip() + "\n" + text).strip() if cur.strip() else text
        conn.execute(
            "UPDATE tasks SET requirements=?, updated_at=? WHERE id=?",
            (new, _now(), task_id),
        )


def apply_task_instruction(task_id: int, text: str, scope_intent: dict | None = None) -> dict:
    """Persist the user's scope amendment and instruction in one transaction."""
    with _lock, _conn() as conn:
        row = conn.execute('SELECT requirements,task_contract_json FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not row:
            raise ValueError('任务不存在')
        contract = json.loads(row['task_contract_json'] or '{}')
        if scope_intent is not None:
            from mission_scope import merge_scope
            contract = merge_scope(contract, scope_intent)
        requirements = '\n'.join(value for value in ((row['requirements'] or '').rstrip(), text.strip()) if value)
        conn.execute('UPDATE tasks SET requirements=?,task_contract_json=?,updated_at=? WHERE id=?',
                     (requirements, json.dumps(contract, ensure_ascii=False), _now(), task_id))
        return contract


def get_task_requirements(task_id: int) -> str:
    """读取任务的用户需求（多条以换行分隔）。"""
    with _lock, _conn() as conn:
        row = conn.execute(
            "SELECT requirements FROM tasks WHERE id=?", (task_id,)
        ).fetchone()
        return (row["requirements"] or "") if row else ""


def delete_task(task_id: int):
    with _lock, _conn() as conn:
        conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))


def batch_delete_tasks(task_ids: list[int]) -> int:
    """批量删除任务（messages 级联删除），返回删除条数。"""
    ids = [int(i) for i in (task_ids or []) if i]
    if not ids:
        return 0
    marks = ",".join("?" * len(ids))
    with _lock, _conn() as conn:
        cur = conn.execute(f"DELETE FROM tasks WHERE id IN ({marks})", ids)
        return cur.rowcount


# ==================== 消息（会话历史） ====================
def add_message(task_id: int, role: str, content: str, agent_name: str = "", round: int = 0):
    with _lock, _conn() as conn:
        conn.execute(
            "INSERT INTO messages(task_id, role, agent_name, content, round, created_at) VALUES(?,?,?,?,?,?)",
            (task_id, role, agent_name, content, round, _now()),
        )


def list_messages(task_id: int) -> list[dict]:
    with _lock, _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM messages WHERE task_id=? ORDER BY id ASC", (task_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def delete_messages(task_id: int):
    with _lock, _conn() as conn:
        conn.execute("DELETE FROM messages WHERE task_id=?", (task_id,))


# ==================== 资产 ====================
def add_asset(project_id: int, asset_type: str, value: str, detail: str = "", source: str = "", task_id: int | None = None):
    """添加资产，同类型同值去重。"""
    with _lock, _conn() as conn:
        exists = conn.execute(
            "SELECT id FROM assets WHERE project_id=? AND task_id IS ? AND asset_type=? AND value=?",
            (project_id, task_id, asset_type, value),
        ).fetchone()
        if exists:
            conn.execute(
                "UPDATE assets SET updated_at=?, detail=?, source=? WHERE id=?", (_now(), detail, source, exists["id"])
            )
            return exists["id"]
        cur = conn.execute(
            """INSERT INTO assets(project_id, task_id, asset_type, value, detail, source, created_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (project_id, task_id, asset_type, value, detail, source, _now(), _now()),
        )
        return cur.lastrowid


def list_assets(project_id: int, asset_type: str | None = None) -> list[dict]:
    with _lock, _conn() as conn:
        if asset_type:
            rows = conn.execute(
                "SELECT * FROM assets WHERE project_id=? AND asset_type=? ORDER BY created_at DESC",
                (project_id, asset_type),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM assets WHERE project_id=? ORDER BY created_at DESC", (project_id,)
            ).fetchall()
        return [dict(r) for r in rows]


def list_assets_all() -> list[dict]:
    """返回全部资产（跨项目），供全局清理/迁移使用。"""
    with _lock, _conn() as conn:
        rows = conn.execute("SELECT * FROM assets ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]


def asset_counts_by_project() -> dict:
    """聚合统计各项目的资产类型数量（避免逐项目 list_assets 的 N+1 查询）。

    返回: {project_id: {asset_type: count, ...}}
    """
    out: dict = {}
    with _lock, _conn() as conn:
        rows = conn.execute(
            "SELECT project_id, asset_type, COUNT(*) AS c "
            "FROM assets GROUP BY project_id, asset_type"
        ).fetchall()
    for r in rows:
        out.setdefault(r["project_id"], {})[r["asset_type"]] = r["c"]
    return out


def list_assets_by_task(task_id: int) -> list[dict]:
    """返回指定任务的资产（资产图谱数据源）。"""
    with _lock, _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM assets WHERE task_id=? ORDER BY id ASC", (task_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def delete_asset(asset_id: int):
    with _lock, _conn() as conn:
        conn.execute("DELETE FROM assets WHERE id=?", (asset_id,))


def batch_delete_assets(asset_ids: list[int]) -> int:
    """批量删除资产，返回删除条数。"""
    ids = [int(i) for i in (asset_ids or []) if i]
    if not ids:
        return 0
    marks = ",".join("?" * len(ids))
    with _lock, _conn() as conn:
        cur = conn.execute(f"DELETE FROM assets WHERE id IN ({marks})", ids)
        return cur.rowcount


# ==================== 设置 ====================
def get_setting(key: str, default: Any = "") -> Any:
    with _lock, _conn() as conn:
        r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if not r:
            return default
        try:
            return json.loads(r["value"])
        except Exception:
            return r["value"]


def set_setting(key: str, value: Any):
    with _lock, _conn() as conn:
        conn.execute(
            "INSERT INTO settings(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=?, updated_at=?",
            (key, json.dumps(value, ensure_ascii=False), _now(), json.dumps(value, ensure_ascii=False), _now()),
        )


def all_settings() -> dict:
    with _lock, _conn() as conn:
        rows = conn.execute("SELECT * FROM settings").fetchall()
        out = {}
        for r in rows:
            try:
                out[r["key"]] = json.loads(r["value"])
            except Exception:
                out[r["key"]] = r["value"]
        return out


# ==================== 场景（任务类型） ====================
def list_scenes() -> list[dict]:
    with _lock, _conn() as conn:
        rows = conn.execute("SELECT * FROM scenes ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]


def get_scene(scene_id: int) -> Optional[dict]:
    with _lock, _conn() as conn:
        r = conn.execute("SELECT * FROM scenes WHERE id=?", (scene_id,)).fetchone()
        return dict(r) if r else None


def create_scene(name: str, description: str = "", prompt: str = "",
                 is_builtin: bool = False) -> int:
    with _lock, _conn() as conn:
        cur = conn.execute(
            "INSERT INTO scenes(name, description, prompt, is_builtin, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?)",
            (name, description, prompt, 1 if is_builtin else 0, _now(), _now()),
        )
        return cur.lastrowid


def delete_scene(scene_id: int):
    with _lock, _conn() as conn:
        # 内置场景不可删
        conn.execute("DELETE FROM scenes WHERE id=? AND is_builtin=0", (scene_id,))


def batch_delete_scenes(scene_ids: list[int]) -> int:
    """批量删除场景（内置场景跳过），返回删除条数。"""
    ids = [int(i) for i in (scene_ids or []) if i]
    if not ids:
        return 0
    marks = ",".join("?" * len(ids))
    with _lock, _conn() as conn:
        cur = conn.execute(f"DELETE FROM scenes WHERE id IN ({marks}) AND is_builtin=0", ids)
        return cur.rowcount


# ==================== 用户（鉴权） ====================
def has_users() -> bool:
    with _lock, _conn() as conn:
        return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def get_user(username: str) -> Optional[dict]:
    with _lock, _conn() as conn:
        r = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        return dict(r) if r else None


def create_user(username: str, password_hash: str, salt: str) -> bool:
    """创建用户，已存在返回 False。"""
    with _lock, _conn() as conn:
        try:
            conn.execute(
                "INSERT INTO users(username, password_hash, salt, created_at) VALUES(?,?,?,?)",
                (username, password_hash, salt, _now()),
            )
            return True
        except sqlite3.IntegrityError:
            return False


def update_user_password(username: str, password_hash: str, salt: str):
    with _lock, _conn() as conn:
        conn.execute(
            "UPDATE users SET password_hash=?, salt=? WHERE username=?",
            (password_hash, salt, username),
        )


def update_username(old_username: str, new_username: str) -> bool:
    """修改用户名；新用户名已存在返回 False。"""
    with _lock, _conn() as conn:
        try:
            cur = conn.execute(
                "UPDATE users SET username=? WHERE username=?",
                (new_username, old_username),
            )
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.IntegrityError:
            return False


# ==================== API Keys（外部调用鉴权） ====================
def create_api_key(name: str, token_hash: str, prefix: str,
                   scopes: str = "mission", created_by: str = "") -> int:
    """创建 API Key 记录（仅存哈希 + 展示前缀，不存明文）。

    token_hash 为 sha256(完整 key)；prefix 为展示识别用的 "apt_" + 8 位前缀。
    明文 key 只在创建时由上层（api_keys.py）返回一次。
    """
    with _lock, _conn() as conn:
        cur = conn.execute(
            """INSERT INTO api_keys(name, key_hash, prefix, scopes, created_by, created_at)
               VALUES(?,?,?,?,?,?)""",
            (name, token_hash, prefix, scopes, created_by, _now()),
        )
        return cur.lastrowid


def get_api_key(token_hash: str) -> Optional[dict]:
    """按 key 哈希查询 API Key 记录。"""
    with _lock, _conn() as conn:
        r = conn.execute(
            "SELECT * FROM api_keys WHERE key_hash=?", (token_hash,)
        ).fetchone()
        return dict(r) if r else None


def get_api_key_by_id(api_key_id: int) -> Optional[dict]:
    with _lock, _conn() as conn:
        r = conn.execute(
            "SELECT * FROM api_keys WHERE id=?", (api_key_id,)
        ).fetchone()
        return dict(r) if r else None


def list_api_keys() -> list[dict]:
    """列出全部 API Key（不含哈希，只含展示前缀）。"""
    with _lock, _conn() as conn:
        rows = conn.execute(
            "SELECT id, name, prefix, scopes, created_by, created_at, "
            "last_used_at, enabled FROM api_keys ORDER BY id DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def delete_api_key(api_key_id: int):
    with _lock, _conn() as conn:
        conn.execute("DELETE FROM api_keys WHERE id=?", (api_key_id,))


def set_api_key_enabled(api_key_id: int, enabled: bool):
    with _lock, _conn() as conn:
        conn.execute(
            "UPDATE api_keys SET enabled=? WHERE id=?", (1 if enabled else 0, api_key_id)
        )


def touch_api_key(api_key_id: int):
    """更新 API Key 最近使用时间。"""
    with _lock, _conn() as conn:
        conn.execute(
            "UPDATE api_keys SET last_used_at=? WHERE id=?", (_now(), api_key_id)
        )


def scopes_of_api_key(record: dict) -> set:
    """解析 API Key 作用域（逗号分隔 → set，空则默认全部）。"""
    raw = str(record.get("scopes") or "mission")
    return {s.strip() for s in raw.split(",") if s.strip()}


_SCOPE_IMPLIES = {
    "mission": {"mission", "report", "consult", "cve", "read"},
    "report": {"report", "read"},
    "consult": {"consult"},
    "cve": {"cve"},
    "read": {"read"},
}


def has_api_scope(record: dict, scope: str) -> bool:
    """校验 API Key 是否拥有指定作用域。

    作用域继承关系：mission ⊃ {report, consult, cve, read}，report ⊃ read。
    空作用域视为拥有全部权限。
    """
    scopes = scopes_of_api_key(record)
    if not scopes:
        return True
    for s in scopes:
        if s in _SCOPE_IMPLIES and scope in _SCOPE_IMPLIES[s]:
            return True
    return False


# ==================== 调用审计（外部 API call_logs） ====================
def log_api_call(api_key_id: int | None, action: str, task_id: int | None,
                 ip: str, path: str, status: int):
    with _lock, _conn() as conn:
        conn.execute(
            """INSERT INTO call_logs(api_key_id, action, task_id, ip, path, status, created_at)
               VALUES(?,?,?,?,?,?,?)""",
            (api_key_id, action or "", task_id, ip or "", path or "", int(status or 0), _now()),
        )


def list_api_call_logs(limit: int = 100) -> list[dict]:
    with _lock, _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM call_logs ORDER BY id DESC LIMIT ?", (int(limit),)
        ).fetchall()
        return [dict(r) for r in rows]


# ==================== 追加式任务事件（多消费者游标） ====================
def append_mission_event(task_id: int, kind: str, actor: str = "system",
                         payload: dict | None = None, summary: str = "",
                         parent_action_id: str = "", artifact_dir: str = "",
                         content_sha256: str = "", event_id: str | None = None) -> dict:
    """追加任务事件并分配单调 cursor。

    事件只追加不覆盖；消费者通过 ``list_mission_events(after_cursor=...)``
    各自读取，不能再使用会 pop 共享列表的 take_* 作为事实来源。
    """
    if not task_id:
        raise ValueError("task_id is required")
    import uuid
    event_id = event_id or f"evt_{uuid.uuid4().hex}"
    payload_json = json.dumps(payload or {}, ensure_ascii=False, separators=(",", ":"))
    with _lock, _conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(cursor), 0) AS cursor FROM mission_events WHERE task_id=?",
            (int(task_id),),
        ).fetchone()
        cursor = int(row["cursor"] or 0) + 1
        now = _now()
        conn.execute(
            """INSERT INTO mission_events(
                task_id,event_id,cursor,kind,actor,parent_action_id,payload_json,
                summary,artifact_dir,content_sha256,created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (int(task_id), event_id, cursor, str(kind or "observation"),
             str(actor or "system"), str(parent_action_id or ""), payload_json,
             str(summary or ""), str(artifact_dir or ""),
             str(content_sha256 or ""), now),
        )
    return {
        "task_id": int(task_id), "event_id": event_id, "cursor": cursor,
        "kind": str(kind or "observation"), "actor": str(actor or "system"),
        "parent_action_id": str(parent_action_id or ""),
        "payload": payload or {}, "summary": str(summary or ""),
        "artifact_dir": str(artifact_dir or ""),
        "content_sha256": str(content_sha256 or ""), "created_at": now,
    }


def list_mission_events(task_id: int, after_cursor: int = 0,
                        limit: int = 100, kinds: list[str] | None = None) -> list[dict]:
    """按任务游标读取事件；读取不会删除事件，支持主线/影子/资产等多消费者。"""
    if not task_id:
        return []
    limit = max(1, min(int(limit or 100), 1000))
    params: list = [int(task_id), int(after_cursor or 0)]
    where = "task_id=? AND cursor>?"
    if kinds:
        marks = ",".join("?" for _ in kinds)
        where += f" AND kind IN ({marks})"
        params.extend(str(k) for k in kinds)
    params.append(limit)
    with _lock, _conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM mission_events WHERE {where} ORDER BY cursor ASC LIMIT ?",
            params,
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        try:
            item["payload"] = json.loads(item.pop("payload_json") or "{}")
        except Exception:
            item["payload"] = {}
            item.pop("payload_json", None)
        out.append(item)
    return out


def all_mission_events(task_id: int, kinds: list[str] | None = None, through_cursor: int | None = None) -> list[dict]:
    """Page through a fixed event snapshot, never silently drop events after 1000."""
    end = mission_event_cursor(task_id) if through_cursor is None else int(through_cursor)
    result, cursor = [], 0
    while cursor < end:
        batch = list_mission_events(task_id, after_cursor=cursor, limit=1000, kinds=kinds)
        if not batch:
            break
        result.extend(event for event in batch if event["cursor"] <= end)
        cursor = batch[-1]["cursor"]
    return result


def get_mission_event(task_id: int, event_id: str) -> dict | None:
    """按 event_id 获取单条事件，供按需读取原始工件的权限检查使用。"""
    with _lock, _conn() as conn:
        row = conn.execute(
            "SELECT * FROM mission_events WHERE task_id=? AND event_id=?",
            (int(task_id), str(event_id)),
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    try:
        item["payload"] = json.loads(item.pop("payload_json") or "{}")
    except Exception:
        item["payload"] = {}
        item.pop("payload_json", None)
    return item


def mission_event_cursor(task_id: int) -> int:
    with _lock, _conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(cursor), 0) AS cursor FROM mission_events WHERE task_id=?",
            (int(task_id),),
        ).fetchone()
    return int(row["cursor"] or 0)


# ==================== 本机工具能力档案 ====================
def upsert_tool_capability(tool_id: str, fingerprint: str, entrypoint: str,
                           profile: dict, status: str = "unknown",
                           source_event_ids: list[str] | None = None) -> dict:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")
    profile_json = json.dumps(profile or {}, ensure_ascii=False, separators=(",", ":"))
    events_json = json.dumps(source_event_ids or [], ensure_ascii=False)
    with _lock, _conn() as conn:
        conn.execute(
            """INSERT INTO tool_capabilities(
                tool_id,fingerprint,entrypoint,profile_json,status,source_event_ids,
                last_verified_at,created_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(tool_id,fingerprint) DO UPDATE SET
                entrypoint=excluded.entrypoint, profile_json=excluded.profile_json,
                status=excluded.status, source_event_ids=excluded.source_event_ids,
                last_verified_at=CASE WHEN excluded.status='ready'
                    THEN excluded.updated_at ELSE tool_capabilities.last_verified_at END,
                updated_at=excluded.updated_at""",
            (str(tool_id), str(fingerprint), str(entrypoint), profile_json,
             str(status or "unknown"), events_json,
             now if status == "ready" else "", now, now),
        )
        row = conn.execute(
            "SELECT * FROM tool_capabilities WHERE tool_id=? AND fingerprint=?",
            (str(tool_id), str(fingerprint)),
        ).fetchone()
    return _tool_capability_row(row)


def _tool_capability_row(row) -> dict | None:
    if not row:
        return None
    item = dict(row)
    for key in ("profile_json", "source_event_ids"):
        raw = item.pop(key, "{}" if key == "profile_json" else "[]")
        try:
            item["profile" if key == "profile_json" else "source_event_ids"] = json.loads(raw or ("{}" if key == "profile_json" else "[]"))
        except Exception:
            item["profile" if key == "profile_json" else "source_event_ids"] = {} if key == "profile_json" else []
    return item


def get_tool_capability(tool_id: str, fingerprint: str, ready_only: bool = False) -> dict | None:
    with _lock, _conn() as conn:
        query = "SELECT * FROM tool_capabilities WHERE tool_id=? AND fingerprint=?"
        params = [str(tool_id), str(fingerprint)]
        if ready_only:
            query += " AND status='ready'"
        row = conn.execute(query, params).fetchone()
    return _tool_capability_row(row)


def list_tool_capabilities(tool_id: str | None = None, status: str | None = None) -> list[dict]:
    with _lock, _conn() as conn:
        where, params = [], []
        if tool_id:
            where.append("tool_id=?"); params.append(str(tool_id))
        if status:
            where.append("status=?"); params.append(str(status))
        sql = "SELECT * FROM tool_capabilities"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY updated_at DESC, rowid DESC"
        rows = conn.execute(sql, params).fetchall()
    return [_tool_capability_row(r) for r in rows]


def create_tool_adaptation_lease(tool_id: str, fingerprint: str, task_id: int | None,
                                 budget: dict, expires_at: str, lease_id: str | None = None) -> dict:
    import uuid
    lease_id = lease_id or f"lease_{uuid.uuid4().hex}"
    now = _now()
    with _lock, _conn() as conn:
        conn.execute(
            """INSERT INTO tool_adaptation_leases(
                lease_id,tool_id,fingerprint,task_id,status,budget_json,expires_at,created_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?)""",
            (lease_id, str(tool_id), str(fingerprint), task_id, "active",
             json.dumps(budget or {}, ensure_ascii=False), str(expires_at), now, now),
        )
    return {"lease_id": lease_id, "tool_id": str(tool_id), "fingerprint": str(fingerprint),
            "task_id": task_id, "status": "active", "budget": budget or {},
            "expires_at": str(expires_at), "created_at": now}


def get_active_tool_adaptation_lease(tool_id: str, fingerprint: str) -> dict | None:
    with _lock, _conn() as conn:
        row = conn.execute(
            "SELECT * FROM tool_adaptation_leases WHERE tool_id=? AND fingerprint=? AND status='active' ORDER BY id DESC LIMIT 1",
            (str(tool_id), str(fingerprint)),
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    try: item["budget"] = json.loads(item.pop("budget_json") or "{}")
    except Exception: item["budget"] = {}; item.pop("budget_json", None)
    return item


def update_tool_adaptation_lease(lease_id: str, status: str) -> bool:
    with _lock, _conn() as conn:
        cur = conn.execute(
            "UPDATE tool_adaptation_leases SET status=?, updated_at=? WHERE lease_id=?",
            (str(status), _now(), str(lease_id)),
        )
        return cur.rowcount > 0


# ==================== 异步影子审查 ====================
def shadow_token_usage(task_id: int) -> int:
    """Account for all persisted shadow calls, including failed/expired ones."""
    with _lock, _conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(shadow_tokens),0) FROM shadow_reviews WHERE task_id=?",
            (int(task_id),),
        ).fetchone()
        return int(row[0])


def record_shadow_tokens(review_id: str, tokens: int) -> None:
    """Preserve usage even when a review expired while the model was running."""
    with _lock, _conn() as conn:
        conn.execute(
            "UPDATE shadow_reviews SET shadow_tokens=? WHERE review_id=? AND shadow_tokens IS NULL",
            (max(0, int(tokens)), str(review_id)),
        )


def create_shadow_review(task_id: int, from_cursor: int, to_cursor: int,
                         trigger: dict, review_id: str | None = None) -> dict:
    import uuid
    review_id = review_id or f"rev_{uuid.uuid4().hex}"
    now = _now()
    with _lock, _conn() as conn:
        conn.execute(
            """INSERT INTO shadow_reviews(task_id,review_id,from_cursor,to_cursor,
                trigger_json,status,output_json,created_at)
                VALUES(?,?,?,?,?,'queued','{}',?)""",
            (int(task_id), review_id, int(from_cursor), int(to_cursor),
             json.dumps(trigger or {}, ensure_ascii=False), now),
        )
    return {"task_id": int(task_id), "review_id": review_id, "from_cursor": int(from_cursor),
            "to_cursor": int(to_cursor), "trigger": trigger or {}, "status": "queued",
            "output": {}, "created_at": now}


def update_shadow_review(review_id: str, status: str, output: dict | None = None,
                         shadow_tokens: int | None = None) -> bool:
    terminal = status in ("completed", "expired", "failed", "cancelled")
    with _lock, _conn() as conn:
        cur = conn.execute(
            """UPDATE shadow_reviews SET status=?, output_json=?, shadow_tokens=?,
                completed_at=? WHERE review_id=? AND status IN ('queued','running')""",
            (str(status), json.dumps(output or {}, ensure_ascii=False), shadow_tokens,
             _now() if terminal else "", str(review_id)),
        )
        return cur.rowcount > 0


def get_shadow_review(review_id: str) -> dict | None:
    with _lock, _conn() as conn:
        row = conn.execute("SELECT * FROM shadow_reviews WHERE review_id=?", (str(review_id),)).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["trigger"] = json.loads(item.pop("trigger_json") or "{}")
    item["output"] = json.loads(item.pop("output_json") or "{}")
    return item


def merge_shadow_review_output(review_id: str, output: dict) -> bool:
    """Attach derived lock/coverage metadata without reopening a terminal review."""
    with _lock, _conn() as conn:
        cur = conn.execute(
            "UPDATE shadow_reviews SET output_json=? WHERE review_id=? AND status='completed'",
            (json.dumps(output or {}, ensure_ascii=False), str(review_id)),
        )
        return cur.rowcount == 1


def list_shadow_reviews(task_id: int, statuses: list[str] | None = None,
                         limit: int = 100) -> list[dict]:
    params: list = [int(task_id)]
    where = "task_id=?"
    if statuses:
        marks = ",".join("?" for _ in statuses)
        where += f" AND status IN ({marks})"
        params.extend(str(x) for x in statuses)
    params.append(max(1, min(int(limit or 100), 1000)))
    with _lock, _conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM shadow_reviews WHERE {where} ORDER BY id DESC LIMIT ?", params,
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        for raw, key in (("trigger_json", "trigger"), ("output_json", "output")):
            try: item[key] = json.loads(item.pop(raw) or "{}")
            except Exception: item[key] = {}; item.pop(raw, None)
        out.append(item)
    return out


def shadow_review_cursor(task_id: int) -> int:
    """仅成功完成的批次推进已消费游标；失败/过期不冒充已审查。"""
    with _lock, _conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(to_cursor),0) AS cursor FROM shadow_reviews WHERE task_id=? AND status='completed'",
            (int(task_id),),
        ).fetchone()
    return int(row["cursor"] or 0)


def create_decision_lock(task_id: int, action_id: str, reason: dict,
                         expires_at: str = "", requested_by: str = "shadow") -> dict:
    import uuid
    lock_id = f"lock_{uuid.uuid4().hex}"
    now = _now()
    with _lock, _conn() as conn:
        conn.execute(
            """INSERT INTO decision_locks(task_id,lock_id,action_id,requested_by,
                reason_json,status,expires_at,created_at,updated_at)
                VALUES(?,?,?,?,?,'requested',?,?,?)""",
            (int(task_id), lock_id, str(action_id), str(requested_by),
             json.dumps(reason or {}, ensure_ascii=False), str(expires_at), now, now),
        )
    return {"task_id": int(task_id), "lock_id": lock_id, "action_id": str(action_id),
            "requested_by": requested_by, "reason": reason or {}, "status": "requested",
            "expires_at": expires_at, "created_at": now}


def create_action(task_id: int, intent: str, payload: dict | None = None,
                  kind: str = "tool", expected: dict | None = None,
                  fingerprint: str = "", hypothesis_id: str = "",
                  action_id: str | None = None, retry_of: str = "") -> dict:
    """Create a planned action; execution must transition it explicitly."""
    import uuid
    action_id = action_id or f"act_{uuid.uuid4().hex}"
    now = _now()
    with _lock, _conn() as conn:
        conn.execute(
            """INSERT INTO mission_actions(task_id,action_id,hypothesis_id,kind,intent,
               payload_json,status,expected_json,fingerprint,retry_of,created_at)
               VALUES(?,?,?,?,?,?, 'planned',?,?,?,?)""",
            (int(task_id), str(action_id), str(hypothesis_id or ""), str(kind or "tool"),
             str(intent or ""), json.dumps(payload or {}, ensure_ascii=False),
             json.dumps(expected or {}, ensure_ascii=False), str(fingerprint or ""),
             str(retry_of or ""), now),
        )
    return get_action(task_id, action_id) or {"task_id": int(task_id), "action_id": action_id, "status": "planned"}


def get_action(task_id: int, action_id: str) -> dict | None:
    with _lock, _conn() as conn:
        row = conn.execute("SELECT * FROM mission_actions WHERE task_id=? AND action_id=?",
                           (int(task_id), str(action_id))).fetchone()
    if not row:
        return None
    item = dict(row)
    for raw, key in (("payload_json", "payload"), ("expected_json", "expected")):
        try: item[key] = json.loads(item.pop(raw) or "{}")
        except Exception: item[key] = {}; item.pop(raw, None)
    return item


def list_actions(task_id: int, statuses: list[str] | None = None, limit: int = 100) -> list[dict]:
    where, params = "task_id=?", [int(task_id)]
    if statuses:
        marks = ",".join("?" for _ in statuses)
        where += f" AND status IN ({marks})"; params.extend(str(x) for x in statuses)
    params.append(max(1, min(int(limit or 100), 1000)))
    with _lock, _conn() as conn:
        rows = conn.execute(f"SELECT * FROM mission_actions WHERE {where} ORDER BY id DESC LIMIT ?", params).fetchall()
    return [get_action(task_id, row["action_id"]) for row in rows]


def update_action(task_id: int, action_id: str, status: str) -> bool:
    allowed = {"planned", "running", "completed", "failed", "cancelled", "unknown"}
    if status not in allowed:
        raise ValueError(f"invalid action status: {status}")
    terminal = status in {"completed", "failed", "cancelled", "unknown"}
    sources = {
        "running": ("planned",), "completed": ("running",),
        "failed": ("planned", "running"), "cancelled": ("planned", "running"),
        "unknown": ("running",), "planned": (),
    }[status]
    if not sources:
        return False
    with _lock, _conn() as conn:
        marks = ",".join("?" for _ in sources)
        lock_check = ""
        if status == "running":
            lock_check = " AND NOT EXISTS (SELECT 1 FROM decision_locks l WHERE l.task_id=mission_actions.task_id AND l.action_id=mission_actions.action_id AND l.status='active')"
        cur = conn.execute(
            f"UPDATE mission_actions SET status=?, completed_at=? WHERE task_id=? AND action_id=? AND status IN ({marks}){lock_check}",
            (status, _now() if terminal else "", int(task_id), str(action_id), *sources))
        return cur.rowcount > 0


def mark_running_actions_unknown(task_id: int) -> int:
    """Recovery barrier: actions left running by a crash are never replayed silently."""
    with _lock, _conn() as conn:
        cur = conn.execute(
            "UPDATE mission_actions SET status='unknown', completed_at=? WHERE task_id=? AND status='running'",
            (_now(), int(task_id)),
        )
        return cur.rowcount


def action_blocked_by_lock(task_id: int, action_id: str) -> bool:
    with _lock, _conn() as conn:
        row = conn.execute("SELECT 1 FROM decision_locks WHERE task_id=? AND action_id=? AND status='active' LIMIT 1",
                           (int(task_id), str(action_id))).fetchone()
    return bool(row)


def init_mission_runtime(task_id: int, config: dict | None = None) -> dict:
    with _lock, _conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO mission_runtime(task_id,config_json,updated_at) VALUES(?,?,?)",
            (int(task_id), json.dumps(config or {}, ensure_ascii=False), _now()),
        )
    return get_mission_runtime(task_id)


def get_mission_runtime(task_id: int) -> dict:
    with _lock, _conn() as conn:
        row = conn.execute("SELECT * FROM mission_runtime WHERE task_id=?", (int(task_id),)).fetchone()
    if row is None:
        return {"task_id": int(task_id), "config": {}, "checkpoint": {},
                "usage": {"actions": 0, "tool_calls": 0, "tokens": 0, "model_calls": 0}}
    item = dict(row)
    item["config"] = json.loads(item.pop("config_json"))
    item["checkpoint"] = json.loads(item.pop("checkpoint_json"))
    item["usage"] = {key: item.pop(key) for key in RUNTIME_COUNTERS}
    return item


def reserve_runtime_budget(task_id: int, key: str, amount: int = 1) -> bool:
    if key not in RUNTIME_COUNTERS or type(amount) is not int or amount < 0:
        raise ValueError("invalid budget reservation")
    with _lock, _conn() as conn:
        row = conn.execute("SELECT * FROM mission_runtime WHERE task_id=?", (int(task_id),)).fetchone()
        if row is None:
            raise ValueError("runtime not initialized")
        limit = json.loads(row["config_json"]).get("budget", {}).get(key)
        if limit is not None and row[key] + amount > int(limit):
            return False
        conn.execute(f"UPDATE mission_runtime SET {key}={key}+?,updated_at=? WHERE task_id=?",
                     (amount, _now(), int(task_id)))
        return True


def configure_runtime_budget(task_id: int, budget: dict):
    """An explicit resume grants a new allowance without resetting consumed usage."""
    with _lock, _conn() as conn:
        row = conn.execute("SELECT config_json FROM mission_runtime WHERE task_id=?", (int(task_id),)).fetchone()
        if row:
            config = json.loads(row["config_json"])
            config["budget"] = budget
            conn.execute("UPDATE mission_runtime SET config_json=?,updated_at=? WHERE task_id=?",
                         (json.dumps(config), _now(), int(task_id)))


def record_model_tokens(task_id: int, tokens: int):
    with _lock, _conn() as conn:
        conn.execute("UPDATE mission_runtime SET tokens=tokens+?,updated_at=? WHERE task_id=?",
                     (max(0, int(tokens)), _now(), int(task_id)))


def save_runtime_checkpoint(task_id: int, checkpoint: dict):
    with _lock, _conn() as conn:
        conn.execute("UPDATE mission_runtime SET checkpoint_json=?,updated_at=? WHERE task_id=?",
                     (json.dumps(checkpoint, ensure_ascii=False), _now(), int(task_id)))


def reconcile_unknown_action(task_id: int, action_id: str, status: str, event_id: str) -> bool:
    """Reconciliation never executes the action; evidence must belong to this action."""
    if status not in {"completed", "failed", "cancelled"}:
        raise ValueError("invalid reconciliation status")
    with _lock, _conn() as conn:
        if not conn.execute(
            "SELECT 1 FROM mission_events WHERE task_id=? AND event_id=? AND parent_action_id=?",
            (int(task_id), str(event_id), str(action_id)),
        ).fetchone():
            return False
        cur = conn.execute(
            "UPDATE mission_actions SET status=?,completed_at=? WHERE task_id=? AND action_id=? AND status='unknown'",
            (status, _now(), int(task_id), str(action_id)),
        )
        return cur.rowcount == 1


def activate_decision_lock(task_id: int, lock_id: str) -> bool:
    """Only evidence-backed requests for a planned high-impact action can block."""
    with _lock, _conn() as conn:
        row = conn.execute(
            """SELECT l.reason_json, a.payload_json FROM decision_locks l
               JOIN mission_actions a ON a.task_id=l.task_id AND a.action_id=l.action_id
               WHERE l.task_id=? AND l.lock_id=? AND l.status='requested' AND a.status='planned'""",
            (int(task_id), str(lock_id))).fetchone()
        if not row:
            return False
        reason, payload = json.loads(row["reason_json"]), json.loads(row["payload_json"])
        review_id = reason.get("review_id")
        if review_id:
            review = conn.execute("SELECT * FROM shadow_reviews WHERE task_id=? AND review_id=? AND status='completed'",
                                  (int(task_id), str(review_id))).fetchone()
            if review is None:
                return False
            policy = json.loads(review["trigger_json"]).get("policy", {})
            recent_tests = conn.execute("SELECT COUNT(*) FROM mission_events WHERE task_id=? AND cursor>? AND kind='test'",
                                        (int(task_id), review["to_cursor"])).fetchone()[0]
            if recent_tests > policy.get("max_staleness_events", 10):
                return False
        evidence = reason.get("evidence_ids")
        if payload.get("impact") != "high" or not isinstance(evidence, list) or not evidence:
            return False
        for event_id in evidence:
            if not conn.execute("SELECT 1 FROM mission_events WHERE task_id=? AND event_id=?",
                                (int(task_id), str(event_id))).fetchone():
                return False
        conn.execute("UPDATE decision_locks SET status='active', updated_at=? WHERE task_id=? AND lock_id=?",
                     (_now(), int(task_id), str(lock_id)))
        return True


def resolve_decision_lock(task_id: int, lock_id: str, resolution_event_id: str) -> bool:
    """Require a task-local resolution event; time passing never implies consent."""
    with _lock, _conn() as conn:
        if not conn.execute("SELECT 1 FROM mission_events WHERE task_id=? AND event_id=?",
                            (int(task_id), str(resolution_event_id))).fetchone():
            return False
        cur = conn.execute(
            """UPDATE decision_locks SET status='resolved', resolution_event_id=?, updated_at=?
               WHERE task_id=? AND lock_id=? AND status IN ('requested','active')""",
            (str(resolution_event_id), _now(), int(task_id), str(lock_id)))
        return cur.rowcount > 0


def list_decision_locks(task_id: int, statuses: list[str] | None = None) -> list[dict]:
    where, params = "task_id=?", [int(task_id)]
    if statuses:
        marks = ",".join("?" for _ in statuses)
        where += f" AND status IN ({marks})"
        params.extend(statuses)
    with _lock, _conn() as conn:
        rows = conn.execute(f"SELECT * FROM decision_locks WHERE {where} ORDER BY id DESC", params).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        try: item["reason"] = json.loads(item.pop("reason_json") or "{}")
        except Exception: item["reason"] = {}; item.pop("reason_json", None)
        out.append(item)
    return out


# ==================== 假设与发现 ====================
def upsert_hypothesis(task_id: int, hypothesis_id: str, claim: str, status: str,
                      evidence_ids: list[str] | None = None, reason: str = "") -> dict:
    now = _now()
    with _lock, _conn() as conn:
        existing = conn.execute(
            "SELECT version FROM mission_hypotheses WHERE task_id=? AND hypothesis_id=?",
            (int(task_id), str(hypothesis_id)),
        ).fetchone()
        version = int(existing["version"] or 0) + 1 if existing else 1
        conn.execute(
            """INSERT INTO mission_hypotheses(task_id,hypothesis_id,claim,status,version,evidence_json,reason,updated_at)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(task_id,hypothesis_id) DO UPDATE SET claim=excluded.claim,
                 status=excluded.status, version=excluded.version,
                 evidence_json=excluded.evidence_json, reason=excluded.reason,
                 updated_at=excluded.updated_at""",
            (int(task_id), str(hypothesis_id), str(claim or ""), str(status or "open"),
             version, json.dumps(evidence_ids or [], ensure_ascii=False), str(reason or ""), now),
        )
        row = conn.execute(
            "SELECT * FROM mission_hypotheses WHERE task_id=? AND hypothesis_id=?",
            (int(task_id), str(hypothesis_id)),
        ).fetchone()
    item = dict(row)
    try: item["evidence_ids"] = json.loads(item.pop("evidence_json") or "[]")
    except Exception: item["evidence_ids"] = []; item.pop("evidence_json", None)
    return item


def list_hypotheses(task_id: int, statuses: list[str] | None = None) -> list[dict]:
    where, params = "task_id=?", [int(task_id)]
    if statuses:
        marks = ",".join("?" for _ in statuses)
        where += f" AND status IN ({marks})"; params.extend(statuses)
    with _lock, _conn() as conn:
        rows = conn.execute(f"SELECT * FROM mission_hypotheses WHERE {where} ORDER BY updated_at DESC", params).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        try: item["evidence_ids"] = json.loads(item.pop("evidence_json") or "[]")
        except Exception: item["evidence_ids"] = []; item.pop("evidence_json", None)
        out.append(item)
    return out


def upsert_finding(task_id: int, finding_id: str, title: str, status: str = "uncertain",
                   severity: str = "", evidence_ids: list[str] | None = None,
                   verification: dict | None = None, report_refs: list[str] | None = None) -> dict:
    from finding_policy import evaluate, OBSERVATION_TITLES
    status, severity, verification = evaluate(int(task_id), title, status, severity,
                                               evidence_ids or [], verification or {})
    kind = verification.get("kind")
    if status == "informational" and kind in OBSERVATION_TITLES:
        title = OBSERVATION_TITLES[kind]
    elif status == "confirmed" and kind == "sensitive_file":
        title = "敏感文件内容可被读取"
    now = _now()
    with _lock, _conn() as conn:
        conn.execute(
            """INSERT INTO mission_findings(task_id,finding_id,title,status,severity,evidence_json,verification_json,report_refs,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(task_id,finding_id) DO UPDATE SET title=excluded.title,
                 status=excluded.status, severity=excluded.severity,
                 evidence_json=excluded.evidence_json, verification_json=excluded.verification_json,
                 report_refs=excluded.report_refs, updated_at=excluded.updated_at""",
            (int(task_id), str(finding_id), str(title or ""), str(status or "uncertain"),
             str(severity or ""), json.dumps(evidence_ids or [], ensure_ascii=False),
             json.dumps(verification or {}, ensure_ascii=False),
             json.dumps(report_refs or [], ensure_ascii=False), now),
        )
        row = conn.execute(
            "SELECT * FROM mission_findings WHERE task_id=? AND finding_id=?",
            (int(task_id), str(finding_id)),
        ).fetchone()
    item = dict(row)
    for raw, key, fallback in (("evidence_json", "evidence_ids", []), ("verification_json", "verification", {}), ("report_refs", "report_refs", [])):
        try: item[key] = json.loads(item.pop(raw) or json.dumps(fallback))
        except Exception: item[key] = fallback; item.pop(raw, None)
    return item


def list_findings(task_id: int, statuses: list[str] | None = None) -> list[dict]:
    where, params = "task_id=?", [int(task_id)]
    if statuses:
        marks = ",".join("?" for _ in statuses)
        where += f" AND status IN ({marks})"; params.extend(statuses)
    with _lock, _conn() as conn:
        rows = conn.execute(f"SELECT * FROM mission_findings WHERE {where} ORDER BY updated_at DESC", params).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        for raw, key, fallback in (("evidence_json", "evidence_ids", []), ("verification_json", "verification", {}), ("report_refs", "report_refs", [])):
            try: item[key] = json.loads(item.pop(raw) or json.dumps(fallback))
            except Exception: item[key] = fallback; item.pop(raw, None)
        out.append(item)
    return out


# 初始化
init_db()

# 内置场景种子（幂等 upsert：新环境插入，已存在则同步最新提示词）
_BUILTIN_SCENES = [
        ("企业自测", "授权范围内的企业安全自测，无测试限制，完整攻击链",
         "【任务场景：企业安全自测（授权范围内，无测试限制）】\n"
         "本场景为授权范围内的企业安全自测项目，甲方已签署授权协议，允许对指定范围内的系统进行完整安全评估。\n"
         "■ 测试范围与边界：\n"
         "- 目标以任务参数为准；授权范围内可自由测试，无方法限制\n"
         "- 允许完整攻击链：信息收集→指纹识别→漏洞探测→漏洞利用→权限提升→内网横向（若在范围内）\n"
         "- 自动化工具（nmap/dirsearch/sqlmap 等）与手动验证结合\n"
         "■ 测试风格：\n"
         "- 以「资产梳理 + 高危漏洞完整验证」为核心目标，产出可复现的漏洞证据\n"
         "- 信息收集要全面：端口、服务、版本、Web 指纹、目录、API 端点\n"
         "- 每个漏洞必须给出可复现的 PoC（命令 + 响应证据）\n"
         "■ 报告要求：\n"
         "- 漏洞按风险分级（高/中/低），说明影响面与修复建议\n"
         "- 附完整证据链，便于甲方复现验证\n"
         "■ 注意事项：\n"
         "- 即使授权也不执行破坏性操作（数据删除/勒索类）\n"
         "- 不触碰生产敏感数据（个人隐私）除非验证必要"),
        ("SRC挖掘", "SRC 众测场景，测试细腻，善于发现非常规与逻辑漏洞",
         "【任务场景：SRC 众测漏洞挖掘】\n"
         "本场景为 SRC（安全应急响应中心）众测项目，奖励与漏洞质量、独特性挂钩。\n"
         "■ 核心目标：\n"
         "- 在合法范围内深度挖掘，追求「非常规漏洞」与「高质量漏洞」，而非大面积撒网\n"
         "- 重点方向：业务逻辑漏洞（越权/水平垂直越权/IDOR）、支付逻辑（金额篡改/优惠券/重复支付）、"
         "验证码与登录绕过、接口未授权、信息泄露（接口数据遍历）、SSRF、批量操作缺陷、URL 跳转等\n"
         "■ 测试风格（细腻、克制）：\n"
         "- 避免粗暴批量扫描（高频请求易触发 WAF/风控/封禁 IP）\n"
         "- 优先手工精细化验证：逐参数测试、观察业务响应差异、构造边界条件\n"
         "- 探测节奏放缓，必要时对请求去特征化（适当速率限制）\n"
         "■ 报告要求：\n"
         "- 每漏洞：触发条件、复现步骤、影响范围、危害评级、修复建议\n"
         "- 突出漏洞对业务的实际影响与价值\n"
         "■ 注意事项：\n"
         "- 只在授权范围内测试；不下载/不外传用户数据\n"
         "- 数据泄露类漏洞验证即可，严禁批量拉取真实数据"),
        ("攻防对抗", "攻防演练场景，测试隐蔽、规避检测，擅长 bypass",
         "【任务场景：红蓝攻防演练（对抗环境）】\n"
         "本场景为攻防演练，目标环境部署防守方（蓝队）与安全设备（WAF/EDR/IDS/蜜罐）。\n"
         "■ 核心目标：\n"
         "- 在「被发现」与「完成任务」之间权衡，擅长规避检测与绕过安全设备\n"
         "- 低噪音优先：避免高频探测、避免特征明显 payload、控制请求速率\n"
         "- 擅长绕过：WAF 绕过（编码/大小写/分块传输）、EDR 规避（利用合法进程/白名单工具）、"
         "流量伪装（利用正常业务请求）\n"
         "- 被蓝队发现后快速调整策略（换入口/换手法/降速）\n"
         "■ 测试风格：\n"
         "- 侦察阶段：低速、低频、伪装成正常业务流量，避免触发告警规则\n"
         "- 利用阶段：最小化利用，快速提取所需信息即收敛，不重复触发告警\n"
         "- 优先利用已有凭据与合法渠道，减少暴力探测\n"
         "■ 注意事项：\n"
         "- 不破坏防守方设备；不进行可能瘫痪目标的攻击\n"
         "- 尊重演练规则，不搞破坏性 DoS"),
        ("CTF模式", "CTF 竞赛场景，优先使用 CTF 相关知识解题",
         "【任务场景：CTF 竞赛（解题模式）】\n"
         "本场景为 CTF（Capture The Flag）竞赛题目，目标是获取 flag（通常形如 flag{...} / ctf{...}），拿到即胜利。\n"
         "■ 决策原则（根据现场信息自行判断，不预设固定步骤）：\n"
         "- 信息优先：优先做信息密度最高、成本最低的观察——主页原文、响应头、报错信息、页面注释、"
         "源码类入口（如 .phps/.bak/.git/备份文件等）；根据观察到的东西判断考点，再决定下一步。\n"
         "- 证据驱动：拿到源码或关键证据时，先读它、从证据反推考点并构造针对性请求，单发验证；"
         "只有证据不足时才考虑扩大探测面，目录/口令爆破等重开销动作宜在确有必要时进行。\n"
         "- 克制开销：默认低频小批量；确需重复/批量请求时一次性脚本化完成，不做散弹式手工重试。\n"
         "- 环境失效判定：若此前已有正常响应（如 200），近期却全路径 404/超时，先少量复核，确认为环境失效后果断收尾，不空耗轮次。\n"
         "■ 参考考点（提示，非必走流程）：文件包含、命令注入、反序列化、SSTI、SQL 注入、XXE、上传绕过、"
         "JWT/会话伪造、源码泄露；Misc 常见编码与隐写。\n"
         "■ 报告要求：记录解题步骤与最终 flag；未解出时如实说明已确认事实与受阻原因。"),
]

for _name, _desc, _prompt in _BUILTIN_SCENES:
    _existing = None
    with _lock, _conn() as _conn2:
        _r = _conn2.execute("SELECT id FROM scenes WHERE name=?", (_name,)).fetchone()
        if _r:
            _existing = _r["id"]
    if _existing:
        with _lock, _conn() as _conn2:
            _conn2.execute(
                "UPDATE scenes SET description=?, prompt=?, updated_at=? WHERE id=?",
                (_desc, _prompt, _now(), _existing),
            )
    else:
        create_scene(_name, _desc, _prompt, is_builtin=True)


# ==================== 配置迁移（.env → settings 表） ====================
# 配置唯一权威源改为 DB settings 表；.env 仅作首次引导。
# 已知配置键白名单（全量 DB 化，含 Agent 角色动态生成键）
_CONFIG_KEYS = [
    # 全局模型
    "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL",
    # 路径
    "TOOLS_ROOT_DIR", "LOG_FILE_PATH", "REPORT_FILE_PATH", "UI_LOG_FILE_PATH",
    # RAG Embedding
    "EMBEDDING_BASE_URL", "EMBEDDING_API_KEY", "EMBEDDING_MODEL",
    "RAG_EMBEDDING_ENABLED",
    # 鉴权 / 调试
    "AUTH_PASSWORD", "DEBUG_THINK_BUG",
    # Agent 角色（内置 + 用户自定义）
    "STRATEGIST_MODEL", "STRATEGIST_API_KEY", "STRATEGIST_BASE_URL",
    "DEPUTY_MODEL", "DEPUTY_API_KEY", "DEPUTY_BASE_URL",
    "OPERATOR_MODEL", "OPERATOR_API_KEY", "OPERATOR_BASE_URL",
    "INSPECTOR_MODEL", "INSPECTOR_API_KEY", "INSPECTOR_BASE_URL",
    "HTML_REPORTER_MODEL", "HTML_REPORTER_API_KEY", "HTML_REPORTER_BASE_URL",
]


def seed_settings_from_env(env_data: dict | None = None) -> int:
    """幂等迁移：DB settings 为空时，把 .env 中已知配置键导入 DB。

    返回导入的键数量。env_data 为 None 时自动从项目根 .env 读取。
    已存在的键不覆盖（DB 优先）。
    """
    if env_data is None:
        env_data = {}
        env_path = Path(__file__).resolve().parent / ".env"
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env_data[k.strip()] = v.strip()
    imported = 0
    with _lock, _conn() as conn:
        for key in _CONFIG_KEYS:
            val = env_data.get(key)
            if val is None or not str(val).strip():
                continue
            row = conn.execute(
                "SELECT 1 FROM settings WHERE key=?", (key,)
            ).fetchone()
            if row:
                continue
            conn.execute(
                "INSERT INTO settings(key, value, updated_at) VALUES(?,?,?)",
                (key, json.dumps(str(val).strip(), ensure_ascii=False), _now()),
            )
            imported += 1
        conn.commit()
    return imported
