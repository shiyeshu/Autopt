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
import time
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
    """解析 --- front matter --- 与正文。无 front matter 时整文件为正文。

    支持 YAML 折叠块语法（description: >- / | 等多行值），
    用 PyYAML 解析 front matter；失败时回退简易解析。
    description 为空时回退到正文首个非空段落（供界面显示简介）。
    """
    fm = {}
    content = text
    if not text.lstrip().startswith("---"):
        # 无 front matter：尝试从正文提取简介
        fm["description"] = _extract_desc_from_body(content)
        return fm, content

    lines = text.splitlines()
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return fm, content
    fm_text = "\n".join(lines[1:end])
    content = "\n".join(lines[end + 1:]).strip()

    # 优先 PyYAML 完整解析（支持折叠块/多行值/注释）
    try:
        import yaml as _yaml
        parsed = _yaml.safe_load(fm_text)
        if isinstance(parsed, dict):
            for k, v in parsed.items():
                if v is None:
                    continue
                key = str(k).strip().lower()
                val = str(v).strip()
                if key == "description" and not val:
                    continue  # 空描述不覆盖，稍后回退正文
                fm[key] = val
            if not fm.get("description"):
                fm["description"] = _extract_desc_from_body(content)
            return fm, content
    except Exception:
        pass

    # 回退：简易 key: value 逐行解析
    for line in fm_text.splitlines():
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        key = key.strip().lower()
        val = val.strip().strip('"').strip("'")
        if key == "description" and not val:
            continue
        fm[key] = val
    if not fm.get("description"):
        fm["description"] = _extract_desc_from_body(content)
    return fm, content


