# task_logging.py - 任务线程局部上下文 + 全局 per-task 注册表
# 多任务并发下，每个任务的 worker 线程设置自己的日志路径 / 场景提示 / 停止事件，
# write_ui_log / execution_tool 等通过本模块读取当前线程配置。
# 独立模块避免 agents <-> tools 循环导入。
import os
import signal
import threading
import hashlib
import json
import time

_local = threading.local()

# 全局 per-task 数据（跨线程访问，需加锁）
_lock = threading.Lock()
_procs_by_task: dict = {}    # task_id -> set[Popen]（该任务运行中的子进程）
_traces_by_task: dict = {}   # task_id -> list[str]（流式思考/回复收集）
_tools_by_task: dict = {}    # task_id -> list[(tool_name, args, output)]


def append_event(task_id: int, kind: str, actor: str = "system", payload: dict | None = None,
                 summary: str = "", parent_action_id: str = "", artifact_dir: str = "",
                 content_sha256: str = "") -> dict | None:
    """写入追加式任务事件；失败不影响 legacy 日志路径。"""
    if not task_id:
        return None
    try:
        import database
        return database.append_mission_event(
            task_id, kind, actor=actor, payload=payload, summary=summary,
            parent_action_id=parent_action_id, artifact_dir=artifact_dir,
            content_sha256=content_sha256,
        )
    except Exception:
        return None


def record_execution_result(command: str, status: str, exit_code: int | None,
                           stdout: str = "", stderr: str = "", duration: float = 0.0,
                           task_id=None, tool_id: str = "execution_tool",
                           timed_out: bool = False, cancelled: bool = False,
                           request_kind: str = "target", metadata: dict | None = None) -> dict | None:
    """持久化一次执行结果和结构化事件；返回事件或 None（兼容旧执行器）。"""
    tid = task_id or get_task_id()
    if not tid:
        return None
    stdout = str(stdout or "")
    stderr = str(stderr or "")
    root = get_work_dir() or ""
    artifact_dir = ""
    out_path = err_path = ""
    try:
        if root:
            artifact_dir = os.path.join(root, "artifacts")
            os.makedirs(artifact_dir, exist_ok=True)
            stamp = f"{int(time.time() * 1000000)}_{threading.get_ident()}"
            out_path = os.path.join(artifact_dir, f"{stamp}.stdout.txt")
            err_path = os.path.join(artifact_dir, f"{stamp}.stderr.txt")
            with open(out_path, "w", encoding="utf-8", errors="replace") as f:
                f.write(stdout)
            with open(err_path, "w", encoding="utf-8", errors="replace") as f:
                f.write(stderr)
            artifact_dir = os.path.relpath(artifact_dir, root)
            out_path = os.path.relpath(out_path, root)
            err_path = os.path.relpath(err_path, root)
    except Exception:
        artifact_dir = ""
        out_path = err_path = ""
    digest = hashlib.sha256((stdout + "\n" + stderr).encode("utf-8", errors="replace")).hexdigest()
    payload = {
        "command": str(command or ""), "tool_id": tool_id,
        "status": str(status or "spawn_error"), "exit_code": exit_code,
        "duration": float(duration or 0.0), "timed_out": bool(timed_out),
        "cancelled": bool(cancelled), "stdout_artifact": out_path,
        "stderr_artifact": err_path, "stdout_size": len(stdout),
        "stderr_size": len(stderr), "content_sha256": digest,
        "request_kind": request_kind,
        **(metadata or {}),
    }
    event = append_event(
        tid, "test" if request_kind == "target" else "preparation", actor="main", payload=payload,
        parent_action_id=get_active_action_id(),
        summary=(stdout or stderr or f"status={status}")[:1000],
        artifact_dir=artifact_dir, content_sha256=digest,
    )
    _local.execution_result = {
        **payload, "stdout": stdout, "stderr": stderr, "event": event,
    }
    return event


def take_execution_result():
    """Consume the last execution contract from this thread only."""
    result = getattr(_local, "execution_result", None)
    _local.execution_result = None
    return result


def read_events(task_id: int, after_cursor: int = 0, limit: int = 100,
                kinds: list[str] | None = None) -> list[dict]:
    """多消费者读取追加式事件；不会清空任何共享状态。"""
    try:
        import database
        return database.list_mission_events(task_id, after_cursor=after_cursor,
                                            limit=limit, kinds=kinds)
    except Exception:
        return []


def set_task_context(task_id=None, ui_path=None, core_path=None, scene_hint="", stop_event=None, work_dir=None):
    """由任务引擎在 worker 线程启动时调用，配置线程局部上下文。"""
    _local.task_id = task_id
    _local.ui_path = ui_path
    _local.core_path = core_path
    _local.scene_hint = scene_hint
    _local.stop_event = stop_event
    _local.work_dir = work_dir
    _local.active_action_id = None
    _local.execution_result = None


