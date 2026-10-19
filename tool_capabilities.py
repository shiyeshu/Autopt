"""本机第三方工具能力档案与适配租约。

该模块只描述“如何调用本机工具”，不决定安全测试方向，也不授予目标权限。
首次探查默认只读取目录元数据；实际帮助探查由后续适配会话在 ExecutionGateway
中完成，避免把未知工具的模型先验当成事实。
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import time
import sys
from datetime import datetime, timedelta
from pathlib import Path

import database as db


CAPABILITY_VERSION = 2
DEFAULT_ADAPTATION_BUDGET = {"calls": 4, "seconds": 120}


def _fingerprint(entrypoint: str) -> str:
    p = Path(entrypoint)
    h = hashlib.sha256()
    h.update(str(CAPABILITY_VERSION).encode())
    h.update(str(p.resolve()).encode())
    try:
        st = p.stat()
        h.update(f"{st.st_size}:{st.st_mtime_ns}".encode())
        if p.is_file() and st.st_size <= 4 * 1024 * 1024:
            h.update(p.read_bytes())
    except OSError:
        h.update(str(p).encode())
    h.update(platform.system().encode())
    h.update(platform.machine().encode())
    h.update(sys.version.encode())
    for adapter in (p.with_suffix(".autopt.json"), Path(__file__).resolve().parent / "config" / "tool_adapters.json"):
        if adapter.is_file():
            h.update(adapter.read_bytes())
    if p.suffix.lower() == ".py":
        interpreter = Path(sys.executable)
        h.update(str(interpreter).encode())
        h.update(str(interpreter.stat().st_mtime_ns).encode())
        requirements = Path(__file__).resolve().parent / "requirements.txt"
        if requirements.exists():
            h.update(requirements.read_bytes())
    return h.hexdigest()


def resolve_entrypoint(tool_id: str, search_roots: list[str] | None = None) -> str | None:
    """解析实际入口；优先绝对路径，其次 PATH，再查配置工具目录。"""
    candidate = str(tool_id or "").strip()
    if not candidate:
        return None
    p = Path(candidate)
    if p.is_absolute() and p.exists():
        return str(p.resolve())
    found = shutil.which(candidate)
    if found:
        return str(Path(found).resolve())
    for root in search_roots or []:
        base = Path(root)
        if not base.is_dir():
            continue
        for item in base.rglob("*"):
            if item.is_file() and item.name.lower() in {
                candidate.lower(), f"{candidate}.exe".lower(),
                f"{candidate}.bat".lower(), f"{candidate}.cmd".lower(),
                f"{candidate}.py".lower(),
            }:
                return str(item.resolve())
    return None


def inspect_tool(tool_id: str, entrypoint: str | None = None,
                 search_roots: list[str] | None = None) -> dict:
    """发现工具并返回当前环境档案；不执行未知程序。"""
    entry = entrypoint or resolve_entrypoint(tool_id, search_roots)
    if not entry:
        return {"tool_id": tool_id, "status": "unsupported", "reason": "entrypoint_not_found"}
    fp = _fingerprint(entry)
    cached = db.get_tool_capability(tool_id, fp)
    if cached:
        return cached
    profile = {
        "schema_version": CAPABILITY_VERSION,
        "platform": platform.system().lower(),
        "entrypoint": entry,
        "purpose": [],
        "interface": {"subcommands": [], "options": {}, "relations": []},
        "output": {"formats": [], "parser": "unknown"},
        "input_constraints": {"noninteractive": None, "scope_args": []},
        "verified_examples": [], "failure_patterns": [],
        "probe_required": True,
    }
    return db.upsert_tool_capability(tool_id, fp, entry, profile, status="unknown")


def ensure_capability(tool_id: str, intent: str, constraints: dict | None = None,
                      task_id: int | None = None, search_roots: list[str] | None = None) -> dict:
    """返回 ready 档案，或创建/复用有界适配租约。

    本函数不启动模型、不执行真实目标请求；调用方收到 adapting 后才进入
    ToolAdapterSession，避免工具能力层重新变成每次调用的隐藏 Agent。
    """
    profile = inspect_tool(tool_id, search_roots=search_roots)
    if profile.get("status") == "ready":
        return {"status": "ready", "capability": profile, "intent": intent}
    if profile.get("status") == "unsupported":
        return {"status": "unsupported", "capability": profile, "intent": intent}
    fingerprint = str(profile.get("fingerprint") or _fingerprint(profile.get("entrypoint", tool_id)))
    active = db.get_active_tool_adaptation_lease(tool_id, fingerprint)
    if active:
        return {"status": "adapting", "capability": profile, "lease": active, "intent": intent}
    expires = (datetime.now() + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    lease = db.create_tool_adaptation_lease(
        tool_id, fingerprint, task_id, DEFAULT_ADAPTATION_BUDGET, expires,
    )
    return {"status": "adapting", "capability": profile, "lease": lease, "intent": intent}


def mark_ready(tool_id: str, fingerprint: str, entrypoint: str, profile: dict,
               source_event_ids: list[str] | None = None) -> dict:
    profile = dict(profile or {})
    profile.setdefault("schema_version", CAPABILITY_VERSION)
    profile["probe_required"] = False
    return db.upsert_tool_capability(
        tool_id, fingerprint, entrypoint, profile, status="ready",
        source_event_ids=source_event_ids,
    )


def mark_status(tool_id: str, fingerprint: str, status: str, profile: dict | None = None,
                entrypoint: str | None = None) -> dict | None:
    current = db.get_tool_capability(tool_id, fingerprint)
    if not current and not entrypoint:
        return None
    return db.upsert_tool_capability(
        tool_id, fingerprint, entrypoint or current["entrypoint"],
        profile or (current.get("profile") if current else {}), status=status,
    )


def resolved_invocation(capability: dict, argv: list[str], cwd: str,
                       timeout_seconds: int = 120, output_format: str = "text") -> dict:
    """构造供 ExecutionGateway 校验的结构化调用，不接受 shell 字符串。"""
    if not capability or capability.get("status") != "ready":
        raise ValueError("tool capability is not ready")
    if not argv or not all(isinstance(x, str) for x in argv):
        raise ValueError("argv must be a non-empty list of strings")
    return {
        "capability_ref": f"{capability['tool_id']}@{capability['fingerprint']}",
        "argv": list(argv), "cwd": str(Path(cwd).resolve()),
        "timeout_seconds": max(1, min(int(timeout_seconds), 3600)),
        "output_contract": {"format": output_format or "text"},
    }

