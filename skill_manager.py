# skill_manager.py - Skill 系统
# 用户可以随时增删 skill、激活/关闭 skill；已激活的 skill 内容会注入 Agent 的 system prompt，增强 Agent 能力。
#
# 存储方式（统一为 Claude 公开的 Skill 目录格式）：
#   skills/<name>/SKILL.md        # front matter(name/title/description) + 正文
#   skills/<name>/scripts/...     # 可选：技能附带脚本（Python/Shell 等，可被 Agent 调用）
#   skills/<name>.md              # 兼容旧式：单文件 skill（front matter + 正文）
#
# 文件是权威来源：scan_skills_dir() 未入库自动入库，已存在则更新内容（enabled 状态以数据库为准）。
import json
import re
import shutil
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
SKILLS_DIR = BASE_DIR / "skills"
SKILLS_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "skills.db"

# 所有 SQLite 操作共享同一把锁，保证线程安全
_lock = threading.Lock()

# skill 名：英文+下划线
_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def _safe_script_name(name: str) -> str:
    """脚本文件名白名单：仅允许字母数字 _ - .，防止路径穿越。"""
    name = Path(name).name
    name = re.sub(r"[^A-Za-z0-9_.\-]", "_", name)
    return name or "script.txt"


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """解析 --- front matter --- 与正文。无 front matter 时整文件为正文。"""
    fm = {}
    content = text
    if text.lstrip().startswith("---"):
        lines = text.splitlines()
        end = None
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end = i
                break
        if end is not None:
            fm_lines = lines[1:end]
            content = "\n".join(lines[end + 1:]).strip()
            for line in fm_lines:
                if ":" not in line:
                    continue
                key, _, val = line.partition(":")
                key = key.strip().lower()
                val = val.strip().strip('"').strip("'")
                fm[key] = val
    return fm, content


def _parse_md_skill(file_path: Path) -> dict:
    """解析旧式 skills/*.md：front matter(title/description/enabled) + 正文。"""
    text = file_path.read_text(encoding="utf-8")
    fm, content = _parse_frontmatter(text)
    enabled = 1
    if "enabled" in fm:
        enabled = 1 if fm["enabled"].lower() in ("1", "true", "yes", "on") else 0
    return {
        "title": fm.get("title"),
        "description": fm.get("description"),
        "enabled": enabled,
        "content": content,
        "scripts": [],
    }


def _parse_claude_skill_dir(skill_dir: Path) -> Optional[dict]:
    """解析 Claude 公开格式 skills/<name>/SKILL.md（含可选 scripts/ 目录）。"""
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return None
    text = skill_md.read_text(encoding="utf-8")
    fm, content = _parse_frontmatter(text)
    scripts = []
    scripts_dir = skill_dir / "scripts"
    if scripts_dir.is_dir():
        for f in sorted(scripts_dir.rglob("*")):
            if f.is_file():
                scripts.append(f.relative_to(skill_dir).as_posix())
    return {
        "title": fm.get("title"),
        "description": fm.get("description"),
        "content": content,
        "scripts": scripts,
    }


