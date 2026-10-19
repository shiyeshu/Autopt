import logging
logger = logging.getLogger("autopt.task.tools")
# tools/custom_tools.py (LangGraph 版本, 安全加固)
from langchain_core.tools import tool, StructuredTool
from pydantic import BaseModel, Field
import subprocess
import time
import os
import re
import sys
import threading
from pathlib import Path
from dotenv import load_dotenv

# 安全模块
from security import (
    ensure_utf8_console,
    check_command_safety,
    mission_control,
    file_write_lock,
    PathSandbox,
    create_job_limiter,
    assign_to_job,
    close_job,
)

ensure_utf8_console()

# ========== 1) 路径与环境变量 ==========
THIS_FILE = Path(__file__).resolve()
TEAM_DIR = THIS_FILE.parent.parent  # D:\project\autopt (项目根)
PROJECT_ROOT = TEAM_DIR

# 确保能 import project_root 下的模块（如 config.py），以及 team 下的 graph.py/tools/
sys.path.insert(0, str(TEAM_DIR))
sys.path.insert(0, str(PROJECT_ROOT))

# 加载 .env（位于项目根目录）
from config import config

toolspath = config.TOOLS_ROOT_DIR
# 工具沙箱：限制 list_custom_tool 只能访问 aptools 内部
tools_sandbox = PathSandbox(toolspath)

# P1-1: list_custom_tool 结果缓存（同目录 60s 内不重复列，省 LLM 往返与 token）
_LIST_CACHE: dict = {}
_LIST_CACHE_LOCK = threading.Lock()
_LIST_CACHE_TTL = 60.0


# ========== 执行器工具 ==========
class ExecutionToolInput(BaseModel):
    cmd: str = Field(..., description="要执行的命令字符串")


