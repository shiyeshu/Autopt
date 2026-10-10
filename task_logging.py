# task_logging.py - 任务线程局部上下文 + 全局 per-task 注册表
# 多任务并发下，每个任务的 worker 线程设置自己的日志路径 / 场景提示 / 停止事件，
# write_ui_log / execution_tool 等通过本模块读取当前线程配置。
# 独立模块避免 agents <-> tools 循环导入。
import os
import signal
import threading

_local = threading.local()

# 全局 per-task 数据（跨线程访问，需加锁）
_lock = threading.Lock()
_procs_by_task: dict = {}    # task_id -> set[Popen]（该任务运行中的子进程）
_traces_by_task: dict = {}   # task_id -> list[str]（流式思考/回复收集）
_tools_by_task: dict = {}    # task_id -> list[(tool_name, args, output)]


def set_task_context(task_id=None, ui_path=None, core_path=None, scene_hint="", stop_event=None, work_dir=None):
    """由任务引擎在 worker 线程启动时调用，配置线程局部上下文。"""
    _local.task_id = task_id
    _local.ui_path = ui_path
    _local.core_path = core_path
    _local.scene_hint = scene_hint
    _local.stop_event = stop_event
    _local.work_dir = work_dir


def get_task_id():
    return getattr(_local, "task_id", None)


def get_ui_path(default: str) -> str:
    return getattr(_local, "ui_path", None) or default


def get_core_path(default: str) -> str:
    return getattr(_local, "core_path", None) or default


# 场景完成契约协议：完成标准由"场景提示词"定义；strategist 达成后在策略末尾输出该标记，
# 引擎据此提前收尾（不依赖任何中文关键词/证据检测）。场景作者只需在场景文案里写明完成标准。
COMPLETION_MARKER = "TASK_DONE"

_COMPLETION_PROTOCOL = (
    f"\n【完成契约】本场景的完成标准以场景提示中的约定为准。"
    f"当你判定完成标准已达成时，在策略末尾单独输出一行：{COMPLETION_MARKER}；"
    "未达成时不要输出该标记。"
)


def get_scene_hint(default: str = "") -> str:
    base = getattr(_local, "scene_hint", None) or default
    if not base:
        return ""
    return base + _COMPLETION_PROTOCOL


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


def take_tool_results(task_id):
    """取出并清空指定任务的工具调用结果。"""
    with _lock:
        return _tools_by_task.pop(task_id, [])
