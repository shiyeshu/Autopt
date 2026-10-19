# server.py - AutoPT FastAPI 后端（Vue 前端）
# ============================================================
# 替换原 NiceGUI 前端（gui_app.py / gui_pages.py）的 Web 入口：
#   - 提供 REST API 供 Vue SPA 调用（任务、日志轮询、项目/资产、
#     历史会话、报告、设置、Agent、Skill、RAG）
#   - 托管构建后的 Vue 前端（web/dist）
# 任务执行逻辑与日志解析/着色规则保持与原 gui_app.py 一致。
# ============================================================
import sys
import os
import re
import json
import base64
import asyncio
import subprocess
import threading
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, UploadFile, File, Form, WebSocket, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from dotenv import load_dotenv

from security import ensure_utf8_console, mission_control, file_write_lock
from config import config
from server_logging import configure_server_logging
configure_server_logging()
from logbus import logbus
from auth import auth_manager

import api_keys

ensure_utf8_console()

THIS_FILE = Path(__file__).resolve()
TEAM_DIR = THIS_FILE.parent
PROJECT_ROOT = config.PROJECT_ROOT

sys.path.insert(0, str(TEAM_DIR))
sys.path.insert(0, str(PROJECT_ROOT))

env_path = PROJECT_ROOT / ".env"
if env_path.exists():
    load_dotenv(dotenv_path=env_path)

os.environ.setdefault("OTEL_SDK_DISABLED", "true")

LOG_FILE_PATH = config.LOG_FILE_PATH
UI_LOG_FILE_PATH = config.UI_LOG_FILE_PATH

from graph import create_assault_graph, create_reporting_graph

import database as db
import agent_manager
import skill_manager
import rag_store


# ============================================================
# 任务服务：与 gui_app.run_mission 等价，去掉 UI 元素依赖，
# 改为直接写入 ui_mission.log（Vue 前端轮询读取）。
# ============================================================
ASSET_PATTERNS = {
    "ip": re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
    # URL: 排除空白/引号/反引号/尖括号/中文标点，避免把"`""、"：扫描目标"等噪音并入
    "url": re.compile(r"https?://[^\s\"'<>`（（）【】「」『』，。；：！？、]+"),
    "domain": re.compile(r"\b(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}\b"),
    "port": re.compile(r"\b(\d{1,5})/(?:tcp|udp)\b"),
}

# URL 尾部噪音字符（清洗掉结尾的标点/引号/括号等）
_URL_TRAIL_NOISE = ".,;:!?)]}·、。，；：！？）】》〉\"'`"
# 合法 URL 校验（用于清理历史噪音记录）
_URL_VALID_RE = re.compile(r"^https?://[^\s\"'<>`（）：]+$")


def _clean_url(u: str) -> str:
    """清洗 URL 尾部噪音字符。"""
    return u.rstrip(_URL_TRAIL_NOISE)


def _iter_valid_urls(text: str):
    """提取文本中的有效 URL（格式清洗；来源已是工具真实输出，无需失败上下文过滤）。"""
    for m in ASSET_PATTERNS["url"].finditer(text):
        url = _clean_url(m.group(0))
        if not url or url in ("http://", "https://"):
            continue
        yield url[:200]

# 常见顶级域名白名单（判定域名用，避免把文件扩展名误判为域名）
DOMAIN_TLDS = {
    ".com", ".net", ".org", ".cn", ".io", ".xyz", ".info", ".top", ".site",
    ".cc", ".me", ".dev", ".app", ".gov", ".edu", ".mil", ".int", ".co",
    ".ai", ".cloud", ".run", ".pro", ".tech", ".online", ".store", ".shop",
    ".vip", ".live", ".fun", ".club", ".biz", ".id", ".uk", ".jp", ".de",
    ".fr", ".ru", ".kr", ".us", ".hk", ".tw", ".sg", ".au", ".ca", ".in",
    ".br", ".mx", ".nl", ".se", ".no", ".fi", ".dk", ".pl", ".it", ".es",
    ".ch", ".at", ".be", ".pt", ".gr", ".tr", ".il", ".ae", ".sa", ".za",
}

# 常见文件扩展名（明确排除，如 file.txt / logo.ico 不应判为域名）
FILE_EXTENSIONS = {
    ".txt", ".ico", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".bmp",
    ".css", ".js", ".mjs", ".json", ".html", ".htm", ".xml", ".pdf", ".doc",
    ".docx", ".xls", ".xlsx", ".zip", ".tar", ".gz", ".7z", ".rar", ".exe",
    ".dll", ".so", ".dylib", ".mp3", ".mp4", ".avi", ".mov", ".wav", ".log",
    ".md", ".py", ".sh", ".bat", ".php", ".asp", ".aspx", ".jsp", ".map",
    ".woff", ".woff2", ".ttf", ".eot", ".csv", ".yaml", ".yml", ".lock",
    ".min", ".crt", ".pem", ".key", ".cer", ".der", ".sql", ".db", ".bak",
}

# 注意：不再提取 vuln（漏洞）资产类型——按关键词从任务全文提取会把模型的
# "思考/尝试方向"（如"尝试 SQL 注入"）误记为已发现漏洞，不可靠。
# 漏洞发现以报告（reports/）与历史会话（messages）为准。


def _is_valid_domain(d: str) -> bool:
    """域名合法性判定：白名单顶级域名 + 排除纯 IP 与文件扩展名。"""
    d = str(d).lower()
    if not d or len(d) > 253:
        return False
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", d):
        return False
    if any(d.endswith(ext) for ext in FILE_EXTENSIONS):
        return False
    if not any(d.endswith(tld) for tld in DOMAIN_TLDS):
        return False
    return True


def _cleanup_legacy_assets():
    """清理历史资产（启动时执行一次，幂等）：
    - domain: 非白名单 TLD 的旧记录（如 favicon.ico / robots.txt / dicc.txt）
    - vuln: 该资产类型已废弃，删除全部历史漏洞记录（含占位 CVE 与误判项）
    - url: 含噪音字符/格式非法的记录（反引号、中文标点等）
    """
    try:
        for a in db.list_assets_all():
            if a["asset_type"] == "domain" and not _is_valid_domain(a["value"]):
                db.delete_asset(a["id"])
            elif a["asset_type"] == "vuln":
                db.delete_asset(a["id"])
            elif a["asset_type"] == "url" and not _URL_VALID_RE.match(a["value"]):
                db.delete_asset(a["id"])
    except Exception:
        pass


def _backfill_assets_from_history():
    """历史资产补录（已废弃：资产提取来源收紧为"工具调用真实输出"，
    历史任务未保存结构化工具结果，不再从模型文本补录，避免噪音）。"""
    return


def _extract_assets_from_tool_results(project_id, task_id, results: list):
    """从工具调用真实输出提取资产（提取来源 = 工具调用，非模型文本）。

    按工具输出格式判定成功：失败的探测输出（[HTTP GET 失败]/closed 端口等）
    不产生资产；execution_tool 为真实命令执行输出，直接通用提取。
    """
    if not project_id or not results:
        return
    for tool_name, args, output in results:
        text = str(output or "").strip()
        if not text:
            continue
        if tool_name in ("http_get_tool", "http_post_tool"):
            # 成功响应格式: "[HTTP] http://..."; 失败/异常输出不产生资产
            if not text.startswith("[HTTP]"):
                continue
        elif tool_name == "dns_lookup_tool":
            if not text.startswith("[DNS 解析]"):
                continue
        elif tool_name == "whois_lookup_tool":
            if not text.startswith("[WHOIS 查询]"):
                continue
        elif tool_name == "port_probe_tool":
            # 仅 open 端口记为资产（closed/filtered 不算）
            if "状态: open" not in text:
                continue
            pm = re.search(r"\[端口探测\]\s*([^\s:]+):(\d+)", text)
            if pm:
                db.add_asset(project_id, "port", f"{pm.group(2)}/tcp",
                             detail=pm.group(1), source="任务执行", task_id=task_id)
            continue
        elif tool_name != "execution_tool":
            # file_read/list_custom 等输出不产生资产
            continue
        _extract_assets_to_project(project_id, task_id, text)


def _extract_assets_to_project(project_id, task_id, text: str):
    """从执行结果文本中提取资产（IP/URL/域名/端口；漏洞资产类型已废弃不提取）。"""
    if not project_id or not text:
        return
    text = str(text)
    for m in ASSET_PATTERNS["port"].finditer(text):
        db.add_asset(project_id, "port", m.group(0), source="任务执行", task_id=task_id)
    for url in _iter_valid_urls(text):
        db.add_asset(project_id, "url", url, source="任务执行", task_id=task_id)
    seen = set()
    for m in ASSET_PATTERNS["ip"].finditer(text):
        ip = m.group(0)
        if ip.startswith(("127.", "0.", "255.", "169.254")):
            continue
        if ip in seen:
            continue
        seen.add(ip)
        db.add_asset(project_id, "ip", ip, source="任务执行", task_id=task_id)
    for m in ASSET_PATTERNS["domain"].finditer(text):
        d = m.group(0).lower()
        if not _is_valid_domain(d):
            continue
        db.add_asset(project_id, "domain", d[:200], source="任务执行", task_id=task_id)


def _merge_trace_lines(lines: list) -> list:
    """合并连续 [THOUGHT]/[REPLY] 流式分段为完整段落（归档到 messages 表用）。

    流式输出按 0.3s/200字符 分批 flush，同一条思考/回复被拆成多行，
    这里把"前缀(类型+角色+冒号) 相同"的连续行合并，避免归档时碎片化。
    """
    merged: list = []
    for line in lines:
        line = str(line)
        if line.startswith(("[THOUGHT]", "[REPLY]")):
            m = re.match(r"^(\[[A-Z]+\][^\n]*?(?:思考|返回):)\s*(.*)$", line, re.S)
            if not m:
                merged.append(line)
                continue
            prefix, content = m.group(1), m.group(2)
            if merged and merged[-1].startswith(prefix):
                prev = merged[-1]
                body = prev[len(prefix):].lstrip()
                if not body or body.endswith("⏎") or content.startswith("⏎"):
                    merged[-1] = prefix + " " + (body + content)
                else:
                    merged[-1] = prefix + " " + body + " " + content
            else:
                merged.append(prefix + " " + content)
        else:
            merged.append(line)
    return merged


# ---------------------------------------------------------------------------
# 完成契约协议：结束条件完全由"场景提示词"定义（场景作者在场景文案里写完成标准），
# strategist 达成后在策略末尾输出 COMPLETION_MARKER，引擎据此提前收尾。
# 不依赖任何中文关键词/证据正则检测。
# ---------------------------------------------------------------------------
from task_logging import COMPLETION_MARKER, has_completion_decision


def _build_round_history(cur_round: int, round_state: dict) -> str:
    """本轮完整四件套（策略/需求/命令/结果）+ 验证结论全文 → 追加进 mission_history。

    不摘要、不截断：指挥官与报告 agent 需要完整信息掌握全局。
    """
    parts = [f"\n===== Round {cur_round} 完整记录 ====="]
    if round_state.get("strategy"):
        parts.append(f"[指挥官策略]\n{round_state['strategy']}")
    if round_state.get("deputy_requirement"):
        parts.append(f"[副官校验后指令]\n{round_state['deputy_requirement']}")
    if round_state.get("operator_command"):
        parts.append(f"[执行命令]\n{round_state['operator_command']}")
    if round_state.get("script_engine_result"):
        parts.append(f"[脚本引擎结果]\n{round_state['script_engine_result']}")
    if round_state.get("execution_result"):
        parts.append(f"[执行结果]\n{str(round_state['execution_result'])}")
    if round_state.get("inspector_report"):
        parts.append(f"[验证与进度官结论]\n{round_state['inspector_report']}")
    parts.append(f"===== Round {cur_round} 结束 =====\n")
    return "\n".join(parts)


def _get_compress_config() -> dict:
    """读取会话压缩配置（DB settings，默认: 最小轮次3 / 窗口比例40% / 开启，滚动触发）。"""
    try:
        enabled = str(db.get_setting("COMPRESS_ENABLED", "true")).lower() in ("1", "true", "yes", "on")
        min_rounds = int(db.get_setting("COMPRESS_MIN_ROUNDS", 3) or 3)
        threshold_pct = float(db.get_setting("COMPRESS_THRESHOLD_PCT", 40) or 40)
    except Exception:
        enabled, min_rounds, threshold_pct = True, 3, 40.0
    return {"enabled": enabled, "min_rounds": min_rounds, "threshold_pct": threshold_pct}