@tool(args_schema=ExecutionToolInput)
def execution_tool(cmd: str) -> str:
    """执行 shell 命令并返回输出，同时把结果写入 mission.log。"""
    command = cmd.replace("`", "").strip()

    def _record(status: str, exit_code=None, stdout="", stderr="", duration=0.0,
                timed_out=False, cancelled=False):
        try:
            from task_logging import record_execution_result
            record_execution_result(
                command, status, exit_code, stdout, stderr, duration,
                timed_out=timed_out, cancelled=cancelled,
            )
        except Exception:
            pass

    # 防"解释性文本+命令"混合：多行内容在 CreateProcess/Shell 下整串被当作
    # 可执行文件名解析，必然 0.0x 秒空输出失败——直接给出明确格式错误，避免静默报废一轮
    if "\n" in command:
        msg = "命令格式错误: 命令包含多行内容（疑似混入解释性文本），请只提交单条命令。"
        _record("blocked", stderr=msg)
        return msg

    logger.debug(f"[SYSTEM TOOL] Received command: {command}")

    # --- P0-2: 黑名单加固（防绕过） ---
    safe, reason = check_command_safety(command)
    if not safe:
        logger.debug(f"[SECURITY ALERT] Blocked command: {command} | reason: {reason}")
        msg = f"SECURITY ALERT: Command blocked due to security policy. ({reason})"
        _record("blocked", stderr=msg)
        return msg

    # --- 架构4: 停止检查（per-task：单任务停止不影响其他任务） ---
    from task_logging import get_stop_event
    _stop_ev = get_stop_event()
    if _stop_ev is not None and _stop_ev.is_set():
        msg = "SYSTEM: 任务已被用户停止，命令未执行。"
        _record("cancelled", cancelled=True, stderr=msg)
        return msg
    if mission_control.stopped:
        msg = "SYSTEM: 任务已被用户停止，命令未执行。"
        _record("cancelled", cancelled=True, stderr=msg)
        return msg

    try:
        start_time = time.time()

        # --- 轻量沙箱（无 VM/Docker）---
        # 1) Windows Job Object: 限制内存/进程数，句柄关闭时自动终止全部子进程
        # 2) 工作目录隔离: 命令在任务工作目录内运行
        # 3) TEMP/TMP 隔离: 临时文件写入任务目录 _tmp，不污染系统临时目录
        hjob = create_job_limiter(memory_mb=1024, max_procs=20)
        cwd = None
        env = None
        try:
            import agents as _ag
            from task_logging import get_work_dir
            twd = get_work_dir() or getattr(_ag, "TASK_WORK_DIR", "") or ""
            if twd and os.path.isdir(twd):
                cwd = twd
                tmp = os.path.join(twd, "_tmp")
                os.makedirs(tmp, exist_ok=True)
                env = dict(os.environ)
                env["TEMP"] = tmp
                env["TMP"] = tmp
        except Exception:
            pass

        # 使用 Popen 以便支持停止按钮终止进程
        popen_kwargs = dict(
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
        )
        # Linux 下使用独立进程组，便于 stop 时终止整个子进程树（Windows 由 Job Object 承担）
        if os.name != "nt":
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(command, **popen_kwargs)
        if hjob:
            assign_to_job(hjob, proc.pid)
        # per-task 子进程注册（单任务停止时只终止本任务进程）
        from task_logging import register_proc as _reg_proc, unregister_proc as _unreg_proc
        _reg_proc(proc)
        mission_control.register_proc(proc)

        try:
            stdout_text, stderr_text = proc.communicate(timeout=500)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout_text, stderr_text = proc.communicate()
            duration = time.time() - start_time
            stdout_dec = stdout_text.decode('utf-8', errors='replace')
            stderr_dec = stderr_text.decode('utf-8', errors='replace')
            _record("timeout", proc.returncode, stdout_dec, stderr_dec, duration, timed_out=True)
            return f"执行超时(>500s)，已强制终止。\n{stdout_dec[:2000]}"
        finally:
            _unreg_proc(proc)
            mission_control.unregister_proc(proc)
            # 关闭 Job 句柄: 终止作业内全部子进程（防残留/僵尸进程）
            close_job(hjob)

        duration = time.time() - start_time

        stdout_text = stdout_text.decode("utf-8", errors="replace")
        stderr_text = stderr_text.decode("utf-8", errors="replace")

        _record(
            "success" if proc.returncode == 0 else "nonzero",
            proc.returncode, stdout_text, stderr_text, duration,
        )

        # 【已修复/默认关闭】DEBUG_THINK_BUG: 曾把工具输出中的 <think>/</think>
        # 替换为 <th_ink>/</th_ink>，以规避某些模型把工具输出误认为思考标签。
        # 根因是早期 prompt 模拟过 <think> 标签；现 prompt 已不再模拟，
        # 且 reasoning_content 已单独提取，故默认关闭以保持工具输出真实（渗透证据保真）。
        # 如仍需防御目标站点 HTML 中的 <think> 字符串，可在设置页开启 DEBUG_THINK_BUG=true。
        _debug_think = "false"
        try:
            import database as _db
            _debug_think = str(_db.get_setting("DEBUG_THINK_BUG", "false") or "false").lower()
        except Exception:
            _debug_think = os.getenv("DEBUG_THINK_BUG", "false").lower()
        if _debug_think == "true":
            stdout_text = stdout_text.replace("<think", "<th_ink").replace("</think>", "</th_ink>")
            stderr_text = stderr_text.replace("<think", "<th_ink").replace("</think>", "</th_ink>")

        # --- P1-6: 日志限长（防止 mission.log 无限膨胀 & 上下文爆掉） ---
        MAX_LOG = 50000
        stdout_log = stdout_text[-MAX_LOG:] if len(stdout_text) > MAX_LOG else stdout_text
        stderr_log = stderr_text[-MAX_LOG:] if len(stderr_text) > MAX_LOG else stderr_text
        truncated = len(stdout_text) > MAX_LOG or len(stderr_text) > MAX_LOG

        log_entry = (
            f"\n[EXECUTION TOOL]\n"
            f"Time: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"Command: {command}\n"
            f"Duration: {duration:.2f}s\n"
            f"STDOUT:\n{stdout_log}\n"
            f"STDERR:\n{stderr_log}\n"
            + ("[输出过长已截断]\n" if truncated else "")
            + "=" * 80
            + "\n"
        )

        # --- P1-8: 文件写入加锁（多任务: 写线程局部 core 日志） ---
        from task_logging import get_core_path
        log_path = get_core_path(config.LOG_FILE_PATH)
        with file_write_lock:
            os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as logfile:
                logfile.write(log_entry)
                logfile.flush()

        # --- P1-6: 返回给 LLM 的输出也限长 ---
        MAX_RETURN = 8000
        label = "执行完成" if proc.returncode == 0 else "执行失败"
        out = f"{label} ({duration:.1f}s, exit_code={proc.returncode})"
        if stdout_text.strip():
            out += f"\nSTDOUT:\n{stdout_text[:5500]}"
            if len(stdout_text) > 5500:
                out += "\n...[标准输出已截断]"
        if stderr_text.strip():
            out += f"\nSTDERR:\n{stderr_text[:2000]}"
            if len(stderr_text) > 2000:
                out += "\n...[标准错误已截断]"
        if not stdout_text.strip() and not stderr_text.strip():
            out += " - 无输出"
        if len(out) > MAX_RETURN:
            out = out[:MAX_RETURN] + "\n...[输出过长已截断]"
        return out

    except Exception as e:
        from task_logging import get_core_path
        log_path = get_core_path(config.LOG_FILE_PATH)
        with file_write_lock:
            os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as logfile:
                logfile.write(f"[ERROR] Command failed: {command}\n{str(e)}\n{'=' * 80}\n")
        msg = f"执行失败: {str(e)}"
        _record("spawn_error", stderr=msg)
        return msg


# ========== 工具查看器 ==========
class ListCustomToolInput(BaseModel):
    subdir: str = Field(default="", description="子目录名称，不填则列出工具根目录")


