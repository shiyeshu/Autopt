# -*- coding: utf-8 -*-
"""
start.py — AutoPT 跨平台启动器（Windows / Linux / macOS 通用）

功能：
1. 定位/使用虚拟环境中的 Python（无 venv 时提示先跑 install.py）
2. 首次启动检测（无数据库时自动初始化 + 引导配置）
3. 启动 server.py

用法:
    python start.py
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

GREEN = "\033[92m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
RED = "\033[91m"
RESET = "\033[0m"


def log(msg: str, color: str = ""):
    print(f"{color}{msg}{RESET}")


def find_python() -> Path | None:
    """查找 venv 中的 Python 解释器（跨平台路径）。"""
    bundled = ROOT / "runtime" / ("python.exe" if os.name == "nt" else "bin/python")
    if bundled.is_file():
        os.environ["AUTOPT_BUNDLED_RUNTIME"] = "1"
        os.environ["AUTOPT_SKIP_VENV"] = "1"
        return bundled
    if os.name == "nt":
        p = ROOT / "venv" / "Scripts" / "python.exe"
    else:
        p = ROOT / "venv" / "bin" / "python"
    return p if p.exists() else None


def ensure_first_run(py: Path):
    """首次启动：无数据库时自动初始化 + 引导配置。"""
    if not (ROOT / "data" / "autopt.db").exists():
        log("\n[首次启动] 检测到未初始化，运行安装向导（初始化数据库 + 引导配置）...", CYAN)
        r = subprocess.run([str(py), str(ROOT / "install.py")], cwd=str(ROOT))
        if r.returncode != 0:
            log("[错误] 初始化失败，请查看上方日志", RED)
            sys.exit(1)


def main():
    log("\n" + "=" * 46, GREEN)
    log("  AutoPT Launcher (跨平台启动器)", GREEN)
    log("=" * 46, GREEN)

    py = find_python()
    if py is None:
        log("[错误] 未找到虚拟环境 venv/", RED)
        log("   请先运行: python install.py 完成安装", YELLOW)
        if os.name == "nt":
            input("\n按回车退出...")
        sys.exit(1)

    ensure_first_run(py)

    log(f"[OK] 使用虚拟环境 Python: {py}", GREEN)
    log(f"[OK] 启动 AutoPT 服务...")
    log("[INFO] 启动后访问: http://127.0.0.1:8080")
    log("[INFO] 按 Ctrl+C 停止\n")

    # 直接调用 venv python 启动（避免激活脚本的跨平台差异）
    r = subprocess.run([str(py), str(ROOT / "server.py")], cwd=str(ROOT))
    if r.returncode != 0:
        log(f"\n[错误] 服务异常退出 (code={r.returncode})", RED)
    if os.name == "nt":
        input("\n按回车退出...")


if __name__ == "__main__":
    main()
