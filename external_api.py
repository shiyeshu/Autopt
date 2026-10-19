# external_api.py - AutoPT 外部调用 API（/api/v1/*）
# ============================================================
# 供 CI/CD 与外部工具以 API Key 鉴权调用：
#   - 异步任务模型：提交(POST /missions) → 轮询(GET /missions/{id}) → 取结果(GET .../result)
#   - 收敛到"任务执行/结果/只读查询"接口，不开放设置/Agent/Skill/RAG 管理
#   - 全部调用写入 call_logs 审计表
# 与 server.py 的关系：本模块不 import server（避免循环依赖），
# 在需要复用 server 内部函数处使用函数内惰性 import（请求期 server 已加载完）。
# ============================================================
import collections
import json
import os
import re
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

import database as db
import api_keys as api_key_module
from config import config

router = APIRouter(prefix="/api/v1", tags=["外部调用 API"])

_CVE_RE = re.compile(r"\bCVE-\d{4}-\d{4,7}\b", re.I)
_WAIT_MS_CAP = 300_000  # wait_ms 上限 5 分钟，防同步阻塞过久


# ============================================================
# 鉴权与审计
# ============================================================
def _action_of(path: str) -> str:
    seg = str(path).strip("/").split("/")
    return ".".join(seg[1:]) if len(seg) > 1 else str(path)


# ============================================================
# 网关策略：IP 白名单 + 按 Key 限流（REST v1 与 MCP /mcp 共用）
# ============================================================
_RL_LOCK = threading.Lock()
_RL_HITS: dict[int, collections.deque] = {}   # api_key_id -> 滑动窗口时间戳


def _rate_limit_allowed(api_key_id: int, limit_per_min: int) -> bool:
    """滑动窗口限流（60 秒窗口）。limit<=0 表示不限。"""
    if limit_per_min <= 0:
        return True
    now = time.time()
    with _RL_LOCK:
        dq = _RL_HITS.setdefault(api_key_id, collections.deque())
        while dq and now - dq[0] > 60.0:
            dq.popleft()
        if len(dq) >= limit_per_min:
            return False
        dq.append(now)
        return True


def gate_check(request: Request, rec: dict) -> tuple[int, str] | None:
    """外部调用网关策略：IP 白名单 + 按 Key 限流。

    返回 (status_code, detail) 表示拦截；返回 None 表示放行。
    配置项（DB settings，设置页可配）：
      EXT_API_ALLOWED_IPS - 逗号分隔的 IP 白名单（空 = 不限制）
      EXT_API_RATE_LIMIT  - 每分钟每 Key 请求上限（0 = 不限，默认 60）
    """
    ips = str(db.get_setting("EXT_API_ALLOWED_IPS", "") or "").strip()
    if ips:
        allowed = {s.strip() for s in ips.split(",") if s.strip()}
        host = request.client.host if request.client else ""
        # 兼容反代：有 X-Forwarded-For 时取最左真实 IP
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            host = xff.split(",")[0].strip()
        if host and allowed and host not in allowed:
            return (403, "来源 IP 不在白名单")
    try:
        limit = int(db.get_setting("EXT_API_RATE_LIMIT", 60) or 60)
    except Exception:
        limit = 60
    if not _rate_limit_allowed(rec["id"], limit):
        return (429, "请求过于频繁，已限流")
    return None


def get_api_key_record(request: Request) -> dict:
    """读取 Authorization Header 中的 API Key 并校验（含网关策略与审计）。"""
    token = api_key_module.parse_bearer(request.headers.get("authorization"))
    rec = api_key_module.verify(token)
    if not rec:
        raise HTTPException(status_code=401, detail="无效或已禁用的 API Key")
    gate = gate_check(request, rec)
    if gate:
        raise HTTPException(status_code=gate[0], detail=gate[1])
    try:
        m = re.search(r"/missions/(\d+)", request.url.path)
        task_id = int(m.group(1)) if m else None
        db.log_api_call(
            rec["id"], _action_of(request.url.path), task_id,
            request.client.host if request.client else "",
            request.url.path, 200,
        )
    except Exception:
        pass
    return rec