@tool(args_schema=ListCustomToolInput)
def list_custom_tool(subdir: str = "") -> str:
    """用于列出指定目录下的内容，返回文件和子目录列表。

    允许访问：工具目录（aptools）+ 当前任务工作目录（task_workspace 下的任务目录）。
    """
    if subdir is None:
        subdir = ""
    clean_subdir = str(subdir).strip(" /\\\"\\'")
    logger.debug(f"\n[SYSTEM TOOL] 🔍 请求列出目录: '{clean_subdir}'")

    base_path = toolspath

    # 允许根：工具目录 + 任务工作目录（任务产物/脚本/下载文件都在这）
    allowed_roots = [str(Path(base_path).resolve())]
    try:
        import agents as _ag
        from task_logging import get_work_dir
        wd = get_work_dir() or getattr(_ag, "TASK_WORK_DIR", "") or ""
        if wd:
            allowed_roots.append(str(Path(wd).resolve()))
    except Exception:
        pass

    # --- 越界防护：必须落在任一允许根内（aptools / 任务工作目录） ---
    try:
        if clean_subdir:
            raw = clean_subdir.strip().strip('"')
            p = Path(raw)
            if p.is_absolute():
                p = p.expanduser()
                resolved = p.resolve()
            else:
                resolved = (Path(base_path) / p).resolve()
            inside = False
            for root in allowed_roots:
                try:
                    resolved.relative_to(Path(root))
                    inside = True
                    break
                except ValueError:
                    continue
            if not inside:
                raise ValueError(
                    f"路径越界: 只允许访问 {'、'.join(allowed_roots)} 内的文件，收到 {resolved}"
                )
            target_path = resolved
        else:
            target_path = Path(base_path).resolve()
    except ValueError as e:
        msg = f"SYSTEM ERROR: {str(e)}"
        logger.debug(f"[SYSTEM TOOL] ❌ {msg}")
        return msg

    target_path = str(target_path)
    logger.debug(f"[SYSTEM TOOL] 📂 尝试访问绝对路径: {target_path}")

    # P1-1: 60s 缓存命中直接返回（仅缓存成功的目录列表）
    _cache_key = target_path.lower()
    _now = time.time()
    with _LIST_CACHE_LOCK:
        _hit = _LIST_CACHE.get(_cache_key)
        if _hit and _now - _hit[0] < _LIST_CACHE_TTL:
            return _hit[1]

    if not os.path.exists(target_path):
        msg = f"SYSTEM ERROR: 目录不存在: {target_path}"
        logger.debug(f"[SYSTEM TOOL] ❌ {msg}")
        return msg

    if not os.path.isdir(target_path):
        msg = f"SYSTEM ERROR: 这是一个文件，不是目录: {target_path}"
        logger.debug(f"[SYSTEM TOOL] ❌ {msg}")
        return msg

    try:
        items = os.listdir(target_path)
        if not items:
            logger.debug(f"[SYSTEM TOOL] ⚠️ 目录是空的")
            return f"SYSTEM NOTICE: 目录 '{target_path}' 存在，但是里面是空的。"

        # bug2修复: 知名工具用途标注，帮助 AI 识别工具能力
        KNOWN_TOOLS = {
            "nmap": "端口/服务扫描",
            "sqlmap": "SQL注入检测与利用",
            "dirsearch": "目录/路径爆破",
            "ffuf": "Web模糊测试/目录爆破",
            "fscan": "内网快速扫描(端口+漏洞)",
            "nuclei": "模板化漏洞扫描",
            "hydra": "弱口令爆破",
            "gobuster": "目录/子域爆破",
            "nikto": "Web服务器扫描",
            "burpsuite": "Web代理/渗透测试",
            "masscan": "快速全端口扫描",
            "wpscan": "WordPress漏洞扫描",
            "metasploit": "漏洞利用框架",
            "beef": "浏览器攻击框架",
            "ncat": "网络连接工具",
            "curl": "HTTP请求工具",
            "wget": "文件下载工具",
        }

        result_lines = [f"Found {len(items)} items in {target_path}:"]
        for item in items:
            full_path = os.path.join(target_path, item)
            full_path = full_path.replace("\\", "/")
            # 工具用途标注（匹配已知工具名，忽略大小写）
            hint = ""
            item_lower = item.lower()
            for tool, usage in KNOWN_TOOLS.items():
                if tool in item_lower:
                    hint = f"  [{usage}]"
                    break
            if os.path.isdir(full_path):
                result_lines.append(f"[DIR] {full_path}{hint}")
            else:
                result_lines.append(f"[FILE] {full_path}{hint}")

        output = "\n".join(result_lines)
        logger.debug(f"[SYSTEM TOOL] ✅ 成功列出文件。")
        with _LIST_CACHE_LOCK:
            if len(_LIST_CACHE) > 512:  # 防膨胀：简单清空（全量重建成本低）
                _LIST_CACHE.clear()
            _LIST_CACHE[_cache_key] = (time.time(), output)
        return output

    except Exception as e:
        err = f"SYSTEM ERROR: 读取目录失败: {str(e)}"
        logger.debug(f"[SYSTEM TOOL] ❌ {err}")
        return err
