# config.py (支持 base_url)
# 架构3：配置集中化 —— 所有路径基于 PROJECT_ROOT 计算。
# 配置源：DB settings 表为唯一权威源；.env 仅作首次引导（首次启动迁移后不再读取）。
import os
from pathlib import Path
from dotenv import load_dotenv


def _load_db_settings() -> dict:
    """从 DB settings 表读取全部配置；失败时返回空（首次部署 DB 未就绪时兜底）。"""
    try:
        import database as _db
        return _db.all_settings()
    except Exception:
        return {}


class Config:
    """配置管理类"""

    def __init__(self):
        # 项目根目录：本文件所在目录的上一级（config.py 在项目根）
        self.PROJECT_ROOT = Path(__file__).resolve().parent
        self.TEAM_DIR = self.PROJECT_ROOT

        # 1) 加载 .env（仅首次引导；DB 有配置后 .env 不再生效）
        env_path = self.PROJECT_ROOT / ".env"
        load_dotenv(dotenv_path=env_path, override=False)

        # 2) DB settings 为权威源：把 DB 值写入 os.environ（覆盖 .env），
        #    使所有 os.getenv/os.environ 读取点（config/子进程/auth/调试开关）统一生效
        db_cfg = _load_db_settings()
        for k, v in db_cfg.items():
            if v is not None and str(v).strip():
                os.environ[str(k)] = str(v)

        # 路径配置：全部解析为基于 PROJECT_ROOT 的绝对路径
        self.TOOLS_ROOT_DIR = self._resolve_path_env("TOOLS_ROOT_DIR", "aptools")
        self.LOG_FILE_PATH = self._resolve_path_env("LOG_FILE_PATH", "mission.log")
        self.REPORT_FILE_PATH = self._resolve_path_env("REPORT_FILE_PATH", "final_report.md")
        self.REPORTS_DIR = self._resolve_path_env("AUTOPT_REPORTS_DIR", "reports")
        self.UI_LOG_FILE_PATH = self._resolve_path_env("UI_LOG_FILE_PATH", "ui_mission.log")

        # 全局API配置
        self.OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
        self.OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")

        # 验证必要配置
        # An unconfigured installation must still serve login/settings. Model
        # credentials are validated when a mission actually calls the provider.

    def _resolve_path_env(self, key: str, default_rel: str) -> str:
        """将环境变量中的路径解析为绝对路径；空值/相对值均以 PROJECT_ROOT 为基准。"""
        raw = os.getenv(key, "").strip()
        if not raw:
            return str((self.PROJECT_ROOT / default_rel).resolve())
        p = Path(raw)
        if p.is_absolute():
            return str(p.resolve())
        # 相对路径：兼容 ".\aptools\"、"./mission.log"、纯相对 "aptools"
        return str((self.PROJECT_ROOT / p).resolve())

    def get_timestamped_report_paths(self, target: str) -> tuple[str, str]:
        """生成带时间戳的报告文件名（问题3: 避免多轮任务覆盖同名报告）。

        返回: (markdown路径, html路径)，如:
        D:/project/autopt/reports/autopt_20260818_011723_www.baidu.com.md
        """
        from datetime import datetime
        import re as _re

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        # 目标清洗为安全文件名片段（保留可读性）
        safe_target = _re.sub(r"[^A-Za-z0-9_.-]+", "_", str(target)).strip("_")
        safe_target = (safe_target or "target")[:60]

        reports_dir = Path(self.REPORTS_DIR)
        md_path = reports_dir / f"autopt_{ts}_{safe_target}.md"
        html_path = reports_dir / f"autopt_{ts}_{safe_target}.html"
        return str(md_path), str(html_path)

    def get_task_report_paths(self, target: str, task_id: int) -> tuple[str, str]:
        """Reuse the task's report across resume; keep separate tasks distinct."""
        import json
        import database as db

        task = db.get_task(task_id) or {}
        try:
            previous = json.loads(task.get("report_json") or "{}").get("md")
            if previous:
                path = Path(previous).resolve()
                if path.parent == Path(self.REPORTS_DIR).resolve() and path.suffix == ".md":
                    return str(path), str(path.with_suffix(".html"))
        except (ValueError, TypeError, AttributeError):
            pass
        md_path, _ = self.get_timestamped_report_paths(target)
        path = Path(md_path).with_stem(Path(md_path).stem + f"_task{task_id}")
        return str(path), str(path.with_suffix(".html"))

    def get_agent_model(self, role: str) -> str:
        """获取指定角色的模型：优先角色专属配置，其次全局 OPENAI_MODEL，最后默认 gpt-4o。"""
        return (
            os.getenv(f"{role}_MODEL")
            or os.getenv("OPENAI_MODEL")
            or "gpt-4o"
        )

    def get_agent_api_key(self, role: str) -> str:
        """获取指定角色的API Key"""
        return os.getenv(f"{role}_API_KEY") or self.OPENAI_API_KEY

    def get_agent_base_url(self, role: str) -> str:
        """获取指定角色的Base URL"""
        return os.getenv(f"{role}_BASE_URL") or self.OPENAI_BASE_URL


# 全局配置实例
config = Config()