def require_scope(scope: str):
    """校验 API Key 作用域（mission ⊃ report/consult/cve/read）。"""
    def _dep(request: Request, rec: dict = Depends(get_api_key_record)) -> dict:
        if not db.has_api_scope(rec, scope):
            raise HTTPException(status_code=403, detail=f"当前 API Key 缺少作用域: {scope}")
        return rec
    return _dep


# ============================================================
# 任务状态 / 报告定位（REST 与后续 MCP 共用）
# ============================================================
def _mission_status(task_id: int) -> dict | None:
    """归一化任务状态：合并 worker 实时状态与 DB 持久化状态。"""
    from server import mission_manager  # 惰性导入，避免循环
    t = db.get_task(task_id)
    if not t:
        return None
    w = mission_manager._get(task_id)
    running = bool(w and w.running)
    wstatus = w.status if w else ""
    if running:
        status = "running"
    elif wstatus == "completed" or t.get("status") == "completed":
        status = "completed"
    elif wstatus == "failed" or t.get("status") == "failed":
        status = "failed"
    else:
        status = t.get("status") or "idle"
    contract = json.loads(t.get('task_contract_json') or '{}')
    return {
        "task_id": task_id,
        "target": t.get("target") or "",
        "targets": contract.get('targets', [t.get('target')]),
        "start_mode": contract.get('start_mode', 'targets'),
        "scope": {key: contract.get(key, []) for key in ('scope_hosts', 'scope_roots', 'excluded_hosts')},
        "title": t.get("title") or "",
        "status": status,
        "current_round": int(t.get("current_round") or 0),
        "max_rounds": int(t.get("max_rounds") or 0),
        "project_id": t.get("project_id"),
        "created_at": t.get("created_at"),
        "updated_at": t.get("updated_at"),
        "error": (w.last_error if w and w.last_error else None),
        "report_files": _find_task_reports(task_id),
    }


def _find_task_reports(task_id: int) -> list[dict]:
    """定位任务的报告文件（md/html）。

    优先 worker 实时报告路径；worker 被清理后回退到 reports/ 目录按目标名匹配最新文件。
    """
    from server import mission_manager  # 惰性导入
    md = html = ""
    w = mission_manager._get(task_id)
    if w and (w.current_report.get("md") or w.current_report.get("html")):
        md = w.current_report.get("md") or ""
        html = w.current_report.get("html") or ""
    else:
        t = db.get_task(task_id)
        target = (t or {}).get("target") or ""
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(target)).strip("_")[:60] or "target"
        reports_dir = config.PROJECT_ROOT / "reports"
        if reports_dir.exists():
            def _latest(pat):
                cands = sorted(reports_dir.glob(pat), key=lambda p: p.stat().st_mtime)
                return str(cands[-1]) if cands else ""
            md = _latest(f"autopt_*_{safe}.md")
            html = _latest(f"autopt_*_{safe}.html")
    files = []
    for p, typ in ((md, "md"), (html, "html")):
        if p and os.path.exists(p):
            files.append({
                "name": os.path.basename(p),
                "type": typ,
                "size": os.path.getsize(p),
            })
    return files


def _read_report_md(task_id: int) -> str:
    for f in _find_task_reports(task_id):
        if f["type"] == "md":
            p = config.PROJECT_ROOT / "reports" / f["name"]
            try:
                return p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                return ""
    return ""


def _log_tail(task_id: int, chars: int = 2000) -> str:
    p = config.PROJECT_ROOT / "logs" / f"mission_{task_id}.log"
    try:
        if not p.exists():
            return ""
        size = p.stat().st_size
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            f.seek(max(0, size - chars * 4))
            return f.read()[-chars:]
    except Exception:
        return ""


# ============================================================
# 请求体模型
# ============================================================
class MissionStartReq(BaseModel):
    target: str = ''
    targets: list[str] | None = None
    start_mode: str | None = None
    max_rounds: int = 50          # 0 = autonomous; positive allowance <= 200.
    requirement: str = ""         # 启动时注入的用户需求
    scene_id: int | None = None   # 场景（企业自测/SRC/攻防/CTF/自定义）
    debate_limit: int = 3
    project_name: str = ""        # 按名归属项目（不存在自动创建）
    task_title: str = ""
    wait_ms: int = 0              # >0 时同步等待至完成/失败/停止或超时
    engine: str = "continuous"
    shadow_review: str = "off"
    budgets: dict | None = None