def _load_resume_context(task_id) -> dict:
    """加载历史任务上下文，供续跑任务注入（初始 mission_history + 轮次基准）。

    内容 = 每轮四件套（assistant）+ 流式思考/回复（trace），拼成 mission_history，
    Strategist 会作为"历史战况摘要"读到，从而实现真正的"从上次进度继续"。
    """
    ctx = {"history": "", "round_base": 0}
    if not task_id:
        return ctx
    try:
        t = db.get_task(task_id)
        if not t:
            return ctx
        ctx["round_base"] = int(t.get("current_round") or 0)
        msgs = db.list_messages(task_id)
        parts = []
        for m in msgs:
            if m["role"] == "assistant" and m.get("content", "").strip():
                parts.append(f"[历史任务 Round {m.get('round', 0)}]\n{m['content'].strip()}")
        for m in msgs:
            if m["role"] == "trace" and m.get("content", "").strip():
                parts.append(m["content"].strip())
        # 完整保留历史上下文（不设字符上限）
        ctx["history"] = "\n\n".join(parts)
    except Exception:
        pass
    return ctx


class MissionWorker:
    """单个任务的执行器（独立日志文件、状态、停止事件，支持并发）。"""

    def __init__(self, task_id, target, max_rounds, project_id, ui_log_path,
                 core_log_path, resume_ctx, scene_prompt, task_dir, debate_limit=3,
                 shadow_review: str = "off"):
        self.task_id = task_id
        self.target = target
        self.max_rounds = int(max_rounds)
        self.project_id = project_id
        self.ui_log_path = ui_log_path
        self.core_log_path = core_log_path
        self.resume_ctx = resume_ctx
        self.scene_prompt = scene_prompt
        self.task_dir = task_dir
        self.debate_limit = int(debate_limit or 3)
        self.engine = "legacy"
        self.shadow_review = "async" if str(shadow_review or "off").lower() == "async" else "off"
        self.main_state = "idle"
        self.active_action = None
        self.budget_usage = {"rounds": 0, "tool_calls": 0, "tokens": 0}
        self.thread = None
        self.running = False
        self.status = "idle"  # idle / running / stopping / completed / failed
        self.current_report = {"md": "", "html": ""}
        self.last_error = ""
        self.current_round = 0
        self.progress_summary = ""  # 验证官单行进度摘要（前端实时展示）
        self.stop_event = threading.Event()

    def to_dict(self) -> dict:
        try:
            actions = db.list_actions(self.task_id, statuses=["planned", "running", "unknown"], limit=20)
            pending_reviews = db.list_shadow_reviews(self.task_id, statuses=["queued", "running"], limit=20)
            active_locks = db.list_decision_locks(self.task_id, statuses=["requested", "active"])
            hypotheses = db.list_hypotheses(self.task_id)
            findings = db.list_findings(self.task_id)
            event_cursor = db.mission_event_cursor(self.task_id)
            shadow_cursor = db.shadow_review_cursor(self.task_id)
        except Exception:
            actions, pending_reviews, active_locks, hypotheses, findings, event_cursor, shadow_cursor = [], [], [], [], [], 0, 0
        task_record = db.get_task(self.task_id) or {}
        scope = json.loads(task_record.get('task_contract_json') or '{}')
        return {
            "running": self.running,
            "status": self.status,
            "report": self.current_report,
            "last_error": self.last_error,
            "target": self.target,
            "targets": scope.get('targets', [self.target]),
            "start_mode": scope.get('start_mode', 'targets'),
            "scope": {key: scope.get(key, []) for key in ('scope_hosts', 'scope_roots', 'excluded_hosts')},
            "task_id": self.task_id,
            "current_round": self.current_round,
            "max_rounds": getattr(self, "display_max_rounds", self.max_rounds),
            "progress_summary": self.progress_summary,
            "engine": self.engine,
            "effective_config": getattr(self, "effective_config", {}),
            "report_status": (db.get_task(self.task_id) or {}).get("report_status", "pending"),
            "shadow_review": self.shadow_review,
            "main_state": self.main_state,
            "active_action": self.active_action or next((a for a in actions if a.get("status") == "running"), None),
            "actions": actions,
            "budget_usage": {**self.budget_usage, "shadow_tokens": db.shadow_token_usage(self.task_id) if self.task_id else 0},
            "stop_reason": db.get_mission_runtime(self.task_id).get("checkpoint", {}).get("stop_reason"),
            "event_cursor": event_cursor,
            "shadow_cursor": shadow_cursor,
            "pending_reviews": pending_reviews,
            "shadow_reviews": db.list_shadow_reviews(self.task_id, limit=20),
            "active_locks": active_locks,
            "hypotheses": hypotheses,
            "findings": findings,
        }

    def _write_log(self, text: str):
        # 方案D: 同步推送到内存管道（前端 WebSocket 实时接收，按任务分流）
        try:
            logbus.append("ui", text, task_id=self.task_id)
        except Exception:
            pass
        try:
            with file_write_lock:
                os.makedirs(os.path.dirname(self.ui_log_path) or ".", exist_ok=True)
                with open(self.ui_log_path, "a", encoding="utf-8") as f:
                    f.write(text + "\n")
        except Exception:
            pass

    def _notify(self):
        """任务状态变化时广播 mission 事件（按任务）。"""
        try:
            logbus.broadcast_mission(self.to_dict(), task_id=self.task_id)
        except Exception:
            pass

    def _finalize_report(self, mission_history, round_state, target, task_id, project_id):
        """报告阶段：唯一节点 html_reporter 基于完整上下文 + 用户需求生成 MD + HTML。

        指挥官全程在摘要链中，最后一轮决策（含"进入总结"）已随 mission_history 传入。
        """
        if self.engine == "continuous":
            task = db.get_task(task_id) or {}
            if task.get("report_status") == "completed":
                self.current_report = json.loads(task.get("report_json") or "{}")
                return
            self.main_state = "REPORTING"
            db.update_task(task_id, report_status="running")
            self._notify()
            try:
                from mission_report import generate_report
                md_path, html_path = config.get_task_report_paths(target, task_id)
                db.reserve_runtime_budget(task_id, "report_runs")
                generate_report(task_id, md_path, html_path)
                self.current_report = {"md": md_path, "html": html_path}
                db.update_task(task_id, report_status="completed", report_json=json.dumps(self.current_report))
                usage = db.get_mission_runtime(task_id).get("usage") or {}
                self.budget_usage.update(usage)
                termination = db.get_mission_runtime(task_id).get("checkpoint", {}).get("stop_reason") or {}
                if termination.get("kind") == "budget":
                    self.status = "stopped"
                    self.main_state = "BUDGET_EXHAUSTED"
                    self.progress_summary = termination["message"]
                elif termination.get("kind") in {"agent_stop", "coverage_limit"}:
                    self.status = "stopped"
                    self.main_state = "STOPPED"
                    self.progress_summary = termination["message"]
                elif termination.get("kind") == "error" or (not usage.get("target_actions") and not self.stop_event.is_set()):
                    self.status = "failed"
                    self.last_error = self.last_error or "未完成目标测试，请查看任务诊断和覆盖限制"
                else:
                    self.status = "stopped" if self.stop_event.is_set() else "completed"
                    if termination.get("kind") == "autonomous_complete":
                        self.progress_summary = termination["message"]
                self._write_log("[RESULT] 报告已生成；报告阶段不消耗测试单元")
            except Exception:
                db.update_task(task_id, report_status="failed")
                raise
            self._notify()
            return
        if self.stop_event.is_set():
            self._write_log("[ERROR] ⏹ 任务已停止，跳过报告生成（可稍后继续）")
            return
        try:
            user_reqs = db.get_task_requirements(task_id) or ""
        except Exception:
            user_reqs = ""
        self._write_log("[AGENT] 📊 生成报告...")

        # 问题3: 生成带时间戳的报告文件名
        report_md_path, report_html_path = config.get_task_report_paths(target, task_id)
        self._write_log(f"[INFO] 📄 报告将保存为: {os.path.basename(report_md_path)}")

        report_state = {
            "target": target,
            "mission_history": mission_history,
            "user_requirements": user_reqs,
            "strategy": round_state.get("strategy", "") or "",
            "deputy_requirement": round_state.get("deputy_requirement", "") or "",
            "operator_command": round_state.get("operator_command", "") or "",
            "execution_result": round_state.get("execution_result", "") or "",
            "inspector_report": round_state.get("inspector_report", "") or "",
            "final_report": "",
            "final_html": "",
            "report_md_path": report_md_path,
            "report_html_path": report_html_path,
            "findings": db.list_findings(task_id),
            "hypotheses": db.list_hypotheses(task_id),
            "actions": db.list_actions(task_id, limit=200),
            "evidence_events": db.list_mission_events(task_id, limit=200),
        }

        reporting_graph = getattr(self, "_reporting_graph", None)
        if reporting_graph is None:
            reporting_graph = create_reporting_graph()
        reporting_graph.invoke(report_state)

        self._write_log("🎉 任务完成！")
        self.status = "completed"
        self._notify()

        # 报告生成阶段也会调用工具，补提一次资产
        try:
            from task_logging import take_tool_results as _tt
            _extract_assets_from_tool_results(
                project_id, task_id, _tt(task_id)
            )
        except Exception:
            pass

        if os.path.exists(report_md_path):
            self.current_report["md"] = report_md_path
            self._write_log(f"[RESULT] ✅ MD 报告已生成: {os.path.basename(report_md_path)}")

        if os.path.exists(report_html_path):
            self.current_report["html"] = report_html_path
            self._write_log(f"[RESULT] ✅ HTML 报告已生成: {os.path.basename(report_html_path)}")

        # 漏洞情报补充: 扫描报告中的 CVE，自动查询神龙漏洞库并追加附录
        try:
            _enrich_report_with_cve(report_md_path, report_html_path)
            if os.path.exists(report_md_path):
                self._write_log("📚 已补充漏洞情报附录（神龙漏洞库）")
        except Exception:
            pass

        if self.current_report:
            db.update_task(task_id, report_status="completed", report_json=json.dumps(self.current_report))

    def stop(self) -> bool:
        """请求停止本任务：置位停止事件 + 终止本任务子进程（不影响其他任务）。"""
        if self.running:
            self.stop_event.set()
            try:
                from task_logging import terminate_task_procs
                terminate_task_procs(self.task_id)
            except Exception:
                pass
            self.status = "stopping"
            self._notify()
            return True
        return False

    def _run_continuous(self, target, max_rounds, task_id, project_id, mission_history, round_base):
        """连续主线模式：一个 Agent 在测试单元内自行调用工具和完成局部验证。"""
        from continuous_agent import run_main_unit
        from continuous_runtime import ContinuousRuntime
        from catalog_gateway import CatalogExecutionGateway
        from mission_contract import in_scope
        from runtime_limits import BudgetExhausted
        task = db.get_task(task_id) or {}
        contract = json.loads(task.get("task_contract_json") or "{}")
        if not contract:
            from mission_contract import build_contract
            contract = build_contract(target, max_rounds)
        limits = contract["budgets"]
        runtime = ContinuousRuntime(
            task_id, CatalogExecutionGateway(task_id, contract, self.task_dir, self.stop_event),
            scope_check=lambda inv: in_scope(str(inv.get("target") or inv.get("url") or ""), contract),
            stop_event=self.stop_event,
            budget={**limits, "actions": None}, contract=contract,
        )
        runtime.checkpoint.pop("stop_reason", None)
        db.save_runtime_checkpoint(task_id, runtime.checkpoint)
        round_state = {}
        user_reqs = ""
        unit_base = runtime.usage.get("test_units", 0)
        attempts = 0
        idle_attempts = 0
        while limits["test_units"] is None or runtime.usage.get("test_units", 0) < limits["test_units"]:
            if self.stop_event.is_set():
                break
            attempts += 1
            if max_rounds and attempts > max_rounds + 3:
                runtime.checkpoint["stop_reason"] = {"kind": "coverage_limit",
                    "message": "测试未完成：多次准备或工具失败未能推进目标验证，请检查执行链路或补充条件。"}
                db.save_runtime_checkpoint(task_id, runtime.checkpoint)
                db.append_mission_event(task_id, "diagnostic", summary="连续准备/空转达到上限，结束测试")
                break
            cur_round = round_base + runtime.usage.get("test_units", 0) - unit_base + 1
            self.current_round = cur_round
            self.main_state = "OBSERVING"
            try:
                user_reqs = db.get_task_requirements(task_id) or ""
            except Exception:
                user_reqs = ""
            unit_label = str(round_base + max_rounds) if max_rounds else "AI 自主结束"
            self._write_log(f"[RESULT] Continuous unit {cur_round}/{unit_label} 开始")
            self._notify()
            before = runtime.usage.get("target_actions", 0)
            try:
                runtime._check_stopped()
                round_state = run_main_unit(
                    target, user_reqs, mission_history, cur_round,
                    round_base + max_rounds if max_rounds else 0, runtime=runtime,
                )
            except BudgetExhausted as exc:
                reason = exc.to_dict()
                runtime.checkpoint["stop_reason"] = reason
                db.save_runtime_checkpoint(task_id, runtime.checkpoint)
                db.append_mission_event(task_id, "diagnostic", payload=reason, summary=reason["message"])
                self._write_log("[BUDGET] " + reason["message"])
                round_state = {"main_decision": {"decision": "stop", "reason": reason["message"]}, "budget_stop": True,
                               "progress_summary": reason["message"]}
            except PermissionError as exc:
                db.append_mission_event(task_id, "diagnostic", summary=str(exc)[:500])
                break
            if runtime.usage.get("target_actions", 0) > before:
                runtime._reserve_budget("test_units")
                idle_attempts = 0
            else:
                idle_attempts += 1
                self._write_log("[MAIN] 本次仅准备或工具失败，不扣测试单元")
            self.current_round = round_base + runtime.usage.get("test_units", 0) - unit_base
            self.budget_usage["rounds"] = runtime.usage.get("test_units", 0)
            self.main_state = "DECIDING"
            self.budget_usage.update(runtime.usage)
            self.progress_summary = str(round_state.get("progress_summary") or "")[:80]
            self._notify()
            try:
                parsed = round_state.get("main_decision") or {}
                if not round_state.get("budget_stop"):
                    from mission_exploration import review_completion
                    parsed = review_completion(runtime, parsed)
                    round_state["main_decision"] = parsed
                    round_state["inspector_report"] = json.dumps(parsed, ensure_ascii=False)
                    round_state["progress_summary"] = parsed.get("next_intent", "")
                if max_rounds and idle_attempts >= 3 and parsed.get("decision") not in {"stop", "report"}:
                    runtime.checkpoint["stop_reason"] = {"kind": "coverage_limit",
                        "message": "连续三次推进未产生新的目标动作，任务暂时停止；测试覆盖尚未完成，请检查阻塞原因或补充条件。"}
                    parsed["decision"] = "stop"
                    db.save_runtime_checkpoint(task_id, runtime.checkpoint)
                if parsed.get("runtime_error"):
                    self.last_error = parsed["runtime_error"]
                    runtime.checkpoint["stop_reason"] = {"kind": "error", "message": self.last_error}
                    db.save_runtime_checkpoint(task_id, runtime.checkpoint)
                elif parsed.get("decision") == "stop" and not round_state.get("budget_stop") and runtime.checkpoint.get("stop_reason", {}).get("kind") not in {"coverage_limit", "autonomous_complete"}:
                    runtime.checkpoint["stop_reason"] = {"kind": "agent_stop",
                        "message": "主线提前停止：" + str(parsed.get("reason") or parsed.get("next_intent") or "未提供原因")[:2000]}
                    db.save_runtime_checkpoint(task_id, runtime.checkpoint)
                for hyp in parsed.get("hypothesis_updates") or []:
                    if isinstance(hyp, dict) and hyp.get("id"):
                        db.upsert_hypothesis(
                            task_id, hyp["id"], hyp.get("claim", ""),
                            hyp.get("status", "open"), hyp.get("evidence_ids") or [],
                            hyp.get("reason", ""),
                        )
                for finding in parsed.get("findings") or []:
                    if isinstance(finding, dict) and finding.get("id"):
                        db.upsert_finding(
                            task_id, finding["id"], finding.get("title") or finding.get("claim", ""),
                            finding.get("status", "uncertain"), finding.get("severity", ""),
                            finding.get("evidence_ids") or [], finding.get("verification") or {},
                        )
            except Exception as exc:
                self._write_log(f"[MAIN] ⚠️ 结构化状态保存失败: {str(exc)[:160]}")
            mission_history += _build_round_history(cur_round, round_state)
            try:
                db.add_message(
                    task_id, "assistant",
                    str(round_state.get("inspector_report") or round_state.get("strategy") or ""),
                    agent_name="连续主线", round=cur_round,
                )
                db.update_task(task_id, current_round=self.current_round)
                from task_logging import take_trace
                trace = take_trace(task_id)
                if trace:
                    db.add_message(task_id, "trace", "\n".join(_merge_trace_lines(trace)),
                                   agent_name="思考与回复", round=cur_round)
            except Exception:
                pass
            try:
                from mission_assets import sync_assets
                sync_assets(task_id, contract)
            except Exception:
                pass
            shadow_agent = agent_manager.agent_manager.get_agent("shadow") or {}
            if not round_state.get("budget_stop") and self.shadow_review == "async" and shadow_agent.get("enabled", False):
                try:
                    from shadow_review import schedule_if_needed, expire_stale_reviews, run_review_async
                    expire_stale_reviews(task_id, __import__("database").mission_event_cursor(task_id))
                    review = schedule_if_needed(task_id)
                    if review:
                        self._write_log(
                            f"[SHADOW] 🕶️ 已排队异步审查 {review['review_id']} "
                            f"(events {review['from_cursor']}..{review['to_cursor']})"
                        )
                        run_review_async(
                            review, target=target,
                            task_contract={"task_id": task_id, "target": target},
                            current_hypotheses=db.list_hypotheses(task_id),
                            main_decision=round_state.get("main_decision") or {},
                        )
                except Exception as exc:
                    self._write_log(f"[SHADOW] ⚠️ 审查调度失败: {str(exc)[:160]}")
            decision = (round_state.get("main_decision") or {}).get("decision", "continue")
            self.main_state = "REPORTING" if decision == "report" else ("STOPPED" if decision == "stop" else "OBSERVING")
            if not round_state.get("budget_stop"):
                self._write_log(f"[RESULT] ✅ Continuous unit {cur_round} 完成: {decision}")
            if decision in ("stop", "report"):
                break
        return mission_history, round_state

    def run(self):
        """任务主流程（worker 线程入口）。"""
        from task_logging import set_task_context
        set_task_context(
            task_id=self.task_id,
            ui_path=self.ui_log_path,
            core_path=self.core_log_path,
            scene_hint=self.scene_prompt,
            stop_event=self.stop_event,
            work_dir=self.task_dir,
        )
        target = self.target
        max_rounds = self.max_rounds
        task_id = self.task_id
        project_id = self.project_id
        try:
            if not os.environ.get("OPENAI_API_KEY") and not any(
                os.environ.get(f"{role}_API_KEY")
                for role in (["MAIN"] if self.engine == "continuous" else ["STRATEGIST", "DEPUTY", "OPERATOR", "INSPECTOR"])
            ):
                raise ValueError("API Keys not found!")

            assault_graph = create_assault_graph()
            reporting_graph = create_reporting_graph()
            self._reporting_graph = reporting_graph

            # 续跑: 初始 mission_history 注入历史任务上下文，轮次从历史接续
            resume_ctx = self.resume_ctx or {"history": "", "round_base": 0}
            mission_history = resume_ctx.get("history", "") or ""
            round_base = int(resume_ctx.get("round_base") or 0)
            total_rounds = round_base + max_rounds

            if self.engine == "continuous":
                mission_history, round_state = self._run_continuous(
                    target, max_rounds, task_id, project_id, mission_history, round_base
                )
                self._finalize_report(mission_history, round_state, target, task_id, project_id)
                return

            # 循环检测状态（防 AI 重复循环）
            last_signature = ""
            repeat_count = 0
            no_progress_count = 0
            round_state: dict = {}

            # 会话压缩配置（DB settings；旧轮压缩、近轮全文）
            compress_cfg = _get_compress_config()

            # 对话式循环：安全上限 max_rounds（用户可设置），用户随时可停止；
            # 指挥官可判断收尾提前结束；停止后可继续（resume）
            i = 0
            while not self.stop_event.is_set() and i < max_rounds:
                i += 1
                cur_round = round_base + i
                self.current_round = cur_round
                self._write_log(f"🔥 Round {cur_round}/{total_rounds} 开始")
                # 每轮广播 mission 事件（前端状态栏 x/xx 轮次计数实时更新）
                self._notify()

                # 每轮读取最新用户需求（插话/继续持久化，strategist 只认这一来源）
                try:
                    user_reqs = db.get_task_requirements(task_id) or ""
                except Exception:
                    user_reqs = ""

                state = {
                    "target": target,
                    "mission_history": mission_history,
                    "user_requirements": user_reqs,
                    "max_debate": self.debate_limit,
                    "current_round": cur_round,
                    "total_rounds": total_rounds,
                    "strategy": "",
                    "deputy_requirement": "",
                    "deputy_verdict": "",
                    "deputy_advice": "",
                    "debate_count": 0,
                    "operator_command": "",
                    "script_request": "",
                    "script_engine_result": "",
                    "execution_result": "",
                    "inspector_report": "",
                    "final_report": "",
                    "final_html": "",
                }

                round_state = assault_graph.invoke(state)

                # 验证官进度摘要 → 任务状态实时广播（前端"进度与资产图谱"展示）
                self.progress_summary = str(round_state.get("progress_summary") or "").strip()
                self._notify()

                # 循环检测: 策略/命令签名连续相同 → 注入"停止重复"系统提示
                strategy_text = str(round_state.get("strategy", "") or "").strip()
                cmd_text = str(round_state.get("operator_command", "") or "").strip()
                result_text = str(round_state.get("execution_result", "") or "").strip()
                signature = f"策略:{strategy_text}\n命令:{cmd_text}"
                if signature and signature == last_signature:
                    repeat_count += 1
                else:
                    repeat_count = 0
                    last_signature = signature
                if repeat_count >= 2:
                    mission_history += (
                        "\n[系统提示] 检测到连续 "
                        f"{repeat_count + 1} 轮策略/命令完全相同，说明当前思路陷入循环。"
                        "请立即停止重复，改用全新思路：换用不同工具、不同参数、"
                        "不同端口/路径，或先诊断为什么执行没有进展。"
                    )
                    self._write_log(
                        f"⚠️ 检测到策略/命令重复循环（连续 {repeat_count + 1} 轮），已注入系统提示"
                    )
                    repeat_count = 0

                # 连续无执行结果检测
                no_progress = (result_text == "" or result_text == "无输出")
                if no_progress:
                    no_progress_count += 1
                else:
                    no_progress_count = 0
                if no_progress_count >= 3:
                    mission_history += (
                        "\n[系统提示] 检测到连续多轮没有实际执行输出。"
                        "请检查：命令是否真正执行、工具路径是否存在、目标是否可达；"
                        "尝试更简单的探测命令，或改变攻击方向。"
                    )
                    self._write_log("⚠️ 检测到连续多轮无输出，已注入系统提示")
                    no_progress_count = 0

                # 完成契约：场景提示词定义完成标准；strategist 达成后在策略末尾输出 COMPLETION_MARKER，
                # 引擎据此提前收尾（不依赖任何中文关键词/证据检测）。
                completion_requested = has_completion_decision(strategy_text)

                # 跨轮累积: 本轮完整四件套全文追加进 mission_history（不摘要不截断）
                mission_history += _build_round_history(cur_round, round_state)

                # 会话压缩（滚动）：累计达到 min_rounds 后开始，每 min_rounds 轮压缩一次——
                # 早期轮次压缩为要点摘要，保留最近 keep_recent 轮全文（兼容续跑历史块）。
                # 触发只依赖已发生的 cur_round，不再绑定 total_rounds 上限比例（小轮数/提前收尾也能压）。
                if (
                    compress_cfg["enabled"]
                    and cur_round >= compress_cfg["min_rounds"]
                    and cur_round - int(getattr(self, "_last_compressed_round", 0)) >= compress_cfg["min_rounds"]
                ):
                    keep_recent = max(3, int(round(cur_round * compress_cfg["threshold_pct"] / 100.0)))
                    compress_until = cur_round - keep_recent
                    blocks = re.split(r"(?m)(?=^(?:===== Round \d+ |\[历史任务 Round \d+\]))", mission_history)
                    old_blocks, new_parts = [], []
                    for blk in blocks:
                        stripped = blk.strip()
                        m = re.match(r"^===== Round (\d+) ", stripped)
                        m2 = re.match(r"^\[历史任务 Round (\d+)\]", stripped)
                        if m and int(m.group(1)) <= compress_until and "完整记录" in blk:
                            old_blocks.append(blk)
                        elif m2 and int(m2.group(1)) <= compress_until:
                            old_blocks.append(blk)
                        else:
                            new_parts.append(blk)
                    if old_blocks:
                        self._write_log(
                            f"🗜️ 会话压缩: 调用压缩专家提炼 {len(old_blocks)} 个历史块（Round ≤{compress_until}，保留最近 {keep_recent} 轮全文）..."
                        )
                        import agents as _agents
                        summary = _agents.summarize_history("".join(old_blocks))
                        if summary:
                            mission_history = (
                                "\n【已压缩的历史轮次（由压缩专家提炼重点，完整记录见 mission.log）】\n"
                                + summary
                                + "\n"
                                + "".join(new_parts)
                            )
                            self._last_compressed_round = cur_round
                            self._write_log(
                                f"✅ 会话压缩完成: {len(old_blocks)} 个历史块 → 重点摘要（保留最近 {keep_recent} 轮全文）"
                            )

                # 模块5(修复): 每轮保存完整上下文到历史
                try:
                    if task_id:
                        round_parts = []
                        if round_state.get("strategy"):
                            round_parts.append(f"策略: {round_state['strategy']}")
                        if round_state.get("deputy_requirement"):
                            round_parts.append(f"需求: {round_state['deputy_requirement']}")
                        if round_state.get("operator_command"):
                            round_parts.append(f"命令: {round_state['operator_command']}")
                        if round_state.get("execution_result"):
                            round_parts.append(f"结果: {str(round_state['execution_result'])}")
                        if round_state.get("progress_summary"):
                            round_parts.append(f"进度: {str(round_state['progress_summary']).strip()}")
                        if round_parts:
                            db.add_message(task_id, "assistant", "\n".join(round_parts), agent_name="任务轮次", round=cur_round)
                            db.update_task(task_id, current_round=cur_round)
                except Exception:
                    pass

                # 模块4(收紧来源): 资产提取只来自工具调用真实输出（per-task）
                try:
                    from task_logging import take_tool_results as _tt
                    _extract_assets_from_tool_results(
                        project_id, task_id, _tt(task_id)
                    )
                except Exception:
                    pass

                # 模块12: 归档当轮流式思考/回复（role=trace）
                try:
                    from task_logging import take_trace
                    trace_lines = take_trace(task_id)
                    if task_id and trace_lines:
                        merged = _merge_trace_lines(trace_lines)
                        if merged:
                            db.add_message(task_id, "trace", "\n".join(merged),
                                           agent_name="思考与回复", round=cur_round)
                except Exception:
                    pass

                self._write_log(f"[RESULT] ✅ Round {cur_round} 完成")
                if completion_requested:
                    self._write_log("🎯 场景完成标准达成（收到独立完成标志），进入收尾")
                    break

            # 循环正常结束（达安全上限或用户停止）→ 生成报告
            if not self.stop_event.is_set() and i >= max_rounds:
                self._write_log(f"[INFO] ⏱️ 已达安全上限 {max_rounds} 轮，进入报告阶段")
            self._finalize_report(
                mission_history, round_state,
                target, task_id, project_id
            )

        except Exception as e:
            self.last_error = str(e)
            self.status = "failed"
            self.main_state = "FAILED"
            self._write_log(f"[ERROR] ❌ 任务失败: {str(e)}")

        finally:
            self.running = False
            if self.status in ("running", "stopping"):
                self.status = "idle"
            if self.stop_event.is_set() or self.status == "stopping":
                self.main_state = "PAUSED"
            elif self.status == "completed":
                self.main_state = "COMPLETED"
            self._notify()
            # 模块12(兜底): 归档残留的流式思考/回复
            try:
                from task_logging import take_trace
                leftover = take_trace(task_id)
                if task_id and leftover:
                    merged = _merge_trace_lines(leftover)
                    if merged:
                        db.add_message(task_id, "trace", "\n".join(merged),
                                       agent_name="思考与回复", round=0)
            except Exception:
                pass
            # 模块5: 更新任务状态（历史会话用）
            try:
                if task_id:
                    # 清理阶段不得覆盖 failed/completed 等已确定终态。
                    # 旧逻辑只看 stop_event，会把异常任务写成 completed。
                    if self.stop_event.is_set() or self.status == "stopping":
                        status = "stopped"
                    elif self.status == "failed":
                        status = "failed"
                    elif self.status == "completed":
                        status = "completed"
                    else:
                        # 正常离开主循环但报告节点未显式设置状态时，保持历史兼容。
                        status = "completed"
                    db.update_task(task_id, status=status)
            except Exception:
                pass
            # 清理任务工作目录残留? 保留目录（审计用）


