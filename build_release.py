# -*- coding: utf-8 -*-
"""
build_release.py — 生成 AutoPT 发行版（用户解压即用，免安装依赖）

产物：dist_release/autopt-<version>-<platform>.zip
内容：
  - venv/        预装好依赖的虚拟环境（Python 解释器 + site-packages）
  - web/dist/    构建好的前端
  - *.py         server.py / agents.py 等全部后端代码
  - config/      角色与任务配置
  - skills/      内置技能
  - start.bat / start.sh   一键启动脚本
  - install.py   首次配置向导（建库 + 引导 API Key）

用法:
    python build_release.py          # 完整打包（含 venv，耗时较长）
    python build_release.py --no-venv   # 仅打包源码+前端（用户自行 pip install）
"""
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

# 控制台 UTF-8 输出（Windows GBK 控制台无法打印 ✅ 等字符）
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

PROJECT_ROOT = Path(__file__).resolve().parent
DIST_DIR = PROJECT_ROOT / "dist_release"

# 排除的目录/文件（敏感 + 运行时产物）
EXCLUDE_DIRS = {
    "venv", ".git", ".npm-cache", "node_modules", "data", "reports",
    "logs", "task_workspace", "dist_release", "__pycache__",
    "images", ".idea", ".vscode",
}
# aptools 单独控制（--with-tools 时包含，否则排除）
APTOOLS_DIR = "aptools"
EXCLUDE_FILES = {".env", ".env.bak_*", "*.db", "*.db-shm", "*.db-wal",
                 "*.log", "mission.log", "ui_mission.log", "final_report.md",
                 "final_report.html", "http_*_response.txt", "*_response.txt"}


def get_version() -> str:
    """从 server.py 提取版本号。"""
    try:
        text = (PROJECT_ROOT / "server.py").read_text(encoding="utf-8")
        import re
        m = re.search(r'version="([^"]+)"', text)
        if m:
            return m.group(1)
    except Exception:
        pass
    return "2.0"


def ensure_frontend() -> bool:
    """确认前端已构建；未构建则提示。"""
    dist = PROJECT_ROOT / "web" / "dist"
    if dist.exists() and any(dist.iterdir()):
        return True
    print("[WARN] web/dist 不存在，请先执行: cd web && npm run build")
    return False


def build_venv() -> Path | None:
    """在当前项目内创建/复用 venv 并安装依赖（打包时随包带走）。"""
    venv_dir = PROJECT_ROOT / "venv"
    if venv_dir.exists():
        print("[*] 使用现有 venv")
    else:
        print("[*] 创建虚拟环境 venv/ ...")
        import venv as venv_mod
        venv_mod.EnvBuilder(with_pip=True).create(str(venv_dir))
    py = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    print("[*] 安装依赖（可能耗时几分钟）...")
    r = subprocess.run(
        [str(py), "-m", "pip", "install", "-r", str(PROJECT_ROOT / "requirements.txt")],
    )
    if r.returncode != 0:
        print("[ERROR] 依赖安装失败")
        return None
    return venv_dir


def collect_files(with_tools: bool = False) -> list[Path]:
    """收集要打包的文件（排除敏感/运行时产物）。"""
    files = []
    for p in PROJECT_ROOT.rglob("*"):
        if p.is_dir():
            continue
        rel = p.relative_to(PROJECT_ROOT)
        parts = rel.parts
        # 顶层排除
        if parts[0] in EXCLUDE_DIRS:
            continue
        # aptools 仅 --with-tools 时包含
        if parts[0] == APTOOLS_DIR and not with_tools:
            continue
        # 任意层级排除
        if any(x in EXCLUDE_DIRS for x in parts):
            continue
        # 文件名排除
        name = p.name
        if any(Path(name).match(pattern) for pattern in EXCLUDE_FILES):
            continue
        if name.startswith(".env"):
            continue
        files.append(p)
    return files


def write_start_scripts(tmp: Path):
    """生成跨平台启动脚本（start.py 已在源码中；Windows 附 start.bat 便捷入口）。"""
    # start.py 已随源码收集；Windows 额外提供 start.bat（双击调用）
    (tmp / "start.bat").write_text(
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "cd /d %~dp0\r\n"
        "if exist venv\\Scripts\\python.exe (\r\n"
        "  venv\\Scripts\\python.exe start.py\r\n"
        ") else (\r\n"
        "  python start.py\r\n"
        ")\r\n"
        "pause\r\n",
        encoding="utf-8",
    )
    if os.name != "nt":
        (tmp / "start.sh").write_text(
            "#!/bin/bash\n"
            "cd \"$(dirname \"$0\")\"\n"
            "if [ -x venv/bin/python ]; then\n"
            "  exec venv/bin/python start.py\n"
            "else\n"
            "  exec python3 start.py\n"
            "fi\n",
            encoding="utf-8",
        )
        (tmp / "start.sh").chmod(0o755)


def build(include_venv: bool = True, with_tools: bool = False):
    if not ensure_frontend():
        return
    version = get_version()
    platform_tag = "win" if os.name == "nt" else "linux"
    tag = f"-full" if with_tools else ""
    release_name = f"autopt-{version}-{platform_tag}{tag}"
    tmp = DIST_DIR / release_name
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True, exist_ok=True)

    print(f"[*] 打包源码... (排除敏感/运行时产物)")
    files = collect_files(with_tools=with_tools)
    for f in files:
        rel = f.relative_to(PROJECT_ROOT)
        dst = tmp / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)

    if include_venv:
        venv_dir = build_venv()
        if venv_dir is None:
            return
        print("[*] 复制 venv 到发行版（体积较大，请耐心等待）...")
        venv_dst = tmp / "venv"
        shutil.copytree(venv_dir, venv_dst, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "share", "include",
        ))

    write_start_scripts(tmp)

    # 打 zip
    zip_name = f"{release_name}.zip"
    zip_path = DIST_DIR / zip_name
    print(f"[*] 压缩 {zip_name} ...")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in tmp.rglob("*"):
            if p.is_file():
                zf.write(p, p.relative_to(DIST_DIR).as_posix())
    size_mb = zip_path.stat().st_size / 1024 / 1024
    shutil.rmtree(tmp)
    print(f"\n✅ 发行版生成: {zip_path} ({size_mb:.1f} MB)")
    print("   用户操作: 解压 → 双击 start.bat（或 python start.py）→ 浏览器访问 http://127.0.0.1:8000")
    print("   首次启动会自动初始化数据库并引导配置 API Key")


if __name__ == "__main__":
    include_venv = "--no-venv" not in sys.argv
    with_tools = "--with-tools" in sys.argv
    if not include_venv:
        print("[*] --no-venv 模式：仅打包源码+前端（用户需自行 pip install -r requirements.txt）")
    if with_tools:
        print("[*] --with-tools 模式：包含 aptools 工具目录（体积大，开箱即用）")
    build(include_venv=include_venv, with_tools=with_tools)