class MissionInputReq(BaseModel):
    content: str = ""             # 运行中=插话 / 已停止=继续（恢复+追加需求）
    rounds: int | None = None     # 继续时可选指定轮次上限


class ConsultReq(BaseModel):
    question: str = ""


# ============================================================
# 端点
# ============================================================
@router.get("/health")
def health():
    """连通性检查（无需 API Key）。"""
    return {"ok": True, "app": "AutoPT", "api": "v1", "version": "2.1.5"}


@router.post("/missions", status_code=202)
def start_mission(req: MissionStartReq, _rec: dict = Depends(require_scope("mission"))):
    """提交渗透测试任务（异步）。返回 task_id，调用方轮询状态直至完成。"""
    from server import mission_manager  # 惰性导入
    target = (req.target or "").strip()
    max_rounds = int(req.max_rounds)
    if not 0 <= max_rounds <= 200:
        raise HTTPException(status_code=400, detail="测试单元须为 0..200，0 表示 AI 自主结束")
    project_id = None
    if (req.project_name or "").strip():
        project_id = db.get_or_create_project(req.project_name.strip())
    try:
        result = mission_manager.start(
            target=target,
            targets=req.targets,
            start_mode=req.start_mode,
            max_rounds=max_rounds,
            project_id=project_id,
            task_title=(req.task_title or "").strip() or target,
            scene_id=req.scene_id,
            requirement=(req.requirement or "").strip(),
            debate_limit=int(req.debate_limit or 3),
            engine=req.engine,
            shadow_review=req.shadow_review,
            budgets=req.budgets,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    task_id = int(result.get("task_id") or mission_manager.active_task_id)

    if req.wait_ms and req.wait_ms > 0:
        deadline = time.time() + min(int(req.wait_ms), _WAIT_MS_CAP) / 1000.0
        while time.time() < deadline:
            st = _mission_status(task_id)
            if st and st["status"] in ("completed", "failed", "stopped"):
                break
            time.sleep(2)

    st = _mission_status(task_id) or {}
    return {
        "ok": True,
        "task_id": task_id,
        **st,
        "links": {
            "status": f"/api/v1/missions/{task_id}",
            "result": f"/api/v1/missions/{task_id}/result",
        },
    }


@router.get("/missions")
def list_missions(limit: int = 20, status: str | None = None,
                  project_id: int | None = None,
                  _rec: dict = Depends(require_scope("read"))):
    """任务列表（最近优先），可过滤状态/项目。"""
    try:
        limit = max(1, min(int(limit), 100))
    except Exception:
        limit = 20
    tasks = db.list_tasks(project_id)
    out = []
    for t in tasks[:limit]:
        st = _mission_status(t["id"])
        if not st:
            continue
        if status and st["status"] != status:
            continue
        out.append({**st, "result_url": f"/api/v1/missions/{t['id']}/result"})
    return {"ok": True, "count": len(out), "missions": out}


@router.get("/missions/{task_id}")
def get_mission(task_id: int, _rec: dict = Depends(require_scope("read"))):
    """查询单个任务状态。"""
    st = _mission_status(task_id)
    if not st:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {**st, "result_url": f"/api/v1/missions/{task_id}/result"}


@router.get("/missions/{task_id}/result")
def get_mission_result(task_id: int, _rec: dict = Depends(require_scope("report"))):
    """结构化最终结果：报告 MD 全文 + 报告文件 + 资产 + 轮次记录 + 日志尾部 + CVE 列表。

    未完成时返回 200 + status=running（含当前进度），调用方继续轮询即可。
    """
    st = _mission_status(task_id)
    if not st:
        raise HTTPException(status_code=404, detail="任务不存在")
    md_text = _read_report_md(task_id)
    cves = sorted({m.group(0).upper() for m in _CVE_RE.finditer(md_text)})
    messages = db.list_messages(task_id) or []
    return {
        **st,
        "report_md": md_text,
        "cves": cves,
        "assets": db.list_assets_by_task(task_id),
        "evidence_events": db.list_mission_events(task_id, limit=200),
        "actions": db.list_actions(task_id, limit=200),
        "findings": db.list_findings(task_id),
        "hypotheses": db.list_hypotheses(task_id),
        "message_count": len(messages),
        "messages": messages,
        "log_tail": _log_tail(task_id),
        "report_download_urls": {
            fmt: f"/api/v1/missions/{task_id}/report?format={fmt}"
            for fmt in ("md", "html", "txt", "pdf")
        },
    }


@router.get("/missions/{task_id}/report")
def get_mission_report(task_id: int, format: str = "md",
                       _rec: dict = Depends(require_scope("report"))):
    """下载/查看任务报告文件：format = md | html | txt | pdf。"""
    files = {f["type"]: f for f in _find_task_reports(task_id)}
    fmt = (format or "md").lower()

    if fmt in ("md", "html"):
        f = files.get(fmt)
        if not f:
            raise HTTPException(status_code=404, detail="报告尚未生成")
        p = config.PROJECT_ROOT / "reports" / f["name"]
        media = "text/html; charset=utf-8" if fmt == "html" else "text/markdown; charset=utf-8"
        return FileResponse(str(p), media_type=media, filename=f["name"])

    if fmt == "txt":
        if "md" not in files:
            raise HTTPException(status_code=404, detail="报告尚未生成")
        from server import export_report  # 惰性导入复用 TXT 转纯文本
        return export_report(files["md"]["name"], "txt")

    if fmt == "pdf":
        src = files.get("html") or files.get("md")
        if not src:
            raise HTTPException(status_code=404, detail="报告尚未生成")
        from server import export_report  # 惰性导入复用无头浏览器 PDF 生成
        return export_report(src["name"], "pdf")

    raise HTTPException(status_code=400, detail=f"不支持的格式: {format}（可选 md/html/txt/pdf）")


@router.post("/missions/{task_id}/input")
def mission_input(task_id: int, req: MissionInputReq,
                  _rec: dict = Depends(require_scope("mission"))):
    """统一输入：运行中=插话（追加需求）；已停止=继续（恢复+追加需求）。"""
    if not (req.content or "").strip():
        raise HTTPException(status_code=400, detail="请输入内容")
    from server import task_input as _task_input, TaskInputReq  # 惰性导入复用现有逻辑
    return _task_input(task_id, TaskInputReq(content=req.content, rounds=req.rounds))


@router.post("/missions/{task_id}/stop")
def mission_stop(task_id: int, _rec: dict = Depends(require_scope("mission"))):
    """请求停止任务。"""
    from server import mission_manager  # 惰性导入
    if not db.get_task(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    stopped = mission_manager.stop(task_id)
    st = _mission_status(task_id) or {}
    return {"ok": True, "stopped": stopped, **st}


@router.post("/consult/{task_id}")
def consult(task_id: int, req: ConsultReq,
            _rec: dict = Depends(require_scope("consult"))):
    """任务咨询：基于指定任务上下文问答（一次性返回）。"""
    if not (req.question or "").strip():
        raise HTTPException(status_code=400, detail="请输入问题")
    from server import consult_ask, ConsultAskReq  # 惰性导入复用现有逻辑
    return consult_ask(task_id, ConsultAskReq(question=req.question))


@router.get("/cve/{cve}")
def cve_lookup(cve: str, _rec: dict = Depends(require_scope("cve"))):
    """按 CVE 编号查询漏洞情报（神龙漏洞库 + 阿里云 AVD 链接）。"""
    cve = (cve or "").strip().upper()
    if not re.match(r"^CVE-\d{4}-\d{4,7}$", cve):
        raise HTTPException(status_code=400, detail="CVE 编号格式不正确")
    from server import _fetch_cve_detail  # 惰性导入复用
    d = _fetch_cve_detail(cve)
    if not d:
        raise HTTPException(status_code=404, detail="未找到该 CVE 记录或查询失败")
    return d