class SkillManager:
    """Skill 管理器：Claude 公开目录格式 + SQLite 持久化（enabled 状态）。"""

    def __init__(self):
        self._init_db()
        # 启动时自动扫描 skills/ 目录，导入/更新文件式 skill
        self.scan_skills_dir()

    # ---------- 内部 ----------
    def _init_db(self):
        with _lock, _conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS skills (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL,
                    title TEXT DEFAULT '',
                    description TEXT DEFAULT '',
                    content TEXT DEFAULT '',
                    scripts TEXT DEFAULT '[]',   -- JSON: 相对 skill 目录的脚本路径数组
                    enabled INTEGER DEFAULT 1,   -- 1激活 0关闭
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_skills_name ON skills(name)")
            # 迁移: 老库补 scripts 列
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(skills)").fetchall()}
            if "scripts" not in cols:
                conn.execute("ALTER TABLE skills ADD COLUMN scripts TEXT DEFAULT '[]'")

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict:
        d = dict(row)
        try:
            d["scripts"] = json.loads(d.get("scripts") or "[]")
        except Exception:
            d["scripts"] = []
        return d

    @staticmethod
    def _skill_md_text(name: str, title: str, description: str, content: str) -> str:
        lines = ["---", f"name: {name}"]
        if title:
            lines.append(f"title: {title}")
        if description:
            lines.append(f"description: {description}")
        lines.append("---")
        return "\n".join(lines) + "\n\n" + (content or "")

    def _write_skill_md(self, skill_dir: Path, name: str, title: str, description: str, content: str):
        (skill_dir / "SKILL.md").write_text(
            self._skill_md_text(name, title, description, content), encoding="utf-8"
        )

    # ---------- 基础 CRUD ----------
    def list_skills(self) -> list[dict]:
        """返回所有 skill（含 enabled 状态与 scripts 列表）。"""
        with _lock, _conn() as conn:
            rows = conn.execute("SELECT * FROM skills ORDER BY id ASC").fetchall()
            return [self._row_to_dict(r) for r in rows]

    def get_skill(self, name: str) -> Optional[dict]:
        """按名称获取单个 skill，不存在返回 None。"""
        with _lock, _conn() as conn:
            r = conn.execute("SELECT * FROM skills WHERE name=?", (name,)).fetchone()
            return self._row_to_dict(r) if r else None

    def create_skill(self, name: str, title: str = None, description: str = "",
                     content: str = "", enabled: bool = True,
                     script_files: list = None) -> int:
        """创建 skill（写 Claude 目录格式 + 入库），返回新记录 id。

        script_files: 可选 [(文件名, bytes), ...]，保存到 skills/<name>/scripts/。
        """
        name = (name or "").strip()
        if not _NAME_RE.fullmatch(name):
            raise ValueError(f"skill 名只能包含英文和下划线: {name!r}")

        # 写文件夹（SKILL.md + scripts/）
        skill_dir = SKILLS_DIR / name
        skill_dir.mkdir(parents=True, exist_ok=True)
        self._write_skill_md(skill_dir, name, title if title is not None else name,
                             description or "", content or "")
        scripts = []
        if script_files:
            scripts_dir = skill_dir / "scripts"
            scripts_dir.mkdir(exist_ok=True)
            for fname, data in script_files:
                safe = _safe_script_name(fname)
                (scripts_dir / safe).write_bytes(data)
                scripts.append(f"scripts/{safe}")

        with _lock, _conn() as conn:
            exists = conn.execute("SELECT id FROM skills WHERE name=?", (name,)).fetchone()
            if exists:
                raise ValueError(f"skill 已存在: {name}")
            cur = conn.execute(
                "INSERT INTO skills(name, title, description, content, scripts, enabled, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (name, title if title is not None else name, description or "",
                 content or "", json.dumps(scripts, ensure_ascii=False),
                 1 if enabled else 0, _now(), _now()),
            )
            return cur.lastrowid

    def update_skill(self, name: str, **fields):
        """更新 skill 的 title/description/content/enabled（同步写回 SKILL.md）。"""
        allowed = {"title", "description", "content", "enabled"}
        sets, values = [], []
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "enabled":
                v = 1 if v else 0
            sets.append(f"{k}=?")
            values.append(v)
        if not sets:
            return
        values.append(_now())
        with _lock, _conn() as conn:
            conn.execute(
                f"UPDATE skills SET {', '.join(sets)}, updated_at=? WHERE name=?",
                (*values, name),
            )
        # 同步写回 SKILL.md（若存在目录）
        skill_dir = SKILLS_DIR / name
        if skill_dir.is_dir() and (skill_dir / "SKILL.md").is_file():
            cur = self.get_skill(name)
            if cur:
                self._write_skill_md(skill_dir, name, cur["title"], cur["description"], cur["content"])

    def delete_skill(self, name: str):
        """删除 skill：移除目录（安全限制在 skills/ 内）并删除数据库记录。"""
        with _lock, _conn() as conn:
            conn.execute("DELETE FROM skills WHERE name=?", (name,))
        target = (SKILLS_DIR / name).resolve()
        if target.is_dir() and str(target).startswith(str(SKILLS_DIR.resolve())):
            shutil.rmtree(target, ignore_errors=True)
        else:
            legacy = SKILLS_DIR / f"{name}.md"
            if legacy.exists():
                legacy.unlink(missing_ok=True)

    # ---------- 激活/关闭 ----------
    def set_enabled(self, name: str, enabled: bool):
        """激活(True)/关闭(False) skill。"""
        with _lock, _conn() as conn:
            conn.execute(
                "UPDATE skills SET enabled=?, updated_at=? WHERE name=?",
                (1 if enabled else 0, _now(), name),
            )

    def get_active_skill_names(self) -> list[str]:
        """返回所有已激活 skill 的名称列表。"""
        with _lock, _conn() as conn:
            rows = conn.execute(
                "SELECT name FROM skills WHERE enabled=1 ORDER BY id ASC"
            ).fetchall()
            return [r["name"] for r in rows]

    def get_active_skills_content(self) -> str:
        """返回所有已激活 skill 的格式化文本（含脚本路径提示），用于注入 Agent system prompt。"""
        with _lock, _conn() as conn:
            rows = conn.execute(
                "SELECT * FROM skills WHERE enabled=1 ORDER BY id ASC"
            ).fetchall()
        if not rows:
            return ""
        parts = ["【已启用的技能】"]
        for r in rows:
            d = self._row_to_dict(r)
            parts.append(f"{d['name']}: {d['title'] or ''}")
            if d.get("description"):
                parts.append(f"简介: {d['description']}")
            parts.append(d["content"] or "")
            if d.get("scripts"):
                parts.append("【该技能附带以下脚本，需要时可直接用 execution_tool 以绝对路径调用】")
                for rel in d["scripts"]:
                    parts.append(str((SKILLS_DIR / d["name"] / rel).resolve()))
        return "\n\n".join(parts).strip()

    # ---------- 文件式 skill ----------
    def scan_skills_dir(self):
        """扫描 skills/ 目录：
        1) Claude 公开格式 skills/<name>/SKILL.md（含 scripts/）
        2) 旧式 skills/*.md 单文件
        文件为准；enabled 状态：目录式以数据库现有值保持，旧式以 front matter 为准。
        """
        # 1. 目录式（Claude 公开格式）
        for d in sorted(SKILLS_DIR.iterdir()):
            if not d.is_dir():
                continue
            data = _parse_claude_skill_dir(d)
            if data is None:
                continue
            name = d.name
            if not _NAME_RE.fullmatch(name):
                continue
            self._upsert_from_file(name, data, keep_enabled=True)
        # 2. 旧式单文件
        for f in sorted(SKILLS_DIR.glob("*.md")):
            name = f.stem
            if not _NAME_RE.fullmatch(name):
                continue
            data = _parse_md_skill(f)
            self._upsert_from_file(name, data, keep_enabled=False)

    def _upsert_from_file(self, name: str, data: dict, keep_enabled: bool):
        scripts_json = json.dumps(data.get("scripts") or [], ensure_ascii=False)
        with _lock, _conn() as conn:
            exists = conn.execute("SELECT id, enabled FROM skills WHERE name=?", (name,)).fetchone()
            if not exists:
                conn.execute(
                    "INSERT INTO skills(name, title, description, content, scripts, enabled, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (name, data.get("title") or name, data.get("description") or "",
                     data.get("content") or "", scripts_json,
                     1 if data.get("enabled", 1) else 0, _now(), _now()),
                )
            else:
                if keep_enabled:
                    conn.execute(
                        "UPDATE skills SET title=?, description=?, content=?, scripts=?, updated_at=? WHERE name=?",
                        (data.get("title") or name, data.get("description") or "",
                         data.get("content") or "", scripts_json, _now(), name),
                    )
                else:
                    conn.execute(
                        "UPDATE skills SET title=?, description=?, content=?, scripts=?, enabled=?, updated_at=? WHERE name=?",
                        (data.get("title") or name, data.get("description") or "",
                         data.get("content") or "", scripts_json,
                         1 if data.get("enabled", 1) else 0, _now(), name),
                    )


# 模块级单例；导入即建表并自动扫描 skills/ 目录
skill_manager = SkillManager()
