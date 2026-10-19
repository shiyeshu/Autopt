# -*- coding: utf-8 -*-
"""
install.py — AutoPT 首次安装向导

功能：
1. 检测可用 Python 解释器，用户选择后创建虚拟环境（venv）
2. 安装 requirements.txt 依赖
3. 初始化数据库（建表 + 配置迁移 + 默认 admin 用户）
4. 引导配置（API Key / Base URL / 模型 / admin 密码），写入 DB settings 表
5. 打印启动说明

用法:
    python install.py

幂等：重复运行自动跳过已完成步骤（已有 venv / 已装依赖 / 已有配置）。
"""
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
VENV_DIR = PROJECT_ROOT / "venv"
REQUIREMENTS = PROJECT_ROOT / "requirements.lock.txt"
if not REQUIREMENTS.is_file():
    REQUIREMENTS = PROJECT_ROOT / "requirements.txt"

# 提示样式
GREEN = "\033[92m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
BOLD = "\033[1m"
RESET = "\033[0m"


def log(msg: str, color: str = ""):
    print(f"{color}{msg}{RESET}")


def info(msg: str):
    log(msg, CYAN)


def ok(msg: str):
    log(f"✔ {msg}", GREEN)


def warn(msg: str):
    log(f"⚠ {msg}", YELLOW)


def ask(prompt: str, default: str = "", secret: bool = False) -> str:
    """交互式输入；secret=True 时不回显（Windows 简易处理）。"""
    if not sys.stdin.isatty():
        return default
    if secret:
        import getpass
        return getpass.getpass(f"{prompt}: ").strip() or default
    suffix = f" [{default}]" if default else ""
    val = input(f"{prompt}{suffix}: ").strip()
    if not val and default:
        return default
    return val


# ---------------------------------------------------------------------------
# 1. 检测 Python 解释器（用户选择）
# ---------------------------------------------------------------------------
def detect_pythons() -> list[str]:
    """检测系统中可用的 Python 解释器。"""
    candidates = []
    # 当前解释器（运行 install.py 的）
    cur = sys.executable
    if cur:
        candidates.append(cur)
    # 常见命令
    for cmd in ("python", "python3", "py"):
        try:
            r = subprocess.run(
                [cmd, "-c", "import sys; print(sys.executable)"],
                capture_output=True, text=True, timeout=10,
            )
            if r.returncode == 0 and r.stdout.strip():
                p = r.stdout.strip()
                if p not in candidates:
                    candidates.append(p)
        except Exception:
            pass
    # Windows py launcher 列出所有版本
    try:
        r = subprocess.run(
            ["py", "-0p"], capture_output=True, text=True, timeout=10,
        )
        if r.returncode == 0 and r.stdout.strip():
            for line in r.stdout.splitlines():
                line = line.strip()
                if "->" in line:
                    p = line.split("->")[-1].strip()
                    if p and p not in candidates:
                        candidates.append(p)
    except Exception:
        pass
    return candidates


def choose_python() -> str:
    """让用户选择用于创建 venv 的 Python 解释器。"""
    candidates = detect_pythons()
    if not candidates:
        log("未检测到任何 Python 解释器，请先安装 Python 3.10+", YELLOW)
        sys.exit(1)

    log("\n检测到以下 Python 解释器：", BOLD)
    for i, p in enumerate(candidates, 1):
        version = "?"
        try:
            r = subprocess.run(
                [p, "--version"], capture_output=True, text=True, timeout=10,
            )
            version = (r.stdout or r.stderr or "").strip()
        except Exception:
            pass
        print(f"  [{i}] {p}  ({version})")

    # 默认选中第一个（当前解释器优先）
    while True:
        raw = input(f"\n选择用于创建虚拟环境的解释器 [1-{len(candidates)}，默认 1]: ").strip()
        if not raw:
            return candidates[0]
        try:
            idx = int(raw)
            if 1 <= idx <= len(candidates):
                return candidates[idx - 1]
        except ValueError:
            pass
        print("无效选择，请重试")


# ---------------------------------------------------------------------------
# 2. 虚拟环境 + 依赖安装
# ---------------------------------------------------------------------------
def setup_venv(python: str) -> str:
    """创建/复用虚拟环境，返回 venv 内的 python 路径。"""
    if VENV_DIR.exists():
        py = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if py.exists():
            ok(f"虚拟环境已存在: {VENV_DIR}")
            return str(py)
    info(f"创建虚拟环境: {VENV_DIR} (使用 {python})")
    subprocess.run([python, "-m", "venv", str(VENV_DIR)], check=True)
    py = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    ok("虚拟环境创建完成")
    return str(py)