def set_active_action(action_id: str | None):
    """Bind subsequent execution evidence to a planned action in this thread."""
    _local.active_action_id = str(action_id) if action_id else None


def get_active_action_id() -> str:
    return str(getattr(_local, "active_action_id", "") or "")


def get_task_id():
    return getattr(_local, "task_id", None)


def get_ui_path(default: str) -> str:
    return getattr(_local, "ui_path", None) or default


def get_core_path(default: str) -> str:
    return getattr(_local, "core_path", None) or default


# 场景完成契约协议：完成标准由"场景提示词"定义；strategist 达成后在策略末尾输出该标记，
# 引擎据此提前收尾（不依赖任何中文关键词/证据检测）。场景作者只需在场景文案里写明完成标准。
COMPLETION_MARKER = "TASK_DONE"


def has_completion_decision(strategy: str) -> bool:
    """Only an explicit final standalone marker is a completion decision."""
    lines = str(strategy or "").strip().splitlines()
    return bool(lines and lines[-1].strip() == COMPLETION_MARKER)

_COMPLETION_PROTOCOL = (
    f"\n【完成契约】本场景的完成标准以场景提示中的约定为准。"
    f"当你判定完成标准已达成时，在策略末尾单独输出一行：{COMPLETION_MARKER}；"
    "未达成时不要输出该标记。"
)


def get_scene_hint(default: str = "", include_completion_protocol: bool = True) -> str:
    base = getattr(_local, "scene_hint", None) or default
    if not base:
        return ""
    return base + (_COMPLETION_PROTOCOL if include_completion_protocol else "")


def get_stop_event():
    """当前线程任务的停止事件（worker.stop 时 set；execution_tool 检查）。"""
    return getattr(_local, "stop_event", None)


def get_work_dir():
    """当前线程任务的工作目录（命令执行 cwd、提示 AI 用）。"""
    return getattr(_local, "work_dir", None)


# ---------- 子进程注册表（per-task，供单任务停止时终止自己的进程） ----------
def register_proc(proc, task_id=None):
    tid = task_id or get_task_id()
    if not tid:
        return
    with _lock:
        _procs_by_task.setdefault(tid, set()).add(proc)


def unregister_proc(proc, task_id=None):
    tid = task_id or get_task_id()
    if not tid:
        return
    with _lock:
        s = _procs_by_task.get(tid)
        if s:
            s.discard(proc)


def terminate_task_procs(task_id):
    """终止指定任务的所有子进程（单任务停止用）。

    Windows: 依赖 Job Object（security.py）树杀；这里对注册的 Popen 逐个子进程兜底。
    Linux: 命令以独立进程组运行（start_new_session），按进程组终止整个子进程树。
    """
    with _lock:
        procs = list(_procs_by_task.get(task_id, ()))
        _procs_by_task.pop(task_id, None)
    for p in procs:
        try:
            if os.name != "nt" and p.poll() is None:
                try:
                    os.killpg(os.getpgid(p.pid), signal.SIGTERM)
                    continue
                except Exception:
                    pass
            p.terminate()
        except Exception:
            try:
                p.kill()
            except Exception:
                pass


# ---------- 流式思考/回复收集（per-task，供每轮归档） ----------
def append_trace(text: str, task_id=None):
    tid = task_id or get_task_id()
    if not tid:
        return
    with _lock:
        _traces_by_task.setdefault(tid, []).append(text)


def take_trace(task_id):
    """取出并清空指定任务的流式思考/回复收集。"""
    with _lock:
        return _traces_by_task.pop(task_id, [])


# ---------- 工具调用结果收集（per-task，供资产提取） ----------
def append_tool_result(tool_name: str, tool_args: dict, output: str, task_id=None):
    tid = task_id or get_task_id()
    if not tid:
        return
    with _lock:
        _tools_by_task.setdefault(tid, []).append((tool_name, tool_args, str(output)))
    if tool_name != "execution_tool":
        text = str(output)
        preview = text[:2000]
        append_event(
            tid, "observation", actor="main",
            payload={"tool_name": tool_name, "args": tool_args or {},
                     "output_preview": preview, "output_size": len(text)},
            summary=preview[:1000],
        )


def peek_tool_results(task_id):
    """读取当前任务工具结果快照，不影响 legacy 消费者。"""
    with _lock:
        return list(_tools_by_task.get(task_id, []))


def take_tool_results(task_id):
    """取出并清空指定任务的工具调用结果。"""
    with _lock:
        return _tools_by_task.pop(task_id, [])