def _extract_desc_from_body(body: str, max_len: int = 120) -> str:
    """从正文提取简介：取第一个非空正文段落（跳过标题/代码块）。"""
    if not body or not body.strip():
        return ""
    for para in body.splitlines():
        p = para.strip()
        if not p:
            continue
        if p.startswith("#"):
            continue
        if p.startswith("```"):
            continue
        # 去掉行内 Markdown 符号，取纯文本
        clean = re.sub(r"[*_`#>\-]", "", p).strip()
        if len(clean) >= 4:
            return clean[:max_len]
    return ""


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

    def get_skill_index(self) -> str:
        """返回激活 skill 的名称+简介索引（供指挥官/副官常驻注入，节省 token）。"""
        with _lock, _conn() as conn:
            rows = conn.execute(
                "SELECT name, title, description FROM skills WHERE enabled=1 ORDER BY id ASC"
            ).fetchall()
        if not rows:
            return ""
        parts = ["【已启用的技能索引（需要时可用 get_skill_content 工具获取完整正文）】"]
        for r in rows:
            name = r["name"]
            title = r["title"] or name
            desc = (r["description"] or "").strip()
            parts.append(f"- {name}: {title}" + (f" — {desc[:80]}" if desc else ""))
        return "\n".join(parts)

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

    # ---------- 导入（zip / 文件夹） ----------
    def _unique_name(self, name: str) -> str:
        """若 skill 名已存在，返回 原名+随机后缀（不覆盖同名）。"""
        name = (name or "").strip()
        if not _NAME_RE.fullmatch(name):
            name = re.sub(r"[^A-Za-z0-9_]", "_", name).strip("_") or "skill"
        if self.get_skill(name) is None and not (SKILLS_DIR / name).exists():
            return name
        import random
        import string
        for _ in range(20):
            suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
            cand = f"{name}_{suffix}"
            if self.get_skill(cand) is None and not (SKILLS_DIR / cand).exists():
                return cand
        return f"{name}_{int(time.time())}"

    def _safe_zip_path(self, entry_path: str) -> Optional[Path]:
        """zip 条目路径安全校验（防 zip-slip）：返回解压目标绝对路径，非法返回 None。"""
        name = entry_path.replace("\\", "/")
        p = Path(name)
        if p.is_absolute() or ".." in p.parts:
            return None
        return p

    def import_skills_from_zip(self, zip_bytes: bytes) -> dict:
        """从 zip 字节导入一个或多个 skill。

        兼容结构：
        - <name>/SKILL.md (+ scripts/)        单 skill 目录
        - skills/<name>/SKILL.md               Claude 标准目录
        - <name>.md                            旧式单文件
        同名不覆盖：自动生成 原名+随机后缀。
        返回 {"imported": N, "renamed": M, "skipped": K}
        """
        import io
        import zipfile

        results = {"imported": 0, "renamed": 0, "skipped": 0}
        try:
            zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
        except zipfile.BadZipFile:
            raise ValueError("不是有效的 zip 文件")

        # 收集条目：安全路径 → (原始名, bytes)
        entries: dict[str, bytes] = {}
        for info in zf.infolist():
            rel = self._safe_zip_path(info.filename)
            if rel is None or info.is_dir():
                continue
            entries[rel.as_posix()] = zf.read(info.filename)

        # 结构识别
        # skills/<name>/...  → 剥离 skills/ 前缀
        def _strip_skills_prefix(rel: str) -> str:
            parts = rel.split("/")
            if parts and parts[0] == "skills":
                return "/".join(parts[1:])
            return rel

        # 按顶层目录（或单文件）分组
        groups: dict[str, dict[str, bytes]] = {}  # name -> {rel_path: bytes}
        for rel, data in entries.items():
            stripped = _strip_skills_prefix(rel)
            parts = stripped.split("/")
            if len(parts) == 1 and parts[0].endswith(".md"):
                # 旧式单文件 <name>.md
                name = parts[0][:-3]
                groups.setdefault(name, {})[parts[0]] = data
            elif len(parts) >= 2:
                name = parts[0]
                groups.setdefault(name, {})[stripped] = data

        for orig_name, files in groups.items():
            try:
                skill_dir_files = self._import_skill_files(orig_name, files)
                results["imported"] += 1
                if skill_dir_files.get("renamed"):
                    results["renamed"] += 1
            except Exception:
                results["skipped"] += 1
        return results

    def import_skills_from_files(self, files: list[tuple[str, bytes]]) -> dict:
        """从文件列表导入（文件夹上传场景）。

        files: [(相对路径, bytes), ...]，路径形如 <name>/SKILL.md 或 skills/<name>/... 或 <name>.md。
        返回 {"imported": N, "renamed": M, "skipped": K}
        """
        results = {"imported": 0, "renamed": 0, "skipped": 0}
        entries: dict[str, bytes] = {}
        for rel, data in files:
            rel = rel.replace("\\", "/").lstrip("/")
            p = Path(rel)
            if p.is_absolute() or ".." in p.parts:
                continue
            entries[rel] = data

        groups: dict[str, dict[str, bytes]] = {}
        for rel, data in entries.items():
            stripped = rel
            parts = rel.split("/")
            if parts and parts[0] == "skills":
                stripped = "/".join(parts[1:])
                parts = stripped.split("/")
            if len(parts) == 1 and parts[0].endswith(".md"):
                name = parts[0][:-3]
                groups.setdefault(name, {})[parts[0]] = data
            elif len(parts) >= 2:
                name = parts[0]
                groups.setdefault(name, {})[stripped] = data

        for orig_name, files_map in groups.items():
            try:
                info = self._import_skill_files(orig_name, files_map)
                results["imported"] += 1
                if info.get("renamed"):
                    results["renamed"] += 1
            except Exception:
                results["skipped"] += 1
        return results

    def _import_skill_files(self, orig_name: str, files: dict[str, bytes]) -> dict:
        """把一组文件按 skill 目录格式写入 skills/，并入库。

        files: {相对路径: bytes}，路径可能含顶层目录名（如 "my_skill/SKILL.md"）
               或已剥离（"SKILL.md"、"scripts/a.py"）。同名自动改名。
        返回 {"renamed": bool}
        """
        target_name = self._unique_name(orig_name)
        renamed = target_name != orig_name

        # 归一化：剥离各文件路径中与顶层名相同的前缀段
        norm: dict[str, bytes] = {}
        for rel, data in files.items():
            parts = rel.replace("\\", "/").split("/")
            if parts and parts[0] == orig_name:
                parts = parts[1:]
            norm["/".join(parts)] = data

        skill_md = norm.get("SKILL.md")
        if skill_md is None:
            for k, v in norm.items():
                if k.endswith(".md"):
                    skill_md = v
                    break
        if skill_md is None:
            raise ValueError(f"缺少 SKILL.md: {orig_name}")

        text = skill_md.decode("utf-8", errors="replace")
        fm, content = _parse_frontmatter(text)
        title = fm.get("title") or orig_name
        description = fm.get("description") or ""

        skill_dir = SKILLS_DIR / target_name
        skill_dir.mkdir(parents=True, exist_ok=True)
        self._write_skill_md(skill_dir, target_name, title, description, content)

        scripts = []
        for rel, data in norm.items():
            if rel == "SKILL.md":
                continue
            if rel.endswith(".md") and "/" not in rel:
                continue  # 旧式单文件本身
            safe = _safe_script_name(rel)
            out = skill_dir / safe
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
            scripts.append(safe.replace("\\", "/"))

        with _lock, _conn() as conn:
            conn.execute(
                "INSERT INTO skills(name, title, description, content, scripts, enabled, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (target_name, title, description, content,
                 json.dumps(scripts, ensure_ascii=False),
                 1, _now(), _now()),
            )
        return {"renamed": renamed}


# 模块级单例；导入即建表并自动扫描 skills/ 目录
skill_manager = SkillManager()