class MissionManager:
    """多任务管理器：并发运行多个任务，各任务独立 worker。"""

    def __init__(self):
        self._workers: dict = {}
        self._lock = threading.Lock()
        self.active_task_id = None
        self._start_lock = threading.Lock()

    def _get(self, task_id):
        with self._lock:
            return self._workers.get(task_id)

    def start(self, *args, **kwargs):
        with self._start_lock:
            return self._start(*args, **kwargs)

    def _start(self, target: str = '', max_rounds: int = 50,
              project_id=None, task_title: str = "", resume_task_id=None, scene_id=None,
              requirement: str = "", debate_limit: int = 3, engine: str | None = None,
              shadow_review: str | None = None, budgets: dict | None = None,
              start_mode: str | None = None, targets: list[str] | None = None):
        target = (target or "").strip()
        if not 0 <= int(max_rounds) <= 1000:
            raise ValueError("测试单元必须在 0..1000 之间，0 表示 AI 自主结束")
        prior = db.get_task(resume_task_id) if resume_task_id else None
        if resume_task_id and not prior:
            raise ValueError("续跑任务不存在")
        active = self._get(resume_task_id) if prior else None
        if active and active.running:
            raise RuntimeError("该任务仍在运行，请使用插话或先停止任务")
        engine = engine or (prior.get("engine", "legacy") if prior else "continuous")
        shadow_review = shadow_review or (prior.get("shadow_review", "off") if prior else "off")
        if engine not in {"legacy", "continuous"} or shadow_review not in {"off", "async"}:
            raise ValueError("无效的引擎或影子审查配置")
        if int(max_rounds) == 0 and engine != "continuous":
            raise ValueError("AI 自主结束仅支持连续主线引擎")
        from mission_contract import build_contract, inherited_budget_overrides
        inherited = json.loads(prior.get("task_contract_json") or "{}") if prior else {}
        from mission_scope import resolve_start_scope
        start_mode = start_mode or inherited.get('start_mode', 'targets')
        if engine == 'legacy' and start_mode == 'language':
            raise ValueError('自然语言任务请使用连续主线引擎')
        target, scope = resolve_start_scope(target, targets, start_mode, requirement, inherited)
        if engine == 'legacy' and len(scope['targets']) != 1:
            raise ValueError('多目标任务请使用连续主线引擎')
        inherited_limits = inherited_budget_overrides(inherited)
        contract = build_contract(target, int(max_rounds), {**inherited_limits, **scope,
            "allow_unmetered_tools": inherited.get("allow_unmetered_tools", False),
            **(budgets or {})}) if engine == "continuous" else {}
        if contract:
            contract["allowance_budgets"] = dict(contract["budgets"])
        if prior:
            contract["resume_of"] = prior["id"]
        resuming = bool(prior and prior.get("engine") == engine == "continuous")
        if resuming and target != prior["target"]:
            raise ValueError("续跑不能修改目标；新目标请新建任务")
        prior_usage = db.get_mission_runtime(prior["id"]).get("usage", {}) if resuming else {}
        if resuming:
            for key in contract["budgets"]:
                if key != "wall_seconds" and contract["budgets"][key] is not None:
                    contract["budgets"][key] += int(prior_usage.get(key, 0))
            project_id = prior.get("project_id")

        # 清理已结束的 worker（保留最近 5 个）
        self.cleanup()

        # 问题修复: 未指定项目时归入固定的"临时项目"
        if project_id is None:
            project_id = db.get_or_create_project("临时项目")

        # 场景提示
        scene_prompt = ""
        scene_name = ""
        if scene_id:
            _sc = db.get_scene(scene_id)
            if _sc:
                scene_prompt = _sc.get("prompt") or ""
                scene_name = _sc.get("name") or ""

        # 模块3/5: 创建任务记录（max_rounds=对话式循环安全上限，debate_limit=谏言上限）
        try:
            debate_limit = max(0, int(debate_limit))
        except Exception:
            debate_limit = 3
        task_id = prior["id"] if resuming else db.create_task(project_id, task_title or target, target, max_rounds=int(max_rounds))
        effective = {"engine": engine, "shadow_review": shadow_review, "completion_mode": contract.get("completion_mode", "bounded"), "budgets": contract.get("budgets", {})}
        db.update_task(task_id, engine=engine, shadow_review=shadow_review,
                       effective_config_json=json.dumps(effective), task_contract_json=json.dumps(contract),
                       status="running", report_status="pending",
                       max_rounds=((int(prior.get("current_round") or 0) if resuming else 0) + int(max_rounds)) if max_rounds else 0)
        if resuming:
            db.configure_runtime_budget(task_id, {**contract["budgets"], "actions": None})
            for action in db.list_actions(task_id, statuses=["running"], limit=1000):
                db.update_action(task_id, action["action_id"], "unknown")
        # AI 自动任务标题（未手动指定标题时后台生成，不阻塞启动；失败回退 target）
        if not prior and not (task_title or "").strip():
            threading.Thread(
                target=_auto_title_worker,
                args=(task_id, target, requirement or ""),
                daemon=True,
                name=f"auto-title-{task_id}",
            ).start()
        try:
            unit_description = f"{max_rounds} 个测试单元" if max_rounds else "不限制测试单元，AI 自主结束"
            db.add_message(task_id, "user", f"目标: {target}，结束方式: {unit_description}")
            if debate_limit:
                db.update_task(task_id, debate_limit=debate_limit)
        except Exception:
            pass

        # P0-2: 任务专属工作目录（短 task_id 命名，杜绝域名截断歧义；写入 .target 记录原始目标）
        try:
            import agents as _agents
            task_dir = config.PROJECT_ROOT / "task_workspace" / f"task_{task_id}"
            task_dir.mkdir(parents=True, exist_ok=True)
            try:
                target_file = task_dir / ".target"
                if not target_file.exists():
                    target_file.write_text(str(target), encoding="utf-8")
            except Exception:
                pass
            _agents.set_task_work_dir(str(task_dir))
        except Exception:
            task_dir = config.PROJECT_ROOT / "task_workspace"
            task_dir.mkdir(parents=True, exist_ok=True)

        # 每任务独立日志文件（logs/ 目录）
        logs_dir = PROJECT_ROOT / "logs"
        logs_dir.mkdir(exist_ok=True)
        ui_log_path = str(logs_dir / f"ui_{task_id}.log")
        core_log_path = str(logs_dir / f"mission_{task_id}.log")

        # 写日志文件头
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for p, tag in ((ui_log_path, "UI"), (core_log_path, "CORE")):
            with file_write_lock:
                with open(p, "a" if resuming else "w", encoding="utf-8") as f:
                    f.write(f"=== {tag} 日志启动 {now_str} ===\n")
                    f.write(f"目标: {target}\n")
                    f.write(f"测试单元上限: {max_rounds if max_rounds else '不限制（AI 自主结束）'}\n")
                    f.write("=" * 80 + "\n\n")

        # 启动即注入的用户需求（续跑/新任务通用）：持久化 + 写日志标记
        # 续跑时先继承原任务的完整需求链，再追加本次需求
        if resume_task_id and not resuming:
            try:
                old_reqs = db.get_task_requirements(resume_task_id)
                if old_reqs.strip():
                    for line in old_reqs.splitlines():
                        line = line.strip()
                        if line:
                            db.append_task_requirement(task_id, line)
            except Exception:
                pass
        if (requirement or "").strip():
            try:
                db.append_task_requirement(task_id, f"【用户插话】{requirement.strip()}")
                with file_write_lock:
                    with open(core_log_path, "a", encoding="utf-8") as f:
                        f.write(f"\n[USER INTERRUPT] 用户插话: {requirement.strip()}\n")
            except Exception:
                pass

        # 续跑: 加载历史任务上下文
        resume_ctx = _load_resume_context(resume_task_id)

        worker = MissionWorker(
            task_id, target, max_rounds, project_id,
            ui_log_path, core_log_path, resume_ctx, scene_prompt, str(task_dir),
            debate_limit=debate_limit,
            shadow_review=shadow_review,
        )
        worker.engine = engine
        worker.effective_config = effective
        worker.display_max_rounds = int((db.get_task(task_id) or {}).get("max_rounds") or max_rounds)
        worker.current_round = int(resume_ctx.get("round_base") or 0)
        worker.running = True
        worker.status = "running"
        with self._lock:
            self._workers[task_id] = worker
        self.active_task_id = task_id

        worker._write_log(f"🚀 任务启动 - 目标: {target}")
        worker._write_log(f"[ENGINE] engine={engine}; shadow_review={shadow_review}; 报告不消耗测试单元")
        if scene_name:
            worker._write_log(f"🎯 场景: {scene_name}")
        if resume_task_id:
            worker._write_log(
                f"🔄 续跑任务: 已加载历史任务 #{resume_task_id} 的上下文"
                f"（已有 {resume_ctx['round_base']} 轮，将从 Round {resume_ctx['round_base'] + 1} 继续）"
            )
        worker._write_log(f"📁 任务工作目录: {task_dir.name}")
        worker._notify()

        worker.thread = threading.Thread(
            target=worker.run, daemon=True, name=f"mission-{task_id}"
        )
        worker.thread.start()
        return worker.to_dict()

    def stop(self, task_id=None):
        """停止指定任务（默认最近启动的任务）。"""
        tid = task_id or self.active_task_id
        worker = self._get(tid)
        if worker and worker.running:
            return worker.stop()
        return False

    def status(self, task_id=None):
        """单任务状态（默认最近启动的任务）。"""
        tid = task_id or self.active_task_id
        worker = self._get(tid)
        if worker:
            return worker.to_dict()
        if tid:
            archived = next((s for s in self.list_status() if s.get("task_id") == tid), None)
            if archived:
                return archived
        return {
            "running": False, "status": "idle",
            "report": {"md": "", "html": ""}, "last_error": "",
            "target": "", "task_id": None,
            "current_round": 0, "max_rounds": 0,
        }

    def list_status(self) -> list:
        """所有任务状态（运行中 worker + 最近 DB 任务），供前端任务列表。"""
        with self._lock:
            workers = list(self._workers.values())
        out = [w.to_dict() for w in workers]
        try:
            known = {w.task_id for w in workers}
            for t in db.list_tasks()[:20]:
                if t["id"] in known:
                    continue
                out.append({
                    'targets': json.loads(t.get('task_contract_json') or '{}').get('targets', [t.get('target')]),
                    'start_mode': json.loads(t.get('task_contract_json') or '{}').get('start_mode', 'targets'),
                    'scope': {key: json.loads(t.get('task_contract_json') or '{}').get(key, []) for key in ('scope_hosts', 'scope_roots', 'excluded_hosts')},
                    "running": False,
                    "status": t.get("status"),
                    "report": json.loads(t.get("report_json") or "{}"),
                    "engine": t.get("engine", "legacy"),
                    "shadow_review": t.get("shadow_review", "off"),
                    "shadow_reviews": db.list_shadow_reviews(t["id"], limit=20),
                    "effective_config": json.loads(t.get("effective_config_json") or "{}"),
                    "budget_usage": db.get_mission_runtime(t["id"]).get("usage", {}),
                    "stop_reason": db.get_mission_runtime(t["id"]).get("checkpoint", {}).get("stop_reason"),
                    "report_status": t.get("report_status", "pending"),
                    "last_error": "",
                    "target": t.get("target"),
                    "task_id": t["id"],
                    "current_round": t.get("current_round"),
                    "max_rounds": t.get("max_rounds"),
                })
        except Exception:
            pass
        return out

    def ui_log_path(self, task_id) -> str:
        worker = self._get(task_id)
        if worker:
            return worker.ui_log_path
        if task_id:
            return str(PROJECT_ROOT / "logs" / f"ui_{int(task_id)}.log")
        # 兼容旧路径（无 worker 时回退全局）
        return UI_LOG_FILE_PATH

    def cleanup(self):
        """清理已结束的 worker（保留最近 5 个）。"""
        with self._lock:
            done = [tid for tid, w in self._workers.items() if not w.running]
            for tid in done[:-5]:
                self._workers.pop(tid, None)