def install_deps(py: str):
    """安装 requirements.txt 依赖（已装则快速跳过）。"""
    if os.environ.get("AUTOPT_BUNDLED_RUNTIME") == "1":
        ok("便携运行时已包含已验证依赖，无需联网安装")
        return
    info(f"安装依赖 ({REQUIREMENTS.name})...")
    r = subprocess.run(
        [py, "-m", "pip", "install", "-r", str(REQUIREMENTS)],
    )
    if r.returncode != 0:
        log("依赖安装失败，请检查网络后重试", YELLOW)
        sys.exit(1)
    ok("依赖安装完成")


# ---------------------------------------------------------------------------
# 3. 数据库初始化 + 配置迁移
# ---------------------------------------------------------------------------
def init_database(py: str):
    """初始化数据库：建表 + .env 迁移 + 默认 admin 用户 + 内置场景 + Agent 角色。"""
    info("初始化数据库...")
    code = (
        "import database as db;"
        "db.init_db();"
        "n = db.seed_settings_from_env();"
        "import agent_manager;"
        "print('SEEDED', n, 'AGENTS', len(agent_manager.agent_manager.list_agents()))"
    )
    r = subprocess.run([py, "-c", code], cwd=str(PROJECT_ROOT))
    if r.returncode != 0:
        log("数据库初始化失败", YELLOW)
        sys.exit(1)
    ok("数据库初始化完成（含 .env 配置迁移、内置场景与 Agent 角色）")


# ---------------------------------------------------------------------------
# 4. 引导配置
# ---------------------------------------------------------------------------
def guide_config(py: str):
    """若 DB 无 OPENAI_API_KEY，引导用户填写并写入 DB。"""
    code = "import database as db; print(bool(db.get_setting('OPENAI_API_KEY')))"
    r = subprocess.run([py, "-c", code], capture_output=True, text=True, cwd=str(PROJECT_ROOT))
    has_key = r.stdout.strip() == "True"
    if has_key:
        ok("已检测到 API Key 配置，跳过引导")
        return

    log("\n=== 首次配置引导 ===", BOLD)
    log("未检测到 API Key，请输入以下配置（将写入数据库，不再使用 .env）：", CYAN)
    api_key = ask("API Key", secret=True)
    if not api_key:
        warn("未输入 API Key，跳过（可在系统设置页补充）")
        return
    base_url = ask("Base URL", "https://api.deepseek.com/v1")
    model = ask("全局模型", "deepseek-v4-flash")
    auth_pwd = ask("admin 密码（至少 12 位；留空自动生成到 data/initial-admin-password.txt）", secret=True)
    while auth_pwd and len(auth_pwd) < 12:
        auth_pwd = ask("密码至少 12 位（留空自动生成）", secret=True)

    import json
    updates = {"OPENAI_API_KEY": api_key, "OPENAI_BASE_URL": base_url,
               "OPENAI_MODEL": model, "AUTH_PASSWORD": auth_pwd}
    code = "import sys,json,database as db; updates=json.load(sys.stdin); [db.set_setting(k,v) for k,v in updates.items()]; print('CONFIG SAVED')"
    r = subprocess.run([py, "-c", code], input=json.dumps(updates), text=True, cwd=str(PROJECT_ROOT))
    if r.returncode == 0:
        ok("配置已保存到数据库")
    else:
        warn("配置保存失败，请稍后通过设置页补充")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main():
    log("\n========================================", BOLD)
    log("   AutoPT 安装向导", BOLD)
    log("========================================", BOLD)

    # 1. 选择 Python 创建 venv
    if os.environ.get("AUTOPT_SKIP_VENV") != "1":
        python = choose_python()
        venv_py = setup_venv(python)
    else:
        venv_py = sys.executable
        warn("已跳过虚拟环境创建（AUTOPT_SKIP_VENV=1），使用当前解释器")

    # 2. 安装依赖
    install_deps(venv_py)

    # 3. 初始化数据库
    init_database(venv_py)

    # 4. 引导配置
    guide_config(venv_py)

    # 5. 完成
    log("\n========================================", BOLD)
    log("   安装完成！", GREEN + BOLD)
    log("========================================", BOLD)
    log("启动方式：", BOLD)
    log("  Windows:  start.bat   或   venv\\Scripts\\python.exe server.py")
    log("  Linux/mac: venv/bin/python server.py")
    log("账号: admin；密码为安装时设置的值，未设置时见 data/initial-admin-password.txt")
    log("首次登录后建议在【系统设置】中完善模型合金配置。\n")


if __name__ == "__main__":
    main()