mission_manager = MissionManager()


def _auto_title_worker(task_id, target, requirement):
    """后台线程：用 LLM 为任务生成简洁标题（尽力而为，失败保留原标题）。"""
    try:
        import agents as _agents
        title = _agents.generate_task_title(target, requirement)
        if title:
            db.update_task(task_id, title=title)
    except Exception:
        pass



# ============================================================
# FastAPI 应用
# ============================================================
@asynccontextmanager
async def lifespan(app: FastAPI):
    db.verify_schema()
    from tool_catalog import start_discovery
    start_discovery()
    # 方案D: 注入主事件循环，供工作线程跨线程投递 WS 广播
    logbus.attach_loop(asyncio.get_running_loop())
    # 清理历史误判资产（幂等）：假域名、噪音 URL 等
    _cleanup_legacy_assets()
    # MCP session manager 生命周期（若已挂载 /mcp）
    if mcp_server is not None:
        async with mcp_server.lifespan():
            yield
    else:
        yield


app = FastAPI(title="AutoPT", version="2.1.5", lifespan=lifespan)

# 外部调用 API（/api/v1/*，API Key 鉴权，见 external_api.py）
import external_api
app.include_router(external_api.router)

# MCP Server（/mcp，streamable HTTP）：供 Claude Desktop / Cursor 等 MCP 客户端调用
# 挂载失败（未安装 mcp SDK）时优雅降级，不影响其余功能
try:
    import mcp_server
    app.mount("/mcp", mcp_server.streamable_app())
    print("[MCP] MCP Server 已挂载: /mcp（API Key 鉴权，见 external_api.gate_check）")
except Exception as _mcp_err:
    mcp_server = None
    print(f"[WARN] MCP Server 未挂载（安装 mcp SDK 后重启生效）: {_mcp_err}")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- 鉴权中间件（API 全部需要登录，白名单除外） ----------
_PUBLIC_API_PATHS = {"/api/auth/login", "/api/health"}


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    # 外部调用 API（/api/v1/*）：不校验 UI 登录 token，由 external_api 路由内的
    # API Key 鉴权依赖负责（见 external_api.require_scope）
    if path.startswith("/api/v1/"):
        return await call_next(request)
    if path.startswith("/api/") and path not in _PUBLIC_API_PATHS:
        # 优先 Header；window.open/iframe 下载场景无法带 Header，回退 query ?token=
        token = request.headers.get("authorization", "").replace("Bearer ", "").strip()
        if not token:
            token = request.query_params.get("token", "")
        if not auth_manager.validate(token):
            return JSONResponse({"detail": "未登录或登录已过期"}, status_code=401)
    return await call_next(request)


# ---------- 静态资产缓存（哈希文件名可长缓存，index.html 由 SPA 路由负责 no-cache） ----------
@app.middleware("http")
async def asset_cache_middleware(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    # 带内容哈希的构建产物：文件名变化即内容变化，可安全长缓存
    if response.status_code == 200 and (path.startswith("/assets/")):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


# ---------- MCP /mcp 鉴权中间件（外部 MCP 客户端经 API Key 调用） ----------
@app.middleware("http")
async def mcp_auth_middleware(request: Request, call_next):
    """/mcp 入口的 API Key 校验（Header 或 ?token=）+ 网关策略（限流/IP 白名单）。

    MCP 工具内部再把 Key 透传给 REST v1，作用域/审计在业务层统一执行。
    """
    if not request.url.path.startswith("/mcp"):
        return await call_next(request)
    if not mcp_server:
        return JSONResponse({"detail": "MCP Server 未启用（未安装 mcp SDK）"}, status_code=404)
    # MCP 开关（DB settings EXT_MCP_ENABLED，默认开启；设置页可切换）
    try:
        mcp_enabled = str(db.get_setting("EXT_MCP_ENABLED", "true") or "true").lower() in ("1", "true", "yes", "on")
    except Exception:
        mcp_enabled = True
    if not mcp_enabled:
        return JSONResponse({"detail": "MCP 服务已禁用（可在系统设置中开启）"}, status_code=503)
    # 内层 SDK app 的端点路由要求精确尾斜杠（Route('/')），裸路径 /mcp 会 307/405；
    # 这里统一补斜杠，客户端无论写 /mcp 还是 /mcp/ 都能用
    if not request.url.path.endswith("/"):
        request.scope["path"] += "/"
        if request.scope.get("raw_path"):
            request.scope["raw_path"] += b"/"
    token = (
        request.headers.get("authorization", "").replace("Bearer ", "").strip()
        or request.query_params.get("token", "")
    )
    rec = api_keys.verify(token)
    if not rec:
        return JSONResponse({"detail": "无效或已禁用的 API Key"}, status_code=401)
    gate = external_api.gate_check(request, rec)
    if gate:
        return JSONResponse({"detail": gate[1]}, status_code=gate[0])
    mcp_server.set_auth_context(request)
    return await call_next(request)


def _bearer_token(request: Request) -> str:
    return request.headers.get("authorization", "").replace("Bearer ", "").strip()


# ---------- 请求体模型 ----------
class MissionStartReq(BaseModel):
    target: str = ''
    targets: list[str] | None = None
    start_mode: Literal['language', 'targets'] | None = None
    max_rounds: int = 50        # 0 = autonomous completion; positive = unit allowance.
    project_id: int | None = None
    task_title: str = ""
    resume_task_id: int | None = None
    scene_id: int | None = None
    requirement: str = ""       # 启动时注入的用户需求（续跑/新任务通用）
    debate_limit: int = 3       # 指挥官/副官谏言回炉重试上限（用户可设置）
    engine: Literal["legacy", "continuous"] | None = None
    shadow_review: Literal["off", "async"] | None = None
    budgets: dict | None = None


class TaskInputReq(BaseModel):
    """统一用户输入：运行中=插话；已停止=继续（恢复+追加需求）。"""
    content: str = ""
    rounds: int | None = None   # 继续时可选指定轮次（安全上限），None=用任务原上限
    budgets: dict | None = None


class InterruptReq(BaseModel):
    text: str = ""


class ProjectCreateReq(BaseModel):
    name: str
    description: str = ""


class SceneCreateReq(BaseModel):
    name: str
    description: str = ""
    prompt: str = ""


class ResumeReq(BaseModel):
    requirement: str = ""
    target: str = ""


class EnvSaveReq(BaseModel):
    updates: dict = {}


class AgentCreateReq(BaseModel):
    key: str
    role: str
    goal: str = ""
    backstory: str = ""
    tools: list = []
    enabled: bool = True


class AgentUpdateReq(BaseModel):
    role: str = ""
    goal: str = ""
    backstory: str = ""
    tools: list = []
    enabled: bool | None = None


class SkillCreateReq(BaseModel):
    name: str
    title: str = ""
    description: str = ""
    content: str = ""


class RagEntryReq(BaseModel):
    title: str
    content: str
    category: str = "general"


class RagCollectReq(BaseModel):
    task_id: int
    task_title: str = ""


class RagSearchReq(BaseModel):
    query: str
    limit: int = 5
    category: str | None = None


class ReportsDeleteReq(BaseModel):
    names: list[str] = []


class BatchIdsReq(BaseModel):
    """批量删除请求体（RAG 条目 / 资产 / 任务 / 场景共用）。"""
    ids: list[int] = []


class ReportAssistantReq(BaseModel):
    task_id: int
    scene_id: int | None = None   # 场景（报告倾向种类，来自 scenes 表）
    extra_notes: str = ""         # 用户补充说明


class ConsultAskReq(BaseModel):
    question: str = ""


# ---------- 健康检查 / 概览 ----------
@app.get("/api/health")
def health():
    return {"ok": True, "app": "AutoPT", "version": "2.1.5"}


# ---------- 鉴权 ----------
class LoginReq(BaseModel):
    username: str
    password: str


class ChangePwdReq(BaseModel):
    old_password: str
    new_password: str


class ChangeUsernameReq(BaseModel):
    password: str
    new_username: str


@app.post("/api/auth/login")
def login(req: LoginReq):
    if not auth_manager.verify_login(req.username, req.password):
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    token = auth_manager.create_token(req.username)
    return {"token": token, "username": req.username}


@app.post("/api/auth/logout")
def logout(request: Request):
    auth_manager.revoke(_bearer_token(request))
    return {"ok": True}


@app.get("/api/auth/me")
def auth_me(request: Request):
    username = auth_manager.validate(_bearer_token(request))
    if not username:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    return {"username": username}


@app.post("/api/auth/password")
def change_password(request: Request, req: ChangePwdReq):
    username = auth_manager.validate(_bearer_token(request))
    if not username:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    if not req.new_password or len(req.new_password) < 6:
        raise HTTPException(status_code=400, detail="新密码至少 6 位")
    if not auth_manager.change_password(username, req.old_password, req.new_password):
        raise HTTPException(status_code=400, detail="旧密码错误")
    return {"ok": True}


@app.post("/api/auth/username")
def change_username(request: Request, req: ChangeUsernameReq):
    """修改用户名（需校验当前密码）；成功后当前 token 失效，需重新登录。"""
    username = auth_manager.validate(_bearer_token(request))
    if not username:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    new_username = auth_manager.change_username(username, req.password, req.new_username)
    if not new_username:
        raise HTTPException(status_code=400, detail="修改失败：密码错误或用户名已存在")
    return {"ok": True, "username": new_username}


@app.get("/api/overview")
def overview():
    """首页概览统计。"""
    tasks = db.list_tasks()
    projects = db.list_projects()
    assets_total = sum(len(db.list_assets(p["id"])) for p in projects)
    report_count = len(list_reports())
    return {
        "task_count": len(tasks),
        "project_count": len(projects),
        "asset_count": assets_total,
        "report_count": report_count,
        "mission": mission_status(),
    }


# ---------- 任务控制（多任务并发） ----------
@app.post("/api/mission/start")
def mission_start(req: MissionStartReq):
    try:
        result = mission_manager.start(
            target=req.target,
            max_rounds=req.max_rounds,
            project_id=req.project_id,
            task_title=req.task_title,
            resume_task_id=req.resume_task_id,
            scene_id=req.scene_id,
            requirement=req.requirement,
            debate_limit=req.debate_limit,
            engine=req.engine,
            shadow_review=req.shadow_review,
            budgets=req.budgets,
            start_mode=req.start_mode,
            targets=req.targets,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return result


@app.post("/api/mission/stop")
def mission_stop(task_id: int | None = None):
    stopped = mission_manager.stop(task_id)
    return {"stopped": stopped, **mission_manager.status(task_id)}


@app.post("/api/interrupt")
def interrupt(req: InterruptReq, task_id: int | None = None):
    """兼容壳：插话统一走 /api/tasks/{id}/input。"""
    if not task_id:
        raise HTTPException(status_code=400, detail="请指定任务")
    return task_input(task_id, TaskInputReq(content=req.text))


@app.post("/api/tasks/{task_id}/input")
def task_input(task_id: int, req: TaskInputReq):
    """统一用户输入：运行中=插话（追加需求）；已停止=继续（恢复+追加需求）。"""
    content = (req.content or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="请输入内容")
    t = db.get_task(task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")

    worker = mission_manager._get(task_id)
    if worker and worker.running:
        if worker.main_state == 'REPORTING':
            raise HTTPException(status_code=409, detail='任务正在生成报告，请完成后继续发送指令')
        # MAIN reads appended requirements at the next model-call checkpoint.
        from mission_scope import interpret_instruction, needs_scope_interpretation
        current_contract = json.loads(t.get('task_contract_json') or '{}')
        scope_intent = None
        if t.get('engine') == 'continuous' and needs_scope_interpretation(content):
            try:
                intent = interpret_instruction(content, current_contract)
                if intent['changes_scope']:
                    scope_intent = intent
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            updated_contract = db.apply_task_instruction(task_id, f'【用户插话】{content}', scope_intent)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if scope_intent is not None:
            db.append_mission_event(task_id, 'observation', actor='user', payload={'type': 'scope_updated',
                'scope_revision': updated_contract['scope_revision'], 'targets': updated_contract['targets'],
                'scope_roots': updated_contract['scope_roots'], 'excluded_hosts': updated_contract['excluded_hosts']}, summary='用户指令更新任务范围')
            worker._write_log('[USER] 任务范围已更新，主线将在下一检查点使用新范围')
            worker._notify()
        worker._write_log("[USER] 已接收人工插话，等待主线读取")
        try:
            with file_write_lock:
                os.makedirs(os.path.dirname(worker.core_log_path) or ".", exist_ok=True)
                with open(worker.core_log_path, "a", encoding="utf-8") as f:
                    f.write(f"\n[USER INTERRUPT] 用户插话: {content}\n")
        except Exception:
            pass
        return {"ok": True, "mode": "interrupt", "task_id": task_id, 'scope_updated': scope_intent is not None}

    # 已停止/无运行 worker → 继续：以原任务为基底续跑，携带需求
    target = (t.get("target") or "").strip()
    if not target:
        raise HTTPException(status_code=400, detail="原任务无目标，无法继续")
    max_rounds = int(req.rounds if req.rounds is not None else t.get("max_rounds", 50))
    try:
        debate_limit = int(t.get("debate_limit") or 3)
    except Exception:
        debate_limit = 3
    now_ts = datetime.now().strftime("%H:%M:%S")
    result = mission_start(MissionStartReq(
        target=target,
        max_rounds=max_rounds,
        project_id=t.get("project_id"),
        task_title=f"{t.get('title') or target}（续） {now_ts}",
        resume_task_id=task_id,
        requirement=content,
        debate_limit=debate_limit,
        engine=t.get("engine", "legacy"),
        shadow_review=t.get("shadow_review", "off"),
        budgets=req.budgets,
    ))
    return {"ok": True, "mode": "continue", "task": result}


def mission_status() -> dict:
    """兼容接口: 最近启动任务的状态（前端任务列表用 /api/missions）。"""
    st = mission_manager.status()
    return {
        "running": st["running"],
        "status": st["status"],
        "report": st["report"],
        "last_error": st["last_error"],
        "target": st["target"],
        "last_task_id": st["task_id"],
    }


@app.get("/api/mission/status")
def get_mission_status(task_id: int | None = None):
    return mission_manager.status(task_id)


@app.get("/api/missions")
def list_missions():
    """所有任务状态（任务列表：运行中 + 最近任务）。"""
    return mission_manager.list_status()


# ---------- 场景（任务类型） ----------
@app.get("/api/scenes")
def list_scenes():
    return db.list_scenes()


@app.post("/api/scenes")
def create_scene(req: SceneCreateReq):
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="场景名称不能为空")
    db.create_scene(name, req.description.strip(), req.prompt.strip())
    return {"ok": True}


@app.delete("/api/scenes/{scene_id}")
def delete_scene(scene_id: int):
    db.delete_scene(scene_id)
    return {"ok": True}


@app.post("/api/scenes/batch-delete")
def scenes_batch_delete(req: BatchIdsReq):
    """批量删除场景（内置场景自动跳过）。"""
    return {"ok": True, "deleted": db.batch_delete_scenes(req.ids)}


# ---------- 日志轮询（与原 LogPollingManager 语义一致） ----------
@app.get("/api/logs/poll")
def logs_poll(position: int = 0, size: int = 0, meta_only: int = 0, task_id: int | None = None):
    """meta_only=1 时只返回文件尾部游标（position/size），不返回内容。
    多任务: task_id 指定读取某任务的日志文件（默认最近任务）。"""
    log_path = mission_manager.ui_log_path(task_id)
    try:
        if not os.path.exists(log_path):
            return {"position": 0, "size": 0, "content": "", "mission": mission_manager.status(task_id)}

        current_size = os.path.getsize(log_path)

        # 文件被截断（新任务重建）→ 从头读
        if current_size < size:
            position = 0

        if meta_only:
            return {
                "position": current_size,
                "size": current_size,
                "content": "",
                "mission": mission_manager.status(task_id),
            }

        if current_size == size:
            return {"position": position, "size": current_size, "content": "", "mission": mission_manager.status(task_id)}

        with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
            f.seek(position)
            new_content = f.read()
            new_position = f.tell()

        # 与 gui_app 相同：去除"文件读取成功"等冗余信息
        new_content = re.sub(r"\(文件大小:\s*\d+\s*字符\)\s*完整内容：?", "", new_content)

        return {
            "position": new_position,
            "size": current_size,
            "content": new_content,
            "mission": mission_manager.status(task_id),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"日志轮询错误: {str(e)}")


@app.get("/api/logs/clear")
def logs_clear():
    """清空当前终端显示（不触碰任务日志文件）。"""
    return {"ok": True}


# ---------- 方案D: WebSocket 实时日志推送 ----------
@app.websocket("/ws/logs")
async def ws_logs(websocket: WebSocket):
    """实时日志通道：写入即推送（毫秒级）。
    协议（JSON 文本）：
      服务端 → {type: hello|log|mission|resync|pong}
      客户端 → {type: resume, last_seq} | {type: ping}
    连接需携带 ?token= 登录 token（鉴权）；?task_id= 订阅指定任务的日志流。
    """
    token = websocket.query_params.get("token", "")
    if not auth_manager.validate(token):
        await websocket.close(code=4401)
        return
    task_id = websocket.query_params.get("task_id")
    try:
        task_id = int(task_id) if task_id else None
    except (TypeError, ValueError):
        task_id = None
    await websocket.accept()
    await logbus.handle_connection(websocket, task_id=task_id)


# ---------- 项目与资产 ----------
@app.get("/api/projects")
def list_projects():
    projects = db.list_projects()
    # 性能优化: 用单条聚合查询统计各项目资产数量，替代逐项目 list_assets（N+1）
    counts = db.asset_counts_by_project()
    for p in projects:
        p["assets"] = []
        p["asset_counts"] = counts.get(p["id"], {})
    return projects


@app.post("/api/projects")
def create_project(req: ProjectCreateReq):
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="项目名称不能为空")
    pid = db.get_or_create_project(name)
    if req.description.strip():
        db.update_project(pid, description=req.description.strip())
    return {"id": pid, "name": name}


@app.delete("/api/projects/{project_id}")
def delete_project(project_id: int):
    db.delete_project(project_id)
    return {"ok": True}


@app.post("/api/projects/batch-delete")
def projects_batch_delete(req: BatchIdsReq):
    """批量删除项目（其任务与资产级联删除）。"""
    return {"ok": True, "deleted": db.batch_delete_projects(req.ids)}


@app.get("/api/projects/{project_id}/assets")
def list_project_assets(project_id: int):
    return db.list_assets(project_id)


@app.delete("/api/assets/{asset_id}")
def delete_asset(asset_id: int):
    db.delete_asset(asset_id)
    return {"ok": True}


# ---------- 历史会话 ----------
@app.get("/api/tasks")
def list_tasks(project_id: int | None = None):
    return db.list_tasks(project_id)


@app.get("/api/tasks/{task_id}")
def get_task(task_id: int):
    t = db.get_task(task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    return t


@app.get("/api/tasks/{task_id}/messages")
def list_task_messages(task_id: int):
    return db.list_messages(task_id)


@app.get("/api/tasks/{task_id}/assets")
def list_task_assets(task_id: int):
    """指定任务的资产（资产图谱数据源）。"""
    return db.list_assets_by_task(task_id)


@app.post("/api/tasks/batch-delete")
def tasks_batch_delete(req: BatchIdsReq):
    """批量删除历史会话（messages 级联删除）。"""
    return {"ok": True, "deleted": db.batch_delete_tasks(req.ids)}


@app.post("/api/assets/batch-delete")
def assets_batch_delete(req: BatchIdsReq):
    """批量删除资产。"""
    return {"ok": True, "deleted": db.batch_delete_assets(req.ids)}


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: int):
    db.delete_task(task_id)
    return {"ok": True}


@app.post("/api/tasks/{task_id}/resume")
def resume_task(task_id: int, req: ResumeReq):
    """恢复会话（兼容壳）：需求写入任务持久化，前端跳回任务页并预填目标。"""
    t = db.get_task(task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    if req.requirement.strip():
        try:
            db.append_task_requirement(task_id, f"【用户插话】{req.requirement.strip()}")
        except Exception:
            pass
    target = req.target.strip() or t.get("target", "")
    return {"ok": True, "target": target}


# ---------- 报告中心 ----------
@app.get("/api/reports")
def list_reports():
    from report_store import list_report_groups
    return list_report_groups(Path(config.REPORTS_DIR))


@app.delete("/api/reports")
def delete_reports(req: ReportsDeleteReq):
    """按文件名删除报告（同一任务组的 md/html 一起删）。"""
    reports_dir = Path(config.REPORTS_DIR)
    deleted = []
    for name in req.names:
        # 防路径穿越
        if "/" in name or "\\" in name or ".." in name:
            continue
        p = reports_dir / name
        try:
            if p.exists() and p.is_file():
                os.remove(p)
                deleted.append(name)
                if p.suffix.lower() in {".md", ".html"}:
                    p.with_suffix(".json").unlink(missing_ok=True)
        except Exception:
            pass
    return {"deleted": deleted}


@app.get("/api/reports/file")
def get_report_file(name: str, download: int = 0):
    """查看/下载报告文件（仅限 reports 目录内）。
    download=0 时 Content-Disposition: inline（iframe 预览用），1 时 attachment（下载用）。"""
    if "/" in name or "\\" in name or ".." in name:
        raise HTTPException(status_code=400, detail="非法文件名")
    p = Path(config.REPORTS_DIR) / name
    if not p.exists() or not p.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    media_type = "text/html; charset=utf-8" if p.suffix.lower() == ".html" else "text/markdown; charset=utf-8"
    return FileResponse(
        str(p),
        media_type=media_type,
        filename=p.name,
        content_disposition_type="attachment" if download else "inline",
    )


def _md_to_text(md: str) -> str:
    """Markdown 转纯文本（报告 TXT 导出用，点击导出时才生成）。"""
    lines = []
    for line in md.splitlines():
        s = line.rstrip()
        if s.startswith('<details class="request-group">'):
            import html
            summary = re.search(r"<summary>(.*?)</summary>", s)
            if summary:
                lines.append(html.unescape(summary.group(1)) + "（详细地址请展开 HTML 报告查看）")
                continue
        s = re.sub(r"^#{1,6}\s+", "", s)   # 标题
        s = re.sub(r"^>\s?", "", s)        # 引用
        if re.match(r"^\s*\|", s):         # 表格 → 制表符分隔
            cells = [c.strip() for c in s.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                continue                    # 跳过分隔行
            s = "\t".join(cells)
        else:
            s = re.sub(r"[*_`~]", "", s)   # 行内标记
        lines.append(s)
    return "\n".join(lines)


def _find_print_browser() -> str | None:
    """查找可用的无头浏览器（Edge/Chrome），用于 HTML 转 PDF。"""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


@app.get("/api/reports/export")
def export_report(name: str, format: str = "txt"):
    """报告导出（选择下载时才生成）：
    - txt: 从 Markdown 转纯文本
    - pdf: 用无头浏览器（Edge/Chrome）把 HTML 报告直接渲染为 PDF 文件
    """
    if "/" in name or "\\" in name or ".." in name:
        raise HTTPException(status_code=400, detail="非法文件名")
    p = Path(config.REPORTS_DIR) / name
    if not p.exists() or not p.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")

    if format == "txt":
        if p.suffix.lower() != ".md":
            raise HTTPException(status_code=400, detail="TXT 导出需选择 Markdown 报告")
        plain = _md_to_text(p.read_text(encoding="utf-8", errors="ignore"))
        out_name = p.stem + ".txt"
        return Response(
            content=plain,
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{out_name}"'},
        )

    if format == "pdf":
        # 需要 HTML 源文件（若选的是 md，找同名 html）
        html_file = p if p.suffix.lower() == ".html" else p.with_suffix(".html")
        if not html_file.exists():
            raise HTTPException(status_code=400, detail="未找到对应的 HTML 报告，无法导出 PDF")
        browser = _find_print_browser()
        if not browser:
            raise HTTPException(
                status_code=400,
                detail="未找到 Edge/Chrome 浏览器，无法生成 PDF；请安装浏览器或使用打印功能",
            )
        import tempfile
        out_fd, out_path = tempfile.mkstemp(suffix=".pdf")
        os.close(out_fd)
        try:
            proc = subprocess.run(
                [
                    browser,
                    "--headless=new",
                    "--disable-gpu",
                    "--no-pdf-header-footer",
                    f"--print-to-pdf={out_path}",
                    str(html_file.resolve()),
                ],
                capture_output=True,
                timeout=90,
            )
            if proc.returncode != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
                raise RuntimeError(f"PDF 生成失败: {proc.stderr.decode('utf-8', errors='replace')[:200]}")
            return FileResponse(
                out_path,
                media_type="application/pdf",
                filename=html_file.stem + ".pdf",
            )
        except subprocess.TimeoutExpired:
            raise HTTPException(status_code=500, detail="PDF 生成超时")
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    raise HTTPException(status_code=400, detail=f"不支持的格式: {format}")


# ---------- 漏洞库对接（神龙 CVE 情报 + 阿里云 AVD 链接） ----------
def _fetch_cve_detail(cve: str) -> dict | None:
    """查询神龙漏洞库，返回漏洞详情；失败/未找到返回 None。"""
    import json as _json
    import urllib.request as _ur
    try:
        req = _ur.Request(
            f"https://cve.imfht.com/api/cve/{cve}",
            headers={"User-Agent": "Mozilla/5.0 AutoPT"},
        )
        with _ur.urlopen(req, timeout=12) as resp:
            data = _json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None
    d = data.get("data") or {}
    if not data.get("succeed") or not d:
        return None
    cwe = " ".join(x for x in [d.get("cwe_id"), d.get("cwe_cn")] if x)
    return {
        "cve": d.get("cve_id") or cve,
        "title": d.get("title"),
        "desc": d.get("desc"),
        "cvss_vector": d.get("cvss_vector"),
        "cwe": cwe,
        "published_at": d.get("published_at"),
        "shenlong_url": f"https://cve.imfht.com/detail/{cve}",
        "avd_url": f"https://avd.aliyun.com/detail?id=AVD-{cve.replace('CVE-', '')}",
    }


def _enrich_report_with_cve(md_path, html_path):
    """报告生成后自动补充漏洞情报附录（神龙漏洞库）。

    扫描报告中的 CVE 编号 → 查询详情 → 在 MD 追加"漏洞情报附录"章节，
    并在 HTML 报告的 </main> 前插入对应 section。
    网络失败/无记录时静默跳过，不影响报告本身。
    """
    try:
        if not md_path or not os.path.exists(md_path):
            return
        md_text = open(md_path, encoding="utf-8", errors="ignore").read()
        cves = []
        for m in re.finditer(r"\bCVE-\d{4}-\d{4,7}\b", md_text, re.I):
            cve = m.group(0).upper()
            if cve not in cves:
                cves.append(cve)
        if not cves:
            return
        details = []
        for cve in cves:
            try:
                d = _fetch_cve_detail(cve)
                if d:
                    details.append(d)
            except Exception:
                continue
        if not details:
            return
        # MD 附录
        md_lines = ["", "## 七、漏洞情报附录", ""]
        for d in details:
            md_lines.append(f"### {d['cve']} - {d['title'] or '未知漏洞'}")
            if d.get("cvss_vector"):
                md_lines.append(f"- **CVSS**: {d['cvss_vector']}")
            if d.get("cwe"):
                md_lines.append(f"- **类型**: {d['cwe']}")
            if d.get("published_at"):
                md_lines.append(f"- **发布时间**: {d['published_at']}")
            if d.get("desc"):
                md_lines.append(f"- **描述**: {d['desc'][:400]}")
            md_lines.append(f"- **参考**: [阿里云 AVD]({d['avd_url']}) | [神龙漏洞库]({d['shenlong_url']})")
            md_lines.append("")
        with open(md_path, "a", encoding="utf-8") as f:
            f.write("\n".join(md_lines))
        # HTML 附录（插入 </main> 前）
        if html_path and os.path.exists(html_path):
            html_text = open(html_path, encoding="utf-8", errors="ignore").read()
            if "</main>" in html_text:
                sec = ['<section>', '<h2 id="sec-5">漏洞情报附录</h2>']
                for d in details:
                    sec.append(f'<h3>{d["cve"]} - {d["title"] or "未知漏洞"}</h3>')
                    sec.append(
                        f'<p><b>CVSS:</b> {d.get("cvss_vector") or "N/A"} · '
                        f'<b>类型:</b> {d.get("cwe") or "N/A"} · '
                        f'<b>发布时间:</b> {d.get("published_at") or "N/A"}</p>'
                    )
                    if d.get("desc"):
                        sec.append(f'<p>{d["desc"][:400]}</p>')
                    sec.append(
                        f'<p><a href="{d["avd_url"]}" target="_blank">阿里云 AVD ↗</a> · '
                        f'<a href="{d["shenlong_url"]}" target="_blank">神龙漏洞库 ↗</a></p>'
                    )
                sec.append("</section>")
                html_text = html_text.replace("</main>", "\n".join(sec) + "\n</main>", 1)
                open(html_path, "w", encoding="utf-8").write(html_text)
    except Exception:
        pass


@app.get("/api/vuln/{cve}")
def vuln_lookup(cve: str):
    """按 CVE 编号查询漏洞详情（神龙漏洞库 API，附加阿里云 AVD 链接）。"""
    cve = cve.strip().upper()
    if not re.match(r"^CVE-\d{4}-\d{4,7}$", cve):
        raise HTTPException(status_code=400, detail="CVE 编号格式不正确")
    d = _fetch_cve_detail(cve)
    if not d:
        raise HTTPException(status_code=404, detail="未找到该 CVE 记录或查询失败")
    return d


# ---------- 报告助手 / 任务咨询（独立功能角色） ----------
def _build_task_context(task_id: int, max_chars: int = 60000) -> str:
    """组装指定任务的完整上下文：任务信息 + 资产 + 轮次记录 + 用户需求 + mission.log 尾部。

    数据源全部来自持久化（DB + 文件），任何历史任务都可用。
    """
    parts = []
    try:
        t = db.get_task(task_id)
        if t:
            parts.append(
                f"【任务信息】\n目标: {t.get('target')} 标题: {t.get('title')} "
                f"状态: {t.get('status')} 轮次: {t.get('current_round')}/{t.get('max_rounds')}"
            )
    except Exception:
        pass
    try:
        reqs = db.get_task_requirements(task_id)
        if reqs.strip():
            parts.append(f"【用户需求】\n{reqs.strip()}")
    except Exception:
        pass
    try:
        assets = db.list_assets_by_task(task_id)
        if assets:
            asset_lines = []
            for a in assets:
                asset_lines.append(f"- {a.get('asset_type')}: {a.get('value')}"
                                   + (f" ({a.get('detail', '')[:80]})" if a.get("detail") else ""))
            parts.append("【资产清单】\n" + "\n".join(asset_lines))
    except Exception:
        pass
    try:
        msgs = db.list_messages(task_id)
        if msgs:
            msg_lines = []
            for m in msgs:
                role = m.get("role", "")
                content = str(m.get("content", "") or "")
                agent = m.get("agent_name", "") or ""
                round_no = m.get("round", 0)
                if role == "assistant" and content.strip():
                    msg_lines.append(f"[Round {round_no}]\n{content.strip()}")
                elif role == "trace" and content.strip():
                    msg_lines.append(f"[Round {round_no} 思考/回复]\n{content.strip()}")
                elif role == "user" and content.strip():
                    msg_lines.append(f"[用户]\n{content.strip()}")
            if msg_lines:
                parts.append("【轮次记录】\n" + "\n\n".join(msg_lines))
    except Exception:
        pass
    # mission.log 尾部（证据细节，per-task 文件 logs/mission_{id}.log）
    try:
        log_path = PROJECT_ROOT / "logs" / f"mission_{task_id}.log"
        if os.path.exists(log_path):
            with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 15000))
                tail = f.read()
            if tail.strip():
                parts.append("【mission.log 尾部】\n" + tail[-15000:])
    except Exception:
        pass
    text = "\n\n".join(parts)
    return text[-max_chars:] if len(text) > max_chars else text


@app.post("/api/reports/assistant")
def report_assistant(req: ReportAssistantReq):
    """专项报告助手：按场景倾向生成 Markdown 专项报告（SRC 提交/企业汇报/攻防复盘等）。"""
    t = db.get_task(req.task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    scene = db.get_scene(req.scene_id) if req.scene_id else None
    scene_name = scene.get("name", "通用") if scene else "通用"
    scene_desc = scene.get("description", "") if scene else ""
    scene_prompt = scene.get("prompt", "") if scene else ""

    # 写入 reports 目录（带场景标记）
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", scene_name)[:20] or "general"
    safe_target = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(t.get("target") or ""))[:40] or "target"
    reports_dir = Path(config.REPORTS_DIR)
    reports_dir.mkdir(parents=True, exist_ok=True)
    md_path = reports_dir / f"special_{safe}_{ts}_{safe_target}.md"
    from mission_report import generate_report
    generate_report(req.task_id, str(md_path), str(md_path.with_suffix(".html")),
                    {"scene": scene_name, "notes": req.extra_notes or "无"})
    return {"ok": True, "path": str(md_path), "name": md_path.name, "scene": scene_name}


@app.post("/api/consult/{task_id}/ask")
def consult_ask(task_id: int, req: ConsultAskReq):
    """任务咨询：基于指定任务上下文回答问题（一次性返回）。"""
    question = (req.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="请输入问题")
    t = db.get_task(task_id)
    if not t:
        raise HTTPException(status_code=404, detail="任务不存在")
    context = _build_task_context(task_id)
    import agents as _agents
    answer = _agents.consultant_answer(question, context)
    return {"ok": True, "task_id": task_id, "question": question, "answer": answer}


# ---------- 设置（DB settings 表，配置已全量 DB 化） ----------
def _read_env() -> dict:
    """读取全部配置（来自 DB settings 表）。"""
    try:
        return db.all_settings()
    except Exception:
        return {}


@app.get("/api/settings/env")
def get_env():
    return _read_env()


@app.post("/api/settings/env")
def save_env(req: EnvSaveReq):
    """写入 DB settings 表（不再写 .env 文件）。重启后生效。"""
    saved = []
    for key, val in (req.updates or {}).items():
        key = str(key).strip()
        if not key:
            continue
        try:
            db.set_setting(key, str(val or "").strip())
            saved.append(key)
        except Exception:
            pass
    discovery = None
    if "TOOLS_ROOT_DIR" in saved:
        from tool_catalog import start_discovery
        discovery = start_discovery(str(req.updates["TOOLS_ROOT_DIR"]))
    return {"ok": True, "saved": saved, "discovery": discovery}


@app.get("/api/tools/catalog")
def get_tool_catalog():
    from tool_catalog import catalog_index, discovery_status
    return {"tools": catalog_index(), "discovery": discovery_status()}


@app.post("/api/tools/discover")
def discover_tools():
    from tool_catalog import start_discovery
    return start_discovery(refresh=True)


@app.get("/api/tools/catalog/{tool_id}")
def get_tool_profile(tool_id: str):
    from tool_catalog import get_profile
    try:
        return get_profile(tool_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/tasks/{task_id}/evidence/{event_id}")
def get_task_evidence(task_id: int, event_id: str):
    event = db.get_mission_event(task_id, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="任务证据不存在")
    from finding_policy import event_body
    return {"event": event, "preview": event_body(task_id, event)[:20000]}


# ---------- Agent 管理 ----------
@app.get("/api/agents")
def list_agents():
    return agent_manager.agent_manager.list_agents()


@app.post("/api/agents")
def create_agent(req: AgentCreateReq):
    try:
        agent_manager.agent_manager.create_agent(
            req.key.strip(), req.role.strip(), req.goal, req.backstory,
            tools=req.tools, enabled=req.enabled,
        )
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.put("/api/agents/{key}")
def update_agent(key: str, req: AgentUpdateReq):
    fields = {}
    if req.role is not None:
        fields["role"] = req.role
    if req.goal is not None:
        fields["goal"] = req.goal
    if req.backstory is not None:
        fields["backstory"] = req.backstory
    if req.tools is not None:
        fields["tools"] = req.tools
    if req.enabled is not None:
        fields["enabled"] = req.enabled
    try:
        agent_manager.agent_manager.update_agent(key, **fields)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/agents/{key}")
def delete_agent(key: str):
    try:
        agent_manager.agent_manager.delete_agent(key)
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/agents/{key}/toggle")
def toggle_agent(key: str):
    ag = agent_manager.agent_manager.get_agent(key)
    if not ag:
        raise HTTPException(status_code=404, detail="角色不存在")
    agent_manager.agent_manager.set_enabled(key, not ag["enabled"])
    return {"ok": True, "enabled": not ag["enabled"]}


@app.get("/api/agents/template")
def export_agents_template():
    data = {"agents": agent_manager.agent_manager.list_agents()}
    return JSONResponse(data)


@app.post("/api/agents/import")
async def import_agents_template(file: UploadFile = File(...)):
    try:
        content = (await file.read()).decode("utf-8")
        data = __import__("json").loads(content)
        agents_list = data.get("agents", [])
        imported = 0
        for a in agents_list:
            try:
                agent_manager.agent_manager.create_agent(
                    a["key"], a.get("role", ""), a.get("goal", ""), a.get("backstory", ""),
                    tools=a.get("tools", []), enabled=a.get("enabled", True),
                )
                imported += 1
            except ValueError:
                pass
        return {"ok": True, "imported": imported}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"导入失败: {e}")


# ---------- Skill 管理 ----------
@app.get("/api/skills")
def list_skills():
    return skill_manager.skill_manager.list_skills()


@app.post("/api/skills")
async def create_skill(
    name: str = Form(...),
    title: str = Form(""),
    description: str = Form(""),
    content: str = Form(""),
    enabled: bool = Form(True),
    files: list[UploadFile] = File(default=[]),
):
    """创建 Skill（Claude 公开目录格式），files 为可选脚本附件。"""
    script_files = []
    for f in files or []:
        if f.filename:
            data = await f.read()
            script_files.append((f.filename, data))
    try:
        skill_manager.skill_manager.create_skill(
            name.strip(), title, description, content,
            enabled=enabled, script_files=script_files or None,
        )
        return {"ok": True, "scripts": len(script_files)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/skills/scan")
def scan_skills():
    """重新扫描 skills/ 目录（新放置的 SKILL.md 立即生效，无需重启）。"""
    skill_manager.skill_manager.scan_skills_dir()
    return {"ok": True}


@app.post("/api/skills/import")
async def import_skills(
    file: UploadFile | None = File(default=None),
    files: list[UploadFile] = File(default=[]),
):
    """导入 Skill（zip 压缩包 或 文件夹多文件上传）。

    - file: 单个 zip 压缩包（兼容 <name>/SKILL.md、skills/<name>/SKILL.md、<name>.md）
    - files: 文件夹选择上传（相对路径在 filename 中携带，如 "my_skill/SKILL.md"）
    同名不覆盖：自动创建 原名+随机后缀。
    """
    try:
        mgr = skill_manager.skill_manager
        if file is not None and file.filename:
            data = await file.read()
            if not data:
                raise HTTPException(status_code=400, detail="zip 文件为空")
            result = mgr.import_skills_from_zip(data)
        elif files:
            items = []
            for f in files or []:
                if f.filename:
                    items.append((f.filename, await f.read()))
            result = mgr.import_skills_from_files(items)
        else:
            raise HTTPException(status_code=400, detail="请上传 zip 压缩包或选择文件夹")
        return {"ok": True, **result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/skills/{name}")
def delete_skill(name: str):
    skill_manager.skill_manager.delete_skill(name)
    return {"ok": True}


@app.post("/api/skills/{name}/toggle")
def toggle_skill(name: str):
    s = skill_manager.skill_manager.get_skill(name)
    if not s:
        raise HTTPException(status_code=404, detail="Skill 不存在")
    skill_manager.skill_manager.set_enabled(name, not s["enabled"])
    return {"ok": True, "enabled": not s["enabled"]}


@app.get("/api/skills/export")
def export_skills(name: str | None = None):
    """导出 Skill 为 zip（SKILL.md + scripts/）。name 为空导出全部。"""
    import io
    import zipfile

    mgr = skill_manager.skill_manager
    if name:
        s = mgr.get_skill(name)
        if not s:
            raise HTTPException(status_code=404, detail="Skill 不存在")
        skills = [s]
        fname = f"autopt_skill_{name}.zip"
    else:
        skills = mgr.list_skills()
        fname = f"autopt_skills_all_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
    if not skills:
        raise HTTPException(status_code=400, detail="没有可导出的 Skill")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for s in skills:
            base = f"{s['name']}/"
            md_text = mgr._skill_md_text(
                s["name"], s.get("title") or "", s.get("description") or "", s.get("content") or ""
            )
            zf.writestr(base + "SKILL.md", md_text)
            for rel in s.get("scripts") or []:
                src = (skill_manager.SKILLS_DIR / s["name"] / rel).resolve()
                if src.is_file() and str(src).startswith(str(skill_manager.SKILLS_DIR.resolve())):
                    zf.write(str(src), f"{base}{rel}")

    buf.seek(0)
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ---------- RAG 知识库 ----------
@app.get("/api/rag/status")
def rag_status():
    return rag_store.rag_store.embedding_status()


@app.get("/api/rag/entries")
def rag_entries(category: str | None = None):
    return rag_store.rag_store.list_entries(category)


@app.delete("/api/rag/entries/{entry_id}")
def rag_delete_entry(entry_id: int):
    rag_store.rag_store.delete_entry(entry_id)
    return {"ok": True}


@app.post("/api/rag/entries/batch-delete")
def rag_entries_batch_delete(req: BatchIdsReq):
    """批量删除知识条目（连带向量/分词记录）。"""
    n = rag_store.rag_store.batch_delete_entries(req.ids)
    return {"ok": True, "deleted": n}


@app.post("/api/rag/entries")
def rag_add_entry(req: RagEntryReq):
    if not req.title.strip() or not req.content.strip():
        raise HTTPException(status_code=400, detail="标题和内容不能为空")
    rag_store.rag_store.add_entry_with_embedding(
        req.title.strip(), req.content.strip(), category=req.category
    )
    return {"ok": True}


@app.post("/api/rag/collect")
def rag_collect(req: RagCollectReq):
    """从历史会话选择任务，自动收录完整上下文到 RAG。"""
    tid = req.task_id
    task_title = req.task_title or "任务"
    msgs = db.list_messages(tid)
    content_parts = []
    for m in msgs:
        # assistant: 每轮策略/需求/命令/结果；tool: 工具输出；
        # trace: 流式思考/回复（思考过程，RAG 经验学习的重要素材）
        if m["role"] in ("assistant", "tool", "trace") and m["content"].strip():
            content_parts.append(m["content"].strip())

    # 合并 mission.log 完整证据链（最近 8000 字符）
    log_parts = []
    try:
        log_path = config.LOG_FILE_PATH
        if os.path.exists(log_path):
            log_text = open(log_path, encoding="utf-8", errors="ignore").read()
            if log_text.strip():
                log_parts.append(log_text[-8000:])
    except Exception:
        pass

    if not content_parts and not log_parts:
        raise HTTPException(status_code=400, detail="该任务没有可收录的内容")

    content = "\n\n=== 任务轮次 ===\n".join(content_parts)
    if log_parts:
        content += "\n\n=== 命令执行证据链 ===\n" + log_parts[0]

    # 自动分类
    cat = "general"
    joined = content.lower()
    if "cve-" in joined or "漏洞" in joined or "vuln" in joined:
        cat = "vuln"
    elif "nmap" in joined or "dirsearch" in joined or "curl" in joined or "扫描" in joined or "sqlmap" in joined:
        cat = "tool"
    elif "策略" in joined or "战术" in joined or "下一步" in joined:
        cat = "strategy"

    # 同一任务重复收录时先清理旧条目
    rag_store.rag_store.delete_by_source_task(tid)
    rag_store.rag_store.add_entry_with_embedding(
        title=f"任务收录: {task_title}",
        content=content,
        category=cat,
        source_task_id=tid,
        source_task_title=task_title,
    )
    return {"ok": True, "chars": len(content), "category": cat}


@app.post("/api/rag/rebuild")
def rag_rebuild():
    n, msg = rag_store.rag_store.rebuild_all_vectors()
    if n:
        return {"ok": True, "count": n, "message": msg}
    return {"ok": False, "count": 0, "message": msg}


@app.post("/api/rag/search")
def rag_search(req: RagSearchReq):
    if not req.query.strip():
        raise HTTPException(status_code=400, detail="查询关键词不能为空")
    return rag_store.rag_store.search(req.query, limit=req.limit, category=req.category)


@app.get("/api/rag/export")
def rag_export():
    data = rag_store.rag_store.export_to_json()
    fname = f"autopt_rag_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    tmp = PROJECT_ROOT / "data" / fname
    tmp.write_text(data, encoding="utf-8")
    return FileResponse(str(tmp), media_type="application/json", filename=fname)


@app.post("/api/rag/import")
async def rag_import(file: UploadFile = File(...)):
    try:
        content = (await file.read()).decode("utf-8")
        n, msg = rag_store.rag_store.import_from_json(content, recompute_embedding=True)
        if n:
            return {"ok": True, "imported": n, "message": msg}
        return {"ok": False, "imported": 0, "message": msg}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"导入失败: {e}")


# ============================================================
# 外部 API Key 管理（Web 设置页用，UI 登录态鉴权）
# 创建的 Key 写入 SQLite、即时生效，无需重启进程
# ============================================================
class ApiKeyCreateReq(BaseModel):
    name: str
    scopes: str = "mission"   # 逗号分隔: mission/report/consult/cve/read


@app.get("/api/api-keys")
def list_api_keys_ui():
    """API Key 列表（仅展示前缀，不含明文）。"""
    return db.list_api_keys()


@app.post("/api/api-keys")
def create_api_key_ui(req: ApiKeyCreateReq, request: Request):
    """创建 API Key，明文只返回这一次。"""
    name = (req.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="API Key 名称不能为空")
    username = auth_manager.validate(_bearer_token(request)) or ""
    try:
        rec = api_keys.create(name, (req.scopes or "mission").strip(), username)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, **rec}


@app.delete("/api/api-keys/{key_id}")
def delete_api_key_ui(key_id: int):
    """删除 API Key（立即失效）。"""
    if not db.get_api_key_by_id(key_id):
        raise HTTPException(status_code=404, detail="API Key 不存在")
    db.delete_api_key(key_id)
    return {"ok": True}


@app.post("/api/api-keys/{key_id}/toggle")
def toggle_api_key_ui(key_id: int):
    """启用 / 禁用 API Key。"""
    k = db.get_api_key_by_id(key_id)
    if not k:
        raise HTTPException(status_code=404, detail="API Key 不存在")
    db.set_api_key_enabled(key_id, not k["enabled"])
    return {"ok": True, "enabled": not k["enabled"]}


@app.get("/api/api-keys/logs")
def api_key_logs_ui(limit: int = 100):
    """外部 API 调用审计日志。"""
    try:
        limit = max(1, min(int(limit or 100), 500))
    except Exception:
        limit = 100
    return db.list_api_call_logs(limit)


# ============================================================
# Vue SPA 托管（web/dist 构建产物）
# ============================================================
DIST_DIR = PROJECT_ROOT / "web" / "dist"

if DIST_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(DIST_DIR / "assets")), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
def spa(full_path: str):
    if DIST_DIR.exists():
        candidate = (DIST_DIR / full_path).resolve()
        # 仅允许 dist 目录内的真实文件
        if full_path and candidate.is_file() and candidate.is_relative_to(DIST_DIR.resolve()):
            # 带内容哈希的构建资产可长缓存（文件名变化即内容变化）
            headers = {}
            if full_path.startswith("assets/"):
                headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return FileResponse(str(candidate), headers=headers)
        index = DIST_DIR / "index.html"
        if index.exists():
            # index.html 不缓存：SPA 每次取最新构建索引，
            # 避免浏览器沿用旧 index 引用已删除的旧哈希 chunk（Vite 新构建会替换文件名）
            return FileResponse(str(index), headers={"Cache-Control": "no-cache"})
    return JSONResponse({"detail": "前端未构建: 请在 web 目录执行 npm install && npm run build"}, status_code=200)


if __name__ == "__main__":
    import uvicorn
    print("=" * 60)
    print("  AutoPT Web Server (FastAPI + Vue)")
    print("  http://localhost:8080")
    print("=" * 60)
    # AUTOPT_HOST: 默认仅本机；Docker 容器部署时设为 0.0.0.0（见 docker/docker-entrypoint.sh）
    uvicorn.run(app, host=os.environ.get("AUTOPT_HOST", "127.0.0.1"), port=int(os.environ.get("AUTOPT_PORT", "8080")), log_level="info")
