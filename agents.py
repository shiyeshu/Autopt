import os
import sys
import re
import json
import time
import threading
import yaml
from pathlib import Path
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from state import PenTestState
from config import config
from security import (
    ensure_utf8_console,
    mission_control,
    file_write_lock,
)
from task_logging import get_scene_hint, get_ui_path, get_core_path, get_task_id

ensure_utf8_console()

THIS_FILE = Path(__file__).resolve()
PROJECT_ROOT = config.PROJECT_ROOT
env_path = PROJECT_ROOT / ".env"
if env_path.exists():
    load_dotenv(dotenv_path=env_path)

sys.path.insert(0, str(PROJECT_ROOT))

from tools.system_tools import file_read_tool, file_write_tool, get_skill_content_tool
from tools.custom_tools import execution_tool, list_custom_tool

# P0-3: 内置网络工具已废弃（不再注入 agent 工具集），HTTP 侦察/下载统一走 curl/httpx 执行通道
_NETWORK_ONLY_TOOLS = frozenset({
    "http_get_tool", "http_post_tool",
    "dns_lookup_tool", "port_probe_tool", "whois_lookup_tool",
})

# 模块7: Agent 配置优先从 agent_manager 读取（用户可增删改查角色）；
# 回退到 YAML 文件（内置默认）
from agent_manager import load_agent_configs as _load_agent_cfg

try:
    agents_config = _load_agent_cfg()
except Exception:
    # 兜底：DB 不可用时回退到代码内置提示词（不再依赖 config/agents.yaml）
    from agent_manager import BUILTIN_AGENT_PROMPTS
    agents_config = BUILTIN_AGENT_PROMPTS
with open(str(PROJECT_ROOT / "config" / "tasks.yaml"), "r", encoding="utf-8") as f:
    tasks_config = yaml.safe_load(f)

# ========== 模块2: 插话机制（用户临时需求） ==========
# 用户随时插入的新需求，会在下一个 agent 执行时附加到 system prompt。
# 使用锁保证线程安全（GUI 线程写入，agent 线程读取）。
_interrupt_lock = threading.Lock()
_interrupt_requests: list[str] = []


def add_interrupt_request(text: str):
    """用户插入一条临时需求（GUI 调用）。"""
    with _interrupt_lock:
        _interrupt_requests.append(text)


def consume_interrupt_requests() -> str:
    """取出所有待处理的插话请求，返回格式化文本；无则返回空串。"""
    global _interrupt_requests
    with _interrupt_lock:
        if not _interrupt_requests:
            return ""
        reqs = _interrupt_requests
        _interrupt_requests = []
    lines = ["【用户临时插话】用户在任务进行中提出了以下新需求，请在本次执行中优先考虑："]
    for i, r in enumerate(reqs, 1):
        lines.append(f"{i}. {r}")
    lines.append("【插话结束】")
    return "\n".join(lines)


# ========== 模块1/10: RAG 与 Skill 注入 ==========
# 懒加载避免循环依赖
_rag_store = None
_skill_manager = None


def _get_rag_store():
    global _rag_store
    if _rag_store is None:
        from rag_store import rag_store
        _rag_store = rag_store
    return _rag_store


def _get_skill_manager():
    global _skill_manager
    if _skill_manager is None:
        from skill_manager import skill_manager
        _skill_manager = skill_manager
    return _skill_manager


def build_context_injections(target: str = "", mission_history: str = "", skill_mode: str = "index") -> str:
    """构建注入 system prompt 的上下文（RAG 知识 + 激活的 Skill）。

    skill_mode:
      - "index": 只注入 skill 名称+简介索引（默认；指挥官/副官/执行专家常驻，省 token）
      - "full":  注入全部激活 skill 完整正文（注意可能达十万字级，仅按需使用，受上限截断保护）
      - "none":  不注入 skill（inspector/html_reporter 不需要）
    返回格式化文本；无可用内容返回空串。
    """
    MAX_RAG_CHARS = 6000           # RAG 注入上限（字）
    MAX_SKILL_FULL_CHARS = 30000   # full 模式技能注入防御上限（字）
    parts = []
    try:
        rag_prompt = _get_rag_store().build_rag_prompt(
            f"{target} {mission_history[:500]}", limit=3
        )
        if rag_prompt:
            parts.append(str(rag_prompt)[:MAX_RAG_CHARS])
    except Exception:
        pass
    try:
        if skill_mode == "full":
            skills = _get_skill_manager().get_active_skills_content()
            if skills:
                skills = str(skills)[:MAX_SKILL_FULL_CHARS]
        elif skill_mode == "index":
            skills = _get_skill_manager().get_skill_index()
        else:
            skills = ""
        if skills:
            parts.append(skills)
    except Exception:
        pass
    return "\n\n".join(parts)


# 当前任务上下文（供 RAG 检索注入用，由各 node 入口更新）
CURRENT_TARGET = ""
CURRENT_HISTORY = ""

# 当前任务场景提示（由任务引擎在启动时设置，注入 strategist/operator 的 system prompt）
CURRENT_SCENE_HINT = ""

# 功能优化5: 任务专属工作目录（AI 产生的文件统一存放）
TASK_WORK_DIR = ""


def set_task_work_dir(path: str):
    """设置当前任务的工作目录（由 GUI 在任务启动时调用）。"""
    global TASK_WORK_DIR
    TASK_WORK_DIR = path


def get_work_dir_hint() -> str:
    """返回工作目录提示文本（注入 system prompt，指导 AI 文件存放；含目录内已有文件清单）。"""
    from task_logging import get_work_dir
    work_dir = get_work_dir() or TASK_WORK_DIR
    if not work_dir:
        return ""
    lines = [
        f"【任务工作目录】本次任务的工作目录为: {work_dir}",
        "所有脚本、扫描结果、临时文件等一律保存到此目录中，便于统一管理。"
        "保存文件时使用绝对路径写入该目录。",
    ]
    try:
        items = sorted(os.listdir(str(work_dir)))
        if items:
            lines.append("【该目录内当前已有的文件】" + "、".join(items[:40]))
        else:
            lines.append("【该目录内当前为空】")
    except Exception:
        pass
    return "\n".join(lines)


def get_batch_hint() -> str:
    """批量操作倾向提示：优先用专业工具，缺工具才写脚本。"""
    return (
        "【工具优先原则】当需要目录扫描、端口扫描、SQL注入检测等批量操作时，"
        "**必须优先使用工具目录中已有的专业工具**（如 dirsearch 目录扫描、"
        "nmap 端口扫描、sqlmap SQL注入、fscan 综合扫描等），这些工具支持"
        "批量遍历、效率高且结果可靠。\n"
        "只有在工具目录中没有合适的工具、或需要完全自定义的特殊逻辑时，"
        "才考虑编写脚本（Python/Shell）。脚本保存到任务工作目录后运行。\n"
        "禁止为了展示能力而重复造轮子——能用现成工具绝不自写脚本。\n"
        "【脚本优先（批量/复杂/多步任务）】当任务需要批量遍历、高频/并发请求、复杂多步或自定义解析时，"
        "优先编写 Python/Shell 脚本保存到任务工作目录再执行（输出 action=script 交给脚本引擎节点生成，"
        "脚本引擎会自行写入工作目录并校验，然后由执行器运行），而不是用一条超长命令、拼接复杂命令或高频重复发送；"
        "单条简单命令才直接执行。\n"
        "【工具倾向（参考，不限定）】同类操作可优先考虑工具目录中的成熟专业工具"
        "（如目录爆破通常首选 dirsearch、端口扫描 nmap、SQL 注入 sqlmap、弱口令 hydra/fscan 等），"
        "以工具目录实际存在与目标场景为准，可灵活选择工具或脚本方案，不必机械套用。\n"
        "禁止用系统命令替代工具目录中的专业工具："
        "HTTP 侦察用 curl（-s -L -k -i --max-time 15）或工具目录中的 httpx（-u <url> -title -status-code -web-server -tech-detect），"
        "端口扫描必须用 nmap，目录扫描必须用 dirsearch。\n"
        "【二进制下载】下载**二进制文件**（zip/备份包/可执行文件等）时，"
        "必须用 curl/wget 的 -o 参数保存到任务工作目录再解压读取；下载后禁止拼接到执行链（此类命令被安全策略拦截）。"
    )


ROLE_NAME_MAP = {
    "STRATEGIST": "渗透指挥官",
    "DEPUTY": "副指挥官",
    "OPERATOR": "战术执行专家",
    "INSPECTOR": "验证与进度官",
    "COMPRESSOR": "会话压缩专家",
    "SCRIPT_ENGINE": "脚本工程师",
    "REPORT_ASSISTANT": "专项报告助手",
    "CONSULTANT": "任务咨询顾问",
    "HTML_REPORTER": "高级渗透测试报告分析师",
}


COT_INSTRUCTION = "如果你决定调用工具，请在思考之后立即生成工具调用。\n【重要】请全程使用中文思考与输出。"


def read_mission_log(max_chars: int = 20000) -> str:
    log_path = get_core_path(config.LOG_FILE_PATH)
    if not os.path.exists(log_path):
        return "[mission.log 不存在]"

    try:
        with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        if not content.strip():
            return "[mission.log 为空]"
        if len(content) > max_chars:
            return content[-max_chars:]
        return content
    except Exception as e:
        return f"[读取 mission.log 失败: {str(e)}]"


def load_user_requirements() -> str:
    """从任务持久化读取用户需求（插话/继续统一来源，strategist 与报告节点使用）。"""
    try:
        task_id = get_task_id()
        if not task_id:
            return ""
        import database as _db
        reqs = _db.get_task_requirements(task_id) or ""
        return reqs.strip()
    except Exception:
        return ""


def get_role_display_name(role_name: str) -> str:
    return ROLE_NAME_MAP.get(role_name, role_name)


def summarize_history(history_text: str) -> str:
    """LLM 会话压缩：把早期轮次完整记录压缩为保留重点的要点摘要。

    使用 compressor 角色；失败时返回空串（调用方保留原文，安全兜底）。
    """
    history_text = (history_text or "").strip()
    if not history_text:
        return ""
    try:
        cfg = agents_config.get("compressor") or {}
        llm = create_llm("COMPRESSOR", temperature=0.1)
        sys_prompt = (
            f"Role: {cfg.get('role', '会话压缩专家')}\n"
            f"Goal: {cfg.get('goal', '压缩历史保留重点')}\n"
            f"Backstory: {cfg.get('backstory', '')}\n"
            + "只输出压缩后的摘要文本，不输出解释，不使用 Markdown 标题。"
        )
        user_text = (
            "请把以下多轮完整任务记录压缩为保留重点的要点摘要：\n\n"
            "【压缩规则】\n"
            "- 每轮保留：已确认事实与发现、关键命令与结果要点、重要资产/指纹/漏洞、进度状态\n"
            "- 删除冗余过程性描述；不得编造记录中不存在的内容\n"
            "- 每轮一段，格式: [Round N 摘要] 要点...\n\n"
            "=== 待压缩记录开始 ===\n"
            f"{history_text}\n"
            "=== 待压缩记录结束 ==="
        )
        resp = llm.invoke(
            [SystemMessage(content=sys_prompt), HumanMessage(content=user_text)]
        )
        text = getattr(resp, "content", "") or ""
        text = str(text).strip()
        if not text:
            write_ui_log("[WARN] ⚠️ 会话压缩返回为空，保留原文")
        return text
    except Exception as e:
        write_ui_log(f"[WARN] ⚠️ 会话压缩失败，保留原文: {str(e)[:120]}")
        return ""


def generate_special_report(context_text: str, scene_name: str, scene_desc: str,
                            scene_prompt: str, extra_notes: str = "") -> str:
    """专项报告助手：基于任务上下文 + 场景倾向，用 LLM 生成 Markdown 专项报告。

    独立功能角色（report_assistant），不在任务 loop 中。
    """
    try:
        cfg = agents_config.get("report_assistant") or {}
        llm = create_llm("REPORT_ASSISTANT", temperature=0.2)
        sys_prompt = (
            f"Role: {cfg.get('role', '专项报告助手')}\n"
            f"Goal: {cfg.get('goal', '生成专项报告')}\n"
            f"Backstory: {cfg.get('backstory', '')}\n"
            "只输出 Markdown 报告正文，不输出解释性前言。"
        )
        scene_block = (
            f"【报告倾向场景】\n场景名称: {scene_name}\n"
            f"场景描述: {scene_desc or '（无）'}\n"
            f"场景倾向: {scene_prompt or '（无，按通用渗透测试报告标准）'}\n"
        )
        notes_block = f"\n【用户补充说明】\n{extra_notes}\n" if (extra_notes or "").strip() else ""
        user_text = (
            "请基于以下任务上下文，结合场景倾向，生成一份专项 Markdown 报告。\n\n"
            f"{scene_block}"
            f"{notes_block}\n"
            "=== 任务上下文开始 ===\n"
            f"{context_text}\n"
            "=== 任务上下文结束 ==="
        )
        resp = llm.invoke(
            [SystemMessage(content=sys_prompt), HumanMessage(content=user_text)]
        )
        return str(getattr(resp, "content", "") or "").strip()
    except Exception as e:
        write_ui_log(f"[WARN] ⚠️ 专项报告生成失败: {str(e)[:120]}")
        return ""


def consultant_answer(question: str, context_text: str) -> str:
    """任务咨询顾问：基于任务上下文回答用户问题。

    独立功能角色（consultant），不在任务 loop 中。
    """
    try:
        cfg = agents_config.get("consultant") or {}
        llm = create_llm("CONSULTANT", temperature=0.2)
        sys_prompt = (
            f"Role: {cfg.get('role', '任务咨询顾问')}\n"
            f"Goal: {cfg.get('goal', '回答任务相关问题')}\n"
            f"Backstory: {cfg.get('backstory', '')}\n"
            "直接输出回答正文，不使用 Markdown 标题（可用加粗/列表）。"
        )
        user_text = (
            f"用户问题: {question}\n\n"
            "请基于以下任务上下文回答。记录中没有的信息明确说明'任务记录中未找到'，"
            "不要编造。回答时尽可能引用任务中的命令/结果/轮次作为依据。\n\n"
            "=== 任务上下文开始 ===\n"
            f"{context_text}\n"
            "=== 任务上下文结束 ==="
        )
        resp = llm.invoke(
            [SystemMessage(content=sys_prompt), HumanMessage(content=user_text)]
        )
        return str(getattr(resp, "content", "") or "").strip()
    except Exception as e:
        write_ui_log(f"[WARN] ⚠️ 任务咨询失败: {str(e)[:120]}")
        return f"咨询失败: {str(e)[:200]}"


# 当轮流式内容收集（思考/回复）：每轮结束后由任务引擎归档到 messages 表（role=trace），
# 使 RAG 收录与历史会话能拿到 ui_mission.log 独有的思考过程与流式回复，且跨任务持久。
# 多任务并发下按 task 隔离（见 task_logging._traces_by_task）。
_trace_lock = threading.Lock()


def take_trace_buffer() -> list:
    """兼容保留：实际数据在 task_logging（per-task），直接调用 task_logging.take_trace。"""
    from task_logging import take_trace
    return take_trace(get_task_id())


def record_tool_result(tool_name: str, tool_args: dict, output: str):
    """记录一次工具调用结果（供资产提取，不影响主流程；per-task）。"""
    try:
        from task_logging import append_tool_result
        append_tool_result(tool_name, tool_args, str(output))
    except Exception:
        pass


def take_tool_results() -> list:
    """兼容保留：实际数据在 task_logging（per-task）。"""
    from task_logging import take_tool_results as _take
    return _take(get_task_id())


def write_ui_log(text: str):
    # 收集流式思考/回复（供每轮归档，不影响原有落盘逻辑；per-task 隔离）
    if text.startswith("[THOUGHT]") or text.startswith("[REPLY]"):
        try:
            from task_logging import append_trace
            append_trace(text)
        except Exception:
            pass
    # 多任务: 线程局部上下文（任务 id / ui 日志路径）
    from task_logging import get_task_id, get_ui_path
    task_id = get_task_id()
    # 方案D: 同步推送到内存管道（前端 WebSocket 实时接收，按任务分流）
    try:
        from logbus import logbus
        logbus.append("ui", text, task_id=task_id)
    except Exception:
        pass
    ui_log_path = get_ui_path(config.UI_LOG_FILE_PATH)
    try:
        with file_write_lock:
            os.makedirs(os.path.dirname(ui_log_path) or ".", exist_ok=True)
            with open(ui_log_path, "a", encoding="utf-8") as f:
                f.write(text + "\n")
    except Exception:
        with file_write_lock:
            with open(str(PROJECT_ROOT / "ui_mission.log"), "a", encoding="utf-8") as f:
                f.write(text + "\n")


def write_core_log(text: str):
    # 多任务: 线程局部 core 日志路径
    from task_logging import get_task_id, get_core_path
    task_id = get_task_id()
    # 方案D: 同步推送到内存管道（core 源日志也实时可见）
    try:
        from logbus import logbus
        logbus.append("core", text, task_id=task_id)
    except Exception:
        pass
    log_path = get_core_path(config.LOG_FILE_PATH)
    try:
        with file_write_lock:
            os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(text + "\n")
    except Exception:
        with file_write_lock:
            with open(str(PROJECT_ROOT / "mission.log"), "a", encoding="utf-8") as f:
                f.write(text + "\n")


def create_llm(role: str, temperature: float = 0.1):
    api_key = config.get_agent_api_key(role)
    model = config.get_agent_model(role)
    base_url = config.get_agent_base_url(role)

    if not api_key:
        raise ValueError(f"Missing API key for {role}")

    return ChatOpenAI(
        model=model,
        temperature=temperature,
        openai_api_key=api_key,
        openai_api_base=base_url,
        timeout=60,
        stream_usage=True,
        max_retries=0 if role in {"MAIN", "SHADOW"} else 2,
    )


def generate_task_title(target: str, requirement: str = "") -> str:
    """根据目标与用户需求，用 LLM 生成简洁的中文任务标题（自动命名）。

    失败时返回空串（调用方回退为 target 本身）。
    """
    try:
        llm = create_llm("STRATEGIST", temperature=0.3)
        prompt = (
            "你是安全测试平台的任务命名助手。请根据下面给出的测试目标与用户需求，"
            "生成一个简洁的中文任务标题（不超过 18 字），格式如「XX 站点登录绕过专项检测」。"
            "只输出标题本身，不要引号、不要序号、不要任何解释。\n"
            f"目标: {str(target)[:120]}\n"
            f"用户需求: {(str(requirement) or '常规安全检查')[:200]}"
        )
        resp = llm.invoke(prompt)
        text = getattr(resp, "content", None)
        if text is None:
            text = str(resp)
        title = str(text).strip().strip('"').strip("'").strip("“”‘’")
        title = re.sub(r"[\r\n]+", " ", title).strip()
        return title[:40] if title else ""
    except Exception:
        return ""


def get_local_system_type() -> str:
    import platform
    system = platform.system().lower()
    if "windows" in system:
        return "windows"
    elif "linux" in system:
        return "linux"
    elif "darwin" in system:
        return "macos"
    return "unknown"


def build_os_hint() -> str:
    local_os = get_local_system_type()
    if local_os == "windows":
        return (
            "【重要提示：当前执行环境是 Windows】\n"
            "命令必须可在 Windows 上执行；不要生成或执行 bash/sh 专用命令。\n"
        )
    elif local_os == "linux":
        return (
            "【重要提示：当前执行环境是 Linux】\n"
            "命令必须可在 Linux 上执行；不要生成或执行 cmd/powershell 专用命令。\n"
        )
    elif local_os == "macos":
        return (
            "【重要提示：当前执行环境是 macOS】\n"
            "命令必须按类 Unix 环境执行；优先使用 bash/zsh 兼容语法。\n"
        )
    return "【重要提示：当前执行环境未知】请谨慎判断命令兼容性。\n"


def format_tool_call_detail(tool_name: str, tool_args) -> str:
    if not isinstance(tool_args, dict):
        return str(tool_args)

    if tool_name == "execution_tool":
        return tool_args.get("cmd", "")
    if tool_name == "list_custom_tool":
        subdir = tool_args.get("subdir", "")
        return f"subdir={subdir or '.'}"
    if tool_name == "file_read_tool":
        return tool_args.get("filename", "")
    if tool_name == "file_write_tool":
        filename = tool_args.get("filename", "")
        overwrite = tool_args.get("overwrite", True)
        return f"filename={filename}, overwrite={overwrite}"

    try:
        return json.dumps(tool_args, ensure_ascii=False)
    except Exception:
        return str(tool_args)


def summarize_tool_output(tool_name: str, tool_output: str) -> str:
    out = str(tool_output).strip()
    if not out:
        return "无输出"

    if tool_name == "execution_tool":
        lines = [x.strip() for x in out.splitlines() if x.strip()]
        if not lines:
            return "命令已执行"
        return lines[0]

    if tool_name == "file_read_tool":
        return "文件已读取"

    if tool_name == "file_write_tool":
        first_line = out.splitlines()[0].strip() if out.splitlines() else ""
        return first_line or "文件已写入"

    if tool_name == "list_custom_tool":
        lines = [x.strip() for x in out.splitlines() if x.strip()]
        if not lines:
            return "目录读取完成"
        if len(lines) == 1:
            return lines[0]
        return f"{lines[0]}（共 {len(lines) - 1} 条项目）"

    first_line = out.splitlines()[0].strip() if out.splitlines() else ""
    return first_line[:160] if first_line else "工具执行完成"


def _extract_reasoning(response) -> str:
    """提取 LLM 真实推理内容，避免把模型表面输出冒充为思考。

    优先级：
    1. response.reasoning_content（langchain 对部分模型自动映射）
    2. response.additional_kwargs.reasoning_content（deepseek 等原生存取）
    3. content 中显式的 "Thought:" 前缀文本
    返回空串表示没有真实推理内容。
    """
    # 1. langchain 映射字段
    reasoning = getattr(response, "reasoning_content", None)
    if reasoning and str(reasoning).strip():
        return str(reasoning)

    # 2. additional_kwargs 原生态（deepseek-reasoner / 部分网关）
    kwargs = getattr(response, "additional_kwargs", None) or {}
    reasoning = kwargs.get("reasoning_content") or kwargs.get("reasoning")
    if reasoning and str(reasoning).strip():
        return str(reasoning)

    # 3. content 显式 "Thought:" 前缀（模型主动输出时视为思考）
    content = getattr(response, "content", "") or ""
    if isinstance(content, str):
        stripped = content.strip()
        if stripped.lower().startswith("thought:"):
            return stripped
    return ""


# ========== 流式输出支持 ==========
STREAM_FLUSH_INTERVAL = 0.3  # reasoning 刷盘间隔（秒）
STREAM_LINE_MAX = 200        # 每次刷出的最大字符数
MAX_CTX_INJECTION = 30000    # 单角色单次注入上下文硬上限（字符，防 RAG/skill 异常爆炸）
# 换行编码标记：流式片段写入单行日志时，把真实换行替换为 ⏎，
# GUI 端解码回 \n，避免 markdown 结构（标题/段落/列表）被空格抹平
NEWLINE_MARK = "⏎"


def _encode_stream_text(text: str) -> str:
    """把文本中的换行编码为 ⏎（单行日志内保持结构信息）。"""
    return text.replace("\n", NEWLINE_MARK)


def _patch_reasoning_content_support():
    """
    langchain-openai 1.1.8 不解析 deepseek 的 reasoning_content 字段
    （_convert_delta_to_message_chunk 只处理 function_call/tool_calls），
    导致流式/非流式都拿不到模型思考内容。

    这里 monkey-patch 该转换函数，把 delta.reasoning_content 和
    message.reasoning_content 写入 additional_kwargs，兼容 deepseek-reasoner。
    """
    try:
        import langchain_openai.chat_models.base as _lc_base
        import langchain_core.messages as _lc_msg

        orig = _lc_base._convert_delta_to_message_chunk

        def _patched(delta: dict, default_class):
            chunk = orig(delta, default_class)
            if isinstance(chunk, _lc_msg.AIMessageChunk):
                rk = delta.get("reasoning_content")
                if rk:
                    chunk.additional_kwargs.setdefault("reasoning_content", "") 
                    # 注意: delta 转换的 chunk 每次都是新的，流式聚合靠 + 拼接；
                    # 这里直接写入，聚合时 LangChain 会自动拼接字符串字段
                    chunk.additional_kwargs["reasoning_content"] = rk
            return chunk

        if _lc_base._convert_delta_to_message_chunk is not orig:
            return  # 已打过补丁
        _lc_base._convert_delta_to_message_chunk = _patched
    except Exception:
        pass  # 补丁失败不影响主流程（仅拿不到思考）

    # 非流式路径: ChatOpenAI._create_chat_result 里的 message 解析
    try:
        import langchain_openai.chat_models.base as _lc_base2
        import langchain_core.messages as _lc_msg2

        # 检查 _create_chat_result 是否透传 reasoning_content
        orig_create = _lc_base2.ChatOpenAI._create_chat_result

        def _patched_create(self, response, generation_info=None):
            result = orig_create(self, response, generation_info)
            try:
                if response and response.choices:
                    msg = response.choices[0].message
                    # deepseek 的 message 可能是 dict 或 pydantic 对象
                    if isinstance(msg, dict):
                        rk = msg.get("reasoning_content")
                    else:
                        rk = getattr(msg, "reasoning_content", None)
                    if rk and result.generations:
                        # generations 结构可能是 List[ChatGeneration] 或 List[List[ChatGeneration]]
                        first = result.generations[0]
                        gen = first[0] if isinstance(first, list) and first else first
                        if hasattr(gen, "message") and hasattr(gen.message, "additional_kwargs"):
                            gen.message.additional_kwargs["reasoning_content"] = rk
            except Exception:
                pass
            return result

        if orig_create is not _patched_create:
            _lc_base2.ChatOpenAI._create_chat_result = _patched_create
    except Exception:
        pass


# 启动时安装补丁
_patch_reasoning_content_support()


def _stream_llm(llm_with_tools, messages, role_display):
    """
    流式调用 LLM：
    - 实时提取 reasoning_content（思考）写入 UI 日志，用户可见模型正在工作
    - 实时提取 content（回答文本）写入 UI 日志，用户可见模型的具体返回内容
    - 同时聚合所有 chunk 为完整响应（含 tool_calls），供后续驱动执行
    - reasoning_content 在 additional_kwargs 中是覆盖式，这里手动拼接保留完整
    返回: 聚合后的完整响应对象（与 invoke 返回结构兼容）
    """
    from langchain_core.messages import AIMessageChunk, AIMessage

    final_response = None
    reasoning_parts = []
    pending_reasoning = ""
    pending_content = ""
    last_flush = time.time()

    def flush_buffers():
        """把累积的思考/回答文本刷到 UI（按行分批，避免刷屏）。
        bug1修复: 抑制与上一轮高度重复的 content（ReAct 循环中模型
        反复输出相似措辞时不再刷屏）。"""
        nonlocal pending_reasoning, pending_content, last_flush, _last_flushed_content
        now = time.time()

        if pending_reasoning.strip():
            line = _encode_stream_text(pending_reasoning).strip()
            if line:
                if len(line) > STREAM_LINE_MAX:
                    write_ui_log(f"[THOUGHT] 🧠 {role_display} 思考: {line[:STREAM_LINE_MAX]}")
                    write_ui_log(f"[THOUGHT] ... {line[STREAM_LINE_MAX:STREAM_LINE_MAX * 2]}")
                else:
                    write_ui_log(f"[THOUGHT] 🧠 {role_display} 思考: {line}")
            pending_reasoning = ""

        if pending_content.strip():
            # 保留换行结构（编码为 ⏎），避免 markdown 被抹平成单行
            line = _encode_stream_text(pending_content).strip()
            if line:
                # 与上一次刷出的 content 比较，相似则跳过（重复输出抑制）
                is_similar = False
                if _last_flushed_content:
                    a, b = line[:200], _last_flushed_content[:200]
                    common = 0
                    for x, y in zip(a, b):
                        if x == y:
                            common += 1
                        else:
                            break
                    longer = max(len(a), len(b), 1)
                    if longer >= 8 and common / longer > 0.6:
                        is_similar = True
                if not is_similar or role_display == "MAIN":
                    for offset in range(0, len(line), STREAM_LINE_MAX):
                        write_ui_log(f"[REPLY] 💬 {role_display} 返回: {line[offset:offset + STREAM_LINE_MAX]}")
                    _last_flushed_content = line
            pending_content = ""

        last_flush = now

    # 流式循环
    _last_flushed_content = ""
    for chunk in llm_with_tools.stream(messages):
        # 停止检查
        if mission_control.stopped:
            write_ui_log(f"[ERROR] ⏹ {role_display} 流式输出被用户停止")
            break

        # 提取 reasoning_content（deepseek 等思考模型）
        rk = chunk.additional_kwargs.get("reasoning_content")
        if rk and str(rk).strip():
            reasoning_parts.append(str(rk))
            pending_reasoning += str(rk)

        # 提取 content（回答文本）
        c = getattr(chunk, "content", None)
        if isinstance(c, str) and c:
            pending_content += c

        # 聚合 chunk（content 自动拼接，tool_calls 由 langchain 内部合并）
        if final_response is None:
            final_response = chunk
        else:
            final_response = final_response + chunk

        # 定时把新增思考/回答刷到 UI（避免每个 chunk 写一行导致刷屏）
        now = time.time()
        if (pending_reasoning or pending_content) and (now - last_flush >= STREAM_FLUSH_INTERVAL):
            flush_buffers()

    # 刷出剩余思考/回答
    flush_buffers()

    # 手动补全 reasoning_content（AIMessageChunk + 不会合并 additional_kwargs 内的字符串字段）
    if reasoning_parts and final_response is not None:
        full_reasoning = "".join(reasoning_parts)
        if hasattr(final_response, "additional_kwargs"):
            final_response.additional_kwargs["reasoning_content"] = full_reasoning

    # 统一转为 AIMessage，保证与 invoke 返回结构完全一致
    if isinstance(final_response, AIMessageChunk):
        final_response = AIMessage(
            content=final_response.content or "",
            tool_calls=list(final_response.tool_calls or []),
            additional_kwargs=dict(final_response.additional_kwargs or {}),
            usage_metadata=getattr(final_response, "usage_metadata", None),
        )

    return final_response


def _invoke_llm(llm_with_tools, messages, role_display, before_fallback_call=None):
    """
    优先流式调用；流式失败自动回退到非流式 invoke，保证稳定性。
    返回: (response, streamed_content)
      - streamed_content: 流式已输出的 content 文本（避免重复记录）
    """
    try:
        resp = _stream_llm(llm_with_tools, messages, role_display)
        return resp, True
    except Exception as e:
        if role_display == "MAIN" and getattr(e, "status_code", None) not in {400, 405, 501}:
            raise
        write_ui_log(f"[WARN] ⚠️ {role_display} 流式调用失败({str(e)[:120]})，回退到非流式")
        if before_fallback_call:
            before_fallback_call()
        return llm_with_tools.invoke(messages), False


def _log_tool_evidence(tool_name: str, tool_args: dict, output: str):
    """把内置工具调用写入 mission.log（证据链）。

    execution_tool 已在工具内部自写 [EXECUTION TOOL] 完整日志，这里跳过；
    其余内置工具（http_get/http_post/dns_lookup/port_probe/whois 等）此前
    不产生任何文件日志，导致报告员读不到网络请求证据、任务显得"空转"，
    现统一在此补录，保证所有实际操作都有据可查。
    """
    if tool_name == "execution_tool":
        return
    try:
        log_path = get_core_path(config.LOG_FILE_PATH)
        with file_write_lock:
            os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(
                    f"\n[{tool_name}]\n"
                    f"Time: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                    f"Args: {json.dumps(tool_args, ensure_ascii=False)[:1000]}\n"
                    f"Output:\n{str(output)[:4000]}\n"
                    + "=" * 80
                    + "\n"
                )
    except Exception:
        pass


def execute_agent_logic(role_name, tools, system_text, user_text, max_steps=5, skill_mode: str = "none",
                        session_messages=None, before_model_call=None, after_model_call=None,
                        user_requirements_snapshot=None, refresh_user_context=None):
    from runtime_limits import BudgetExhausted
    role_display = get_role_display_name(role_name)
    write_ui_log(f"[AGENT] 🎯 {role_display} 已接管任务，开始分析...")

    # ========== 模块1/10: RAG + Skill 上下文注入 ==========
    try:
        ctx = "" if role_name == "MAIN" else build_context_injections(
            target=CURRENT_TARGET,
            mission_history=CURRENT_HISTORY,
            skill_mode=skill_mode,
        )
        if ctx:
            # 硬性护栏：无论任何模式，注入上下文总量不超过 MAX_CTX_INJECTION
            if len(ctx) > MAX_CTX_INJECTION:
                ctx = ctx[:MAX_CTX_INJECTION] + "\n...[上下文过长已截断]"
                write_ui_log(f"[WARN] ⚠️ {role_display} 注入上下文超限，截断至 {MAX_CTX_INJECTION} 字符")
            system_text = system_text + "\n\n" + ctx
            if skill_mode != "none":
                write_ui_log(f"[SKILL] 📚 已注入技能/知识与 RAG 上下文（{len(str(ctx))} 字，模式={skill_mode}）到 {role_display}")
    except Exception:
        pass

    llm = create_llm(role_name, temperature=0.05)

    # 模块7/9: 按 agent_manager 配置的工具 + 内置工具扩展角色工具集
    if tools:
        # 加载 agent_manager 为该角色配置的工具（若存在）
        try:
            from agent_manager import agent_manager as _am
            cfg_tools = [] if role_name == "MAIN" else _am.get_tools_for(role_name.lower())
            if cfg_tools:
                all_tools = {t.name: t for t in tools}
                # 内置工具补充（P0-3: 网络类内置工具已移除，统一走 curl/httpx 命令执行通道）
                try:
                    import builtin_tools as _bt
                    for bt in _bt.BUILTIN_TOOLS:
                        if bt.name in _NETWORK_ONLY_TOOLS:
                            continue
                        all_tools.setdefault(bt.name, bt)
                except Exception:
                    pass
                # 按配置选择（配置名可能包含内置工具名）
                merged = []
                for name in cfg_tools:
                    if name in all_tools:
                        merged.append(all_tools[name])
                if merged:
                    tools = merged
        except Exception:
            pass

        llm_with_tools = llm.bind_tools(tools)
        tool_map = {t.name: t for t in tools}
        # ========== 模块8: 工具缓存提示（节省 AI 消耗） ==========
        try:
            from tool_cache import tool_cache as _tc
            hints = []
            for t in ([] if role_name == "MAIN" else tools):
                h = _tc.build_tool_hint(t)
                if h:
                    hints.append(h)
            if hints:
                system_text = system_text + "\n\n【工具使用参考】以下为工具说明与常用参数（来自缓存，可减少试错）：\n" + "\n".join(hints)
        except Exception:
            pass
    else:
        llm_with_tools = llm
        tool_map = {}

    messages = session_messages if session_messages is not None else []
    if not messages:
        messages.append(SystemMessage(content=system_text))
    else:
        messages[0] = SystemMessage(content=system_text)
    messages.append(HumanMessage(content=user_text))
    streamed = True  # 默认视为已流式输出（循环异常退出时不重复记录）
    last_output = ""  # bug1修复: 记录上一轮 content，检测重复输出

    seen_requirements = user_requirements_snapshot

    def inject_user_updates(pending_tool_calls=None):
        nonlocal seen_requirements
        if role_name != "MAIN" or seen_requirements is None:
            return False
        latest = load_user_requirements()
        if not latest or latest == seen_requirements:
            return False
        added = latest[len(seen_requirements):].strip() if latest.startswith(seen_requirements) else latest
        seen_requirements = latest
        if not added:
            return False
        for pending in pending_tool_calls or []:
            messages.append(ToolMessage(content='{"status":"not_executed","reason":"user_instruction_updated"}', tool_call_id=pending["id"]))
        context = ''
        if refresh_user_context:
            context = '\n当前有效任务范围（替代此前范围信息）：' + json.dumps(refresh_user_context(), ensure_ascii=False)
        messages.append(HumanMessage(content="用户新增指令（在当前检查点读取，请优先调整后续计划；任务授权范围以更新后的契约为准）：\n" + added + context))
        write_ui_log("[USER] MAIN 已读取新增插话，将据此调整后续操作")
        return True

    for step in range(max_steps):
        # --- 架构4: 停止检查 ---
        if mission_control.stopped:
            write_ui_log(f"[ERROR] ❌ {role_display} 任务已被用户停止")
            return "SYSTEM: 任务已被用户停止。"

        try:
            inject_user_updates()
            # --- 问题1修复: 调用前状态日志（证明程序在运行） ---
            write_ui_log(f"[AGENT] ⏳ {role_display} 正在调用模型 API（流式），请稍候...")
            _t0 = time.time()
            if before_model_call:
                before_model_call()
            # 流式调用：思考/回答实时滚动输出，同时聚合完整响应
            response, streamed = _invoke_llm(llm_with_tools, messages, role_display,
                **({"before_fallback_call": before_model_call} if before_model_call else {}))
            if after_model_call:
                after_model_call(response)
            _elapsed = time.time() - _t0
            # (优化) 不打印"响应完成"，只保留开始行为，减少噪音
            messages.append(response)

            response_content = ""
            if hasattr(response, "content"):
                response_content = response.content or ""
            elif isinstance(response, str):
                response_content = response

            tool_calls = getattr(response, "tool_calls", [])
            has_tool_calls = bool(tool_calls)

            # bug1修复: 重复输出抑制——若本轮 content 与上轮高度相似，
            # 说明模型在 ReAct 循环中重复措辞，不再重复记录到 REPLY
            cur_text = str(response_content or "").strip()
            is_repeat = False
            if cur_text and last_output:
                # 简化相似度: 去除空白后比较公共前缀长度占比
                a, b = cur_text[:200], last_output[:200]
                common = 0
                for x, y in zip(a, b):
                    if x == y:
                        common += 1
                    else:
                        break
                longer = max(len(a), len(b), 1)
                # 比例阈值: 公共前缀占比>60% 且 至少重叠6个字符
                if longer >= 8 and common / longer > 0.6:
                    is_repeat = True
            if cur_text:
                last_output = cur_text

            # 问题2修复: 记录 LLM 具体返回内容（最终回答）
            if not has_tool_calls or (role_name == "MAIN" and response_content):
                # 流式已输出则不再重复；仅非流式回退时补充记录
                if not streamed and response_content and response_content.strip():
                    encoded = _encode_stream_text(str(response_content))
                    for offset in range(0, len(encoded), STREAM_LINE_MAX):
                        write_ui_log(f"[REPLY] 💬 {role_display} 返回: {encoded[offset:offset + STREAM_LINE_MAX]}")
                if not has_tool_calls:
                    if inject_user_updates():
                        continue
                    return response_content

            if tool_calls and inject_user_updates(tool_calls):
                continue

            for tool_call in tool_calls:
                tool_name = tool_call["name"]
                tool_args = tool_call["args"]
                tool_id = tool_call["id"]

                detail = format_tool_call_detail(tool_name, tool_args)
                write_ui_log(f"[TOOL] 🛠️ {role_display} 调用工具 [{tool_name}] 参数: {detail}")
                if tool_name == "get_skill_content_tool":
                    write_ui_log(f"[SKILL] 📖 {role_display} 读取技能详细内容: {detail}")

                if tool_name in tool_map:
                    try:
                        tool_output = tool_map[tool_name].invoke(tool_args)
                    except BudgetExhausted as limit:
                        for pending in tool_calls[tool_calls.index(tool_call):]:
                            messages.append(ToolMessage(content=json.dumps({"status": "budget_exhausted", "budget": limit.key,
                                "executed": False}), tool_call_id=pending["id"]))
                        raise
                    except Exception as tool_exc:
                        tool_output = json.dumps({"status": "tool_error", "error": str(tool_exc)[:500]}, ensure_ascii=False)
                else:
                    tool_output = f"Error: Tool {tool_name} not found."

                out_str = str(tool_output)
                summary = summarize_tool_output(tool_name, out_str)
                write_ui_log(f"[RESULT] 📥 工具 [{tool_name}] 结果: {summary}")

                # 证据链: 内置工具调用写入 mission.log（execution_tool 自带日志跳过）
                _log_tool_evidence(tool_name, tool_args, out_str)

                # 资产提取来源: 记录工具真实输出（任务引擎每轮结束据此提取资产）
                if role_name != "MAIN" or session_messages is None:
                    record_tool_result(tool_name, tool_args, out_str)

                # 模块8: 记录工具调用到缓存（供后续 LLM 参考成功参数）
                try:
                    from tool_cache import tool_cache as _tc
                    if role_name != "MAIN":
                        _tc.increment_usage(tool_name)
                        _tc.record_call(tool_name, tool_args, summary[:200])
                except Exception:
                    pass

                messages.append(ToolMessage(content=out_str, tool_call_id=tool_id))
                if role_name == "MAIN" and tool_name == "complete_unit":
                    completed = json.loads(out_str)
                    if isinstance(completed.get("unit_decision"), dict):
                        value = completed["unit_decision"]
                        for pending in tool_calls[tool_calls.index(tool_call) + 1:]:
                            messages.append(ToolMessage(content='{"status":"not_executed","reason":"unit_completed"}', tool_call_id=pending["id"]))
                        if inject_user_updates():
                            break
                        write_ui_log("[MAIN] 单元结论：" + str(value.get("reason", "")))
                        write_ui_log("[MAIN] 下一步：" + str(value.get("next_intent", "")))
                        return json.dumps(value, ensure_ascii=False)

        except BudgetExhausted:
            raise
        except Exception as e:
            write_ui_log(f"[ERROR] ❌ {role_display} 执行出错: {str(e)}")
            write_core_log(f"[ERROR] {role_display} 执行出错: {str(e)}")
            if isinstance(e, PermissionError):
                return f"SYSTEM: {str(e)}"
            if role_name == "MAIN":
                return f"SYSTEM ERROR: 模型或执行连接失败: {str(e)[:500]}"
            if step == max_steps - 1:
                return f"SYSTEM ERROR: {str(e)}"
            # P2: 简单指数退避后重试
            time.sleep(min(2 ** (step + 1), 8))

    # MAIN's per-unit batch boundary yields to the scheduler. It is not a
    # mission-wide resource limit and must never tell the model to stop testing.
    if role_name == "MAIN" and session_messages is not None and isinstance(messages[-1], ToolMessage):
        return json.dumps({"decision": "continue", "unit_yield": True,
            "reason": "当前测试单元的调用批次结束，工具结果与会话已保存；任务继续执行后续测试单元。",
            "next_intent": "沿用现有证据、假设和工具结果，继续尚未完成的目标验证。",
            "hypothesis_updates": [], "findings": []}, ensure_ascii=False)

    # A tool observation is not the agent's final answer. Reserve one final,
    # tool-free model call so a bounded tool loop can still hand off its result.
    if isinstance(messages[-1], ToolMessage):
        if mission_control.stopped:
            return "SYSTEM: 任务已被用户停止。"
        try:
            if before_model_call:
                before_model_call()
            response, _ = _invoke_llm(llm, messages + [HumanMessage(content=(
                "当前角色的调用批次结束。不要再调用工具；根据已获得的工具结果，"
                "立即按原系统提示的最终输出契约回答。若要求 JSON，只输出该 JSON；"
                "未完成或无法验证的事项必须说明，不得把工具输出直接当作最终结论。"
            ))], role_display, **({"before_fallback_call": before_model_call} if before_model_call else {}))
            if after_model_call:
                after_model_call(response)
            if getattr(response, "tool_calls", None):
                return "SYSTEM ERROR: 工具预算耗尽后未返回最终结论"
            messages.append(response)
            return str(getattr(response, "content", response) or "")
        except BudgetExhausted:
            raise
        except Exception as exc:
            return f"SYSTEM ERROR: 最终结论生成失败: {exc}"

    last_message = messages[-1]
    if hasattr(last_message, "content"):
        content = last_message.content
        # 流式已实时输出过 content，这里仅在非流式回退路径下补记
        if not streamed and content and str(content).strip():
            write_ui_log(f"[REPLY] 💬 {role_display} 最终返回: {_encode_stream_text(str(content))[:500]}")
        return content
    elif isinstance(last_message, str):
        if not streamed and last_message.strip():
            write_ui_log(f"[REPLY] 💬 {role_display} 最终返回: {_encode_stream_text(last_message)[:500]}")
        return last_message
    return str(last_message)


def strategist_node(state: PenTestState) -> PenTestState:
    cfg = agents_config["strategist"]
    task = tasks_config["strategy_task"]

    # 更新当前任务上下文（供 RAG/skill 注入用）
    global CURRENT_TARGET, CURRENT_HISTORY
    CURRENT_TARGET = state.get("target", "")
    CURRENT_HISTORY = state.get("mission_history", "") or ""

    # 完整上下文（不摘要不截断）：全量历史链 + 用户需求 + mission.log
    mission_hist = state.get("mission_history", "") or ""
    user_reqs = state.get("user_requirements") or load_user_requirements()
    log_text = read_mission_log(max_chars=30000)

    # 谏言回炉：指挥官收到副官谏言后，结合自己想法重新制定策略
    advice_block = ""
    if state.get("deputy_advice"):
        advice_block = (
            "\n\n=== 副官谏言（上一轮意见相左，需你重新制定） ===\n"
            f"{state['deputy_advice']}\n"
            "请认真评估副官意见：合理则采纳，不合理则坚持并说明理由。"
            "重新输出完整策略。"
        )

    # 当前轮次信息（指挥官掌握进度、判断收尾时机）
    cur_round = int(state.get("current_round") or 0)
    total_rounds = int(state.get("total_rounds") or 0)
    round_line = f"当前轮次: {cur_round} / {total_rounds}" if total_rounds else f"当前轮次: {cur_round}"
    if total_rounds and cur_round >= total_rounds - 1:
        round_line += "（已接近安全上限，若无新进展应建议收尾总结）"

    req_block = (
        "\n\n=== 用户需求（任务约束，必须优先满足） ===\n"
        f"{user_reqs}\n"
        "用户需求是任务的硬约束：首轮制定策略时必须纳入；"
        "若需求要求在任务结束时执行某操作，请明确将其列为后续各轮与收尾阶段必须落实的事项。"
        if user_reqs else ""
    )

    sys_prompt = (
        f"Role: {cfg['role']}\n"
        f"Goal: {cfg['goal']}\n"
        f"Backstory: {cfg['backstory']}\n"
        f"{COT_INSTRUCTION}\n"
        f"{get_batch_hint()}\n"
        f"{get_work_dir_hint()}\n"
        + (f"{get_scene_hint()}\n" if get_scene_hint() else "")
        + "你是整个任务的指挥官，负责总揽全部进度。你会收到历史战况上下文（mission_history，"
        "随任务推进，早期轮次可能以压缩摘要形式呈现，近期轮次为完整记录）和 mission.log 证据正文。\n"
        "mission.log 是权威证据源；两者共同构成你对全局的掌握。\n"
        "你必须严格基于日志中出现的真实文本做判断，严禁编造未发生的发现。\n"
        "如果日志中包含 HTTP 响应、HTML、命令输出、报错、版本、框架指纹，"
        "不得说“日志为空”或“没有有效信息”，除非日志正文确实为空。"
    )

    task_prompt = (
        f"{task['description']}\n\n"
        f"目标: {state['target']}\n"
        f"{round_line}\n"
        f"{req_block}\n"
        f"{advice_block}\n\n"
        "=== 完整历史战况 (mission_history) 开始 ===\n"
        f"{mission_hist if mission_hist else '(首轮，暂无历史战况)'}\n"
        "=== 完整历史战况结束 ===\n\n"
        "=== mission.log 正文开始 ===\n"
        f"{log_text}\n"
        "=== mission.log 正文结束 ===\n\n"
        "作为指挥官，请基于以上完整信息：\n"
        "1. 确认用户需求与已确认事实；\n"
        "2. 识别技术栈/指纹；\n"
        "3. 综合全局给出下一步策略（若评估任务目标已达成或无法继续，可明确建议收尾总结）。\n"
    )

    result = execute_agent_logic(
        "STRATEGIST",
        [file_read_tool, get_skill_content_tool],
        sys_prompt,
        task_prompt,
        max_steps=6,
        skill_mode="index",
    )
    # 回炉时清除上一轮谏言，避免重复注入；保留 debate_count（图内条件边计数）
    return {
        **state,
        "strategy": result,
        "deputy_advice": "",
        "deputy_verdict": "",
    }


def deputy_node(state: PenTestState) -> PenTestState:
    cfg = agents_config["deputy"]
    task = tasks_config["deputy_task"]

    # 副官与指挥官拿相同完整上下文，独立分析自己的方案后再对比
    mission_hist = state.get("mission_history", "") or ""
    user_reqs = state.get("user_requirements") or load_user_requirements()
    log_text = read_mission_log(max_chars=30000)

    req_block = (
        "\n\n=== 用户需求（任务约束） ===\n"
        f"{user_reqs}\n"
        if user_reqs else ""
    )

    sys_prompt = (
        f"Role: {cfg['role']}\n"
        f"Goal: {cfg['goal']}\n"
        f"Backstory: {cfg['backstory']}\n"
        f"{COT_INSTRUCTION}\n"
        + "按 Backstory 的职责执行：独立分析 → 与指挥官策略对比 → 输出结论；\n"
        "结论必须包含 VERDICT: AGREE 或 VERDICT: DISAGREE（意见相左时给出谏言，供指挥官回炉）。"
    )

    # 当前轮次信息（副官与指挥官掌握同样进度）
    cur_round = int(state.get("current_round") or 0)
    total_rounds = int(state.get("total_rounds") or 0)
    round_line = f"当前轮次: {cur_round} / {total_rounds}" if total_rounds else f"当前轮次: {cur_round}"

    task_prompt = (
        f"{task['description']}\n\n"
        f"目标: {state['target']}\n"
        f"{round_line}\n"
        f"{req_block}\n\n"
        "=== 指挥官策略（待校验） ===\n"
        f"{state.get('strategy', '')}\n\n"
        "=== 完整历史战况 (mission_history) 开始 ===\n"
        f"{mission_hist if mission_hist else '(暂无历史战况)'}\n"
        "=== 完整历史战况结束 ===\n\n"
        "=== mission.log 正文开始 ===\n"
        f"{log_text}\n"
        "=== mission.log 正文结束 ===\n\n"
        "请先独立分析（参考历史与日志），再对比指挥官策略，按系统提示输出结论。"
        "结论必须包含 VERDICT: AGREE 或 VERDICT: DISAGREE。"
    )

    result = execute_agent_logic(
        "DEPUTY",
        [get_skill_content_tool],
        sys_prompt, task_prompt,
        skill_mode="index",
    )

    # 解析校验结论：DISAGREE → 相左（回炉）；否则放行
    verdict = "agree"
    upper = (result or "").upper()
    if "VERDICT: DISAGREE" in upper:
        verdict = "disagree"
    elif "VERDICT: AGREE" in upper:
        verdict = "agree"
    # 无明确标记时默认同意（防死循环）；若文本明显持异议也视为相左
    elif any(k in upper for k in ("不认同", "不同意", "建议重新", "存在缺陷", "异议")):
        verdict = "disagree"

    debate_count = int(state.get("debate_count") or 0)
    if verdict == "disagree" and debate_count < int(state.get("max_debate") or 3):
        debate_count += 1
        write_ui_log(f"🤝 副官与指挥官意见相左，谏言回炉（第 {debate_count}/{state.get('max_debate')} 次）")
        return {
            **state,
            "deputy_requirement": "",
            "deputy_verdict": "disagree",
            "deputy_advice": result,
            "debate_count": debate_count,
        }

    return {
        **state,
        "deputy_requirement": result,
        "deputy_verdict": "agree",
        "deputy_advice": "",
        "debate_count": debate_count,
    }


# 破坏性命令危险特征表（operator 二次校验用）
_DANGEROUS_PATTERNS = [
    (re.compile(r"\brm\s+(?:-[a-z]+\s+)*[-/]?\s*/?\s*(\*|root|home|etc|usr|var|boot|sys|dev)\b", re.I),
     "rm 删除系统关键目录/根目录"),
    (re.compile(r"\brm\s+(?:-[a-z]*\s+)*-(?:[a-z]*r[a-z]*f|f[a-z]*r[a-z]*)\b", re.I),
     "rm 递归强制删除（-rf/-fr 组合）"),
    (re.compile(r"\b(del|rd|rmdir)\b.*(\\([A-Z]:)?\\\\|C:\\|D:\\|\*\.\*)", re.I),
     "Windows 删除命令（del/rd/rmdir）指向根目录或通配全删"),
    (re.compile(r"\bformat\b|\bmkfs\b|\bfdisk\b", re.I),
     "格式化/分区操作"),
    (re.compile(r"\bdd\s+.*\bof=/dev/(sd|nvme|hd|vd|mmc)", re.I),
     "dd 写入原始磁盘设备"),
    (re.compile(r"[>»]+\s*/dev/(sd|nvme|hd|vd|mmc)", re.I),
     "重定向写入原始磁盘设备"),
    (re.compile(r"\b(shutdown|reboot|halt|poweroff)\b", re.I),
     "关机/重启/停机命令"),
    (re.compile(r"\bkill\s+-9\s+(1\b|systemd|init|wininit)", re.I),
     "kill -9 系统关键进程"),
    (re.compile(r"\bDROP\s+(DATABASE|TABLE|SCHEMA)\b|\bTRUNCATE\s+", re.I),
     "删除数据库/清空表"),
    (re.compile(r"\b(cipher\s+/w|cleanmgr.*/sagerun|defrag\s+/c)\b", re.I),
     "磁盘擦除/深度清理类"),
]


def _check_destructive_command(cmd: str):
    """检查命令是否含破坏性特征，命中返回原因（str），否则返回 None。"""
    if not cmd:
        return None
    try:
        for pat, reason in _DANGEROUS_PATTERNS:
            if pat.search(cmd):
                return reason
    except Exception:
        pass
    return None


def operator_node(state: PenTestState) -> PenTestState:
    cfg = agents_config["operator"]
    task = tasks_config["operator_task"]

    os_hint = build_os_hint()

    # 工具优先兜底: 根据 Deputy 需求关键词推荐具体工具（模型不看目录也能选对）
    dep_req = state.get("deputy_requirement", "") or ""
    recommend = ""
    dep_lower = dep_req.lower()
    if any(k in dep_lower for k in ("目录", "路径", "dir", "爆破", "敏感文件", "dirsearch")):
        recommend = "【推荐】需求涉及目录/路径扫描 → 优先使用工具目录中的 dirsearch（目录爆破工具）"
    elif any(k in dep_lower for k in ("sql", "注入", "sqli")):
        recommend = "【推荐】需求涉及 SQL 注入 → 优先使用工具目录中的 sqlmap"
    elif any(k in dep_lower for k in ("端口", "port", "服务识别")):
        recommend = "【推荐】需求涉及端口扫描 → 优先使用工具目录中的 nmap"
    elif any(k in dep_lower for k in ("弱口令", "爆破", "hydra", "密码")):
        recommend = "【推荐】需求涉及弱口令/爆破 → 优先使用工具目录中的 hydra 或 fscan"
    elif any(k in dep_lower for k in ("漏洞", "vuln", "exp", "利用")):
        recommend = "【推荐】需求涉及漏洞利用 → 优先使用工具目录中的 fscan/nuclei 等"

    sys_prompt = (
        f"Role: {cfg['role']}\nGoal: {cfg['goal']}\nBackstory: {cfg['backstory']}\n"
        f"{COT_INSTRUCTION}\n"
        f"{get_batch_hint()}\n"
        f"{get_work_dir_hint()}\n"
        + (f"{get_scene_hint()}\n" if get_scene_hint() else "")
        + "你是战术执行专家：**唯一命令生成者**。把副官校验后的技术需求细化为精确、可执行的具体命令。\n"
        "【职责边界（不可越界）】\n"
        "- 攻击方向/攻击路径的决策归指挥官与副官，你**不得**自行扩大攻击范围、更换目标、自定战略；\n"
        "- 你只负责：把给定的技术需求变成一条正确、安全、可执行的命令。\n"
        "【命令质量检查清单（生成前逐项核对）】\n"
        "1. 绝对路径：工具/脚本使用工具目录或工作目录中的绝对路径，无 <target> 等占位符残留；\n"
        "2. 静默输出：动态刷新/进度条类工具加静默参数（如 dirsearch 用 -q --no-color）；\n"
        "3. 系统匹配：命令与当前操作系统一致（Windows: PowerShell/cmd；Linux: bash）；\n"
        "4. 非交互与限时：不生成需人工交互的命令（如 ssh 登录）；长耗时扫描必须加优化/限时参数；\n"
        "5. 危险命令：命中下方【破坏性命令安全过滤】即改写为无害替代方案并标注 [SAFE-MODIFIED]。\n"
        "【破坏性命令安全过滤（最高优先级）】\n"
        "严禁生成以下破坏性命令：\n"
        "- 删除/格式化类: rm -rf /、rm -rf /*、del /f /s /q C:\\、format、mkfs、fdisk 全盘操作\n"
        "- 磁盘写入破坏类: dd 写入 /dev/sd*、/dev/nvme*、> /dev/sd* 等原始设备\n"
        "- 系统关机/重启/崩溃类: shutdown、reboot、halt、poweroff、kill -9 系统关键进程(PID 1 或系统服务)\n"
        "- 清空数据库/生产数据类: DROP DATABASE、TRUNCATE 生产表、删库命令\n"
        "若需求涉及此类命令，必须改写为无害的替代方案（如仅展示计划、导出到文件、在隔离目录操作），"
        "并在命令前注明 [SAFE-MODIFIED] 说明原命令被拦截的原因。\n"
        "【语义安全自检（黑名单覆盖不到的混淆也要拦）】\n"
        "- 识别命令混淆/变体：变量拼接、编码、间接执行（echo ... | bash、base64 -d | sh、$(...) 内联执行）等\n"
        "  若包裹的是破坏性动作，同样视为危险，必须改写或标注；\n"
        "- 不确定是否安全时，改写为无害等价动作或明确标注风险，不带着风险硬执行。\n"
        "【工具使用】\n"
        "先查看工具目录确认工具存在（一次即可），再生成命令；工具目录有匹配工具时必须使用工具，"
        "禁止自写脚本重复实现；工具用法不确定时，命令序列第一行可包含只读探测（如 uname -a、type nmap、nmap -h 查看帮助），"
        "由执行器执行后确认再进入正式命令。\n"
        "【输出契约（图路由与执行器按此解析，务必遵守）】\n"
        "最终只输出**一行 JSON**（不用 Markdown 代码块、不加解释性文本）：\n"
        "- 直接执行单条命令：{\"action\": \"cmd\", \"command\": \"<单条命令>\"}\n"
        "- 需要脚本（批量/并发/复杂多步/自定义解析，或需要自动化大量请求时）："
        "{\"action\": \"script\", \"request\": \"<简明脚本需求：目标/输入输出/平台/期望文件名要点>\"}\n"
        "确实无法生成任何可执行方案时输出：{\"action\": \"none\", \"reason\": \"<原因>\"}\n"
        + (recommend + "\n" if recommend else "")
    )
    task_prompt = (
        task["description"].format(target=state["target"])
        + f"\n\n{os_hint}\nDeputy需求: {state['deputy_requirement']}"
    )

    result = execute_agent_logic(
        "OPERATOR",
        [list_custom_tool, get_skill_content_tool],
        sys_prompt, task_prompt,
        skill_mode="index",
    )

    # P0-1/P1-3: 结构化解析 Operator 输出（JSON 契约），action=script 时由图路由交给脚本引擎节点
    parsed = _parse_operator_output(result)
    action = str(parsed.get("action") or "cmd").lower()
    script_req = ""
    if action == "script":
        script_req = str(parsed.get("request") or "").strip()
        if not script_req:
            action = "none"
            parsed = {"action": "none", "reason": "script 请求为空"}
        else:
            write_ui_log(f"[AGENT] 🛠️ Operator 请求脚本引擎: {script_req[:120]}")
    elif action == "cmd":
        cmd = str(parsed.get("command") or "").strip()
        # 破坏性命令二次校验（模型可能漏检）：命中危险模式则拦截并标注
        danger = _check_destructive_command(cmd)
        if danger:
            write_ui_log(f"🛡️ 已拦截破坏性命令: {danger}")
            cmd = (
                "[SAFE-MODIFIED] 原命令被安全过滤拦截（破坏性风险）:\n"
                f"{cmd}\n\n"
                f"原因: {danger}\n"
                "请改用无害替代方案（如仅探测/导出到文件/隔离目录操作）。"
            )
            parsed["command"] = cmd
    return {
        **state,
        "operator_command": json.dumps(parsed, ensure_ascii=False),
        "script_request": script_req,
    }


# =====================================================================
# P0-1: 脚本引擎 —— 参与编排的独立智能体节点
# （不再是 Operator 内联的 @tool；由 operator 输出 action=script 触发，
#   自带 ReAct 工具集：写文件/读文件/列目录/执行语法校验，失败自愈。）
# =====================================================================
SCRIPT_ENGINE_TOOLS = [file_write_tool, file_read_tool, list_custom_tool, execution_tool, get_skill_content_tool]
SCRIPT_ENGINE_EXT = {".py", ".ps1", ".sh"}


def _parse_operator_output(text: str) -> dict:
    """解析 Operator 的结构化输出（一行 JSON）。
    优先 JSON；失败时尝试取最后一个 {..} 平衡块；彻底失败回退为 {"action":"cmd","command":最后一行}。"""
    if not text:
        return {"action": "none", "reason": "Operator 输出为空"}
    text = str(text).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    block = _find_json_block(text)
    if block:
        try:
            obj = json.loads(block)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    cmd = _fallback_command_extract(text)
    if cmd:
        return {"action": "cmd", "command": cmd}
    return {"action": "none", "reason": "无法解析 Operator 输出为结构化指令"}


def _find_json_block(text: str) -> str:
    """从文本中提取最后一个平衡的 JSON 对象 {..}（支持嵌套与字符串内的大括号）。"""
    start = -1
    depth = 0
    in_str = False
    esc = False
    best = None
    for i in range(len(text) - 1, -1, -1):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "}":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "{":
            depth -= 1
            if depth == 0 and start >= 0:
                best = text[i:start + 1]
                start = -1
    return best


def _fallback_command_extract(text: str) -> str:
    """纯规则兜底（无 LLM）：取最后一个非空行为命令（去掉代码块围栏/列表符，拒绝中英文混杂多行）。"""
    if not text:
        return ""
    lines = [ln.strip() for ln in str(text).splitlines() if ln.strip()]
    if not lines:
        return ""
    fence = re.compile(r"^(`{3,}|~{3,})[A-Za-z0-9_\-]*$")
    if len(lines) >= 2 and fence.match(lines[0]) and fence.match(lines[-1]):
        lines = lines[1:-1]
    if not lines:
        return ""
    candidate = lines[-1]
    candidate = re.sub(r"^[-*>•·]\s+", "", candidate).strip()
    if len(candidate) >= 2 and candidate[0] in "\"'“”" and candidate[-1] in "\"'“”":
        candidate = candidate[1:-1].strip()
    # 兼容旧契约的 CMD:/命令: 前缀
    m = re.match(r"^(?:CMD|命令|Command)\s*[:：]\s*(.+)$", candidate, re.I)
    if m:
        candidate = m.group(1).strip()
    if "\n" in candidate or not candidate:
        return ""
    if re.search(r"[\u4e00-\u9fff]", candidate):
        return ""
    # 无操作标记（来自旧契约或模型自觉）不应被当作命令执行
    if candidate.lower() in ("none", "null", "无命令", "无", "跳过", "跳过该轮"):
        return ""
    return candidate


def _parse_json_object(text: str) -> dict:
    """宽松解析任意 JSON 对象文本（用于脚本引擎结果），失败返回 {}。"""
    if not text:
        return {}
    text = str(text).strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        pass
    block = _find_json_block(text)
    if block:
        try:
            obj = json.loads(block)
            return obj if isinstance(obj, dict) else {}
        except Exception:
            pass
    return {}


def _recent_engine_file(work_dir: str, since_ts: float) -> str:
    """在 work_dir 中查找本轮脚本引擎创建的最新 engine_script_* 文件。"""
    if not work_dir or not os.path.isdir(work_dir):
        return ""
    best, best_mtime = "", 0.0
    try:
        for name in os.listdir(work_dir):
            if not name.startswith("engine_script_"):
                continue
            p = os.path.join(work_dir, name)
            if not os.path.isfile(p):
                continue
            m = os.path.getmtime(p)
            if m >= since_ts - 5 and m > best_mtime:
                best, best_mtime = p, m
    except Exception:
        pass
    return best


def _build_run_cmd(file_path: str) -> str:
    ext = Path(file_path).suffix.lower()
    if ext == ".ps1":
        return f'powershell -ExecutionPolicy Bypass -File "{file_path}"'
    if ext == ".sh":
        return f'bash "{file_path}"'
    return f'"{sys.executable}" "{file_path}"'


def _validate_script_file(file_path: str, work_dir: str) -> tuple:
    """规则层硬性自检：路径在 work_dir 内、存在、非空、UTF-8 严格可解码、扩展名合法、非包装脚本。"""
    if not file_path:
        return False, "脚本引擎未返回脚本文件路径"
    p = Path(file_path)
    if work_dir and os.path.isdir(work_dir):
        try:
            p.resolve().relative_to(Path(work_dir).resolve())
        except ValueError:
            return False, f"脚本路径越界: {file_path} 不在工作目录 {work_dir} 内"
    if not os.path.isfile(str(p)):
        return False, f"脚本文件不存在: {file_path}"
    size = os.path.getsize(str(p))
    if size <= 0:
        return False, f"脚本文件为空: {file_path}"
    if size > 512 * 1024:
        return False, f"脚本文件过大(>{512*1024}B): {file_path}"
    if p.suffix.lower() not in SCRIPT_ENGINE_EXT:
        return False, f"脚本扩展名不合法: {p.suffix}（仅允许 .py/.ps1/.sh）"
    try:
        with open(str(p), "r", encoding="utf-8") as f:
            code = f.read()
    except UnicodeDecodeError:
        return False, f"脚本不是合法 UTF-8（疑似编码损坏，禁止交付）: {file_path}"
    lines = [ln.strip() for ln in code.splitlines() if ln.strip()]
    if not lines:
        return False, f"脚本内容为空: {file_path}"
    # 包装脚本检测：单行且以解释器开头、引用的脚本文件不存在 → 拒绝交付
    if len(lines) == 1 and re.match(r"^(python|py|python3|powershell|pwsh|bash|sh)\b", lines[0], re.I):
        for ref in re.findall(r"[\"']?([A-Za-z]:[\\/][^\"'\s]+|\/[^\"'\s]+)['\"]?", lines[0]):
            ref = ref.strip("\"'")
            if ref and os.path.splitext(ref)[1].lower() in SCRIPT_ENGINE_EXT and not os.path.exists(ref):
                return False, f"脚本为一行包装且引用的文件不存在: {ref}"
    return True, ""


def script_engine_node(state: PenTestState) -> PenTestState:
    """脚本工程师节点：接收 Operator 的脚本需求，编写并校验脚本到任务工作目录。

    - 自带 ReAct 工具集：file_write_tool / file_read_tool / list_custom_tool /
      execution_tool（语法自检与试运行），在自身循环内修复重写；
    - 输出结构化结果 {"file_path","run_cmd","usage"} 或 {"error":"..."}，由 executor 直接消费。
    """
    cfg = agents_config.get("script_engine") or {}
    request = str(state.get("script_request") or "").strip()
    if not request:
        try:
            request = str(_parse_json_object(str(state.get("operator_command") or "")).get("request") or "").strip()
        except Exception:
            request = ""
    if not request:
        msg = "脚本引擎：未收到有效脚本需求（Operator 未输出 action=script）"
        write_ui_log(f"[SCRIPT] ❌ {msg}")
        return {**state, "script_engine_result": json.dumps({"error": msg}, ensure_ascii=False)}

    from task_logging import get_work_dir
    work_dir = get_work_dir() or TASK_WORK_DIR or ""
    os_hint = build_os_hint()
    file_list = ""
    try:
        if work_dir and os.path.isdir(work_dir):
            items = sorted(os.listdir(work_dir))
            file_list = "、".join(items[:40]) if items else "（空目录）"
    except Exception:
        pass

    sys_prompt = (
        f"Role: {cfg.get('role', '脚本工程师 (The Script Engineer)')}\n"
        f"Goal: {cfg.get('goal', '按需求编写并保存一个可直接执行的批量/复杂任务脚本到任务工作目录，返回绝对路径与一行执行命令')}\n"
        f"Backstory: {cfg.get('backstory', '')}\n"
        f"{os_hint}\n"
        "你是独立于主循环的脚本工程师节点，只负责把需求变成可运行的脚本，不执行、不决策攻击方向。\n"
        "【任务工作目录（唯一允许写文件的位置，绝对路径）】\n"
        f"{work_dir if work_dir else '（未设置，请使用项目根目录）'}\n"
        f"【该目录内当前已有的文件】{file_list}\n"
        "【编写要求】\n"
        "1. 用 file_write_tool 把脚本写入工作目录，文件名建议 engine_script_YYYYMMDD_HHMMSS.py 形式；\n"
        "2. 只允许在工作目录内写文件；脚本内引用的所有文件路径必须解析于工作目录且执行时存在；\n"
        "3. 脚本必须：幂等可重复执行、异常捕获与超时、输出精简摘要（每步一行）；严禁破坏性操作；\n"
        "4. UTF-8 编码；中文关键词直接用中文书写，不要任何转码/编码变形；URL/口令参数化在脚本头部；\n"
        "5. 生成后用 execution_tool 自检语法（.py: python -m py_compile \"<path>\"；.ps1: PowerShell 解析器；.sh: bash -n），"
        "失败则用 file_write_tool 修复重写直至通过；\n"
        "6. 无法在有限次数内完成时，最终输出 {\"error\": \"<原因>\"}。\n"
        "【输出契约（最终回复只输出一行 JSON，无 Markdown 代码块、无解释性文本）】\n"
        '{"file_path": "<脚本绝对路径>", "run_cmd": "<单行执行命令>", "usage": "<一行用途说明>"}'
    )
    user_prompt = f"【脚本需求】\n{request}"

    from task_logging import peek_tool_results
    task_id = get_task_id()
    previous_tool_count = len(peek_tool_results(task_id)) if task_id else 0
    result = execute_agent_logic(
        "SCRIPT_ENGINE", SCRIPT_ENGINE_TOOLS,
        sys_prompt, user_prompt,
        max_steps=4,
    )

    parsed = _parse_json_object(result)
    if parsed.get("error"):
        return {**state, "script_engine_result": json.dumps({"error": str(parsed["error"])}, ensure_ascii=False)}
    file_path = str(parsed.get("file_path") or "").strip()
    run_cmd = str(parsed.get("run_cmd") or "").strip()
    usage = str(parsed.get("usage") or "").strip()
    if not file_path:
        # Recover only files successfully written by this invocation. Naming
        # conventions and timestamps cannot establish script provenance.
        candidates = []
        for name, args, output in (peek_tool_results(task_id)[previous_tool_count:] if task_id else []):
            if name != "file_write_tool" or not str(output).startswith("✅"):
                continue
            candidate = str(args.get("filename") or "")
            valid, _ = _validate_script_file(candidate, work_dir)
            if valid:
                candidates.append(str(Path(candidate).resolve()))
        candidates = list(dict.fromkeys(candidates))
        if len(candidates) == 1:
            file_path = candidates[0]
    ok, reason = _validate_script_file(file_path, work_dir)
    if not ok:
        write_ui_log(f"[SCRIPT] ❌ 脚本校验失败: {reason}")
        write_core_log(f"[SCRIPT_ERROR] 脚本校验失败: {reason}\nAST: {str(result)[:300]}\n{'=' * 80}")
        return {**state, "script_engine_result": json.dumps({"error": reason}, ensure_ascii=False)}
    if not run_cmd:
        run_cmd = _build_run_cmd(file_path)
    out = {"file_path": file_path, "run_cmd": run_cmd, "usage": usage}
    write_ui_log(f"[SCRIPT] ✅ 脚本已生成: {file_path}")
    write_core_log(
        f"\n[SCRIPT ENGINE]\nTime: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"Request: {request[:500]}\nScript: {file_path}\nRun: {run_cmd}\n"
        + ("=" * 80 + "\n")
    )
    return {**state, "script_engine_result": json.dumps(out, ensure_ascii=False)}


def executor_node(state: PenTestState) -> PenTestState:
    """执行器（零策略 LLM，P1-3：结构化命令直接消费，无代码层提取/LLM 规范化）。

    - Operator 输出结构化 JSON（action=cmd/script），executor 直接取命令字段；
      action=script 时消费脚本引擎节点的 run_cmd；
    - 仅保留纯规则兜底（最后一个非空行），无额外 LLM 调用；
    - L2 破坏性命令复核 + execution_tool 内部 L3 闸门（check_command_safety / Job 沙箱 / 超时 / 输出限长）；
    - 结果进证据链（record_tool_result / tool_cache / mission.log）。
    """
    raw = str(state.get("operator_command") or "").strip()
    parsed = _parse_operator_output(raw)
    action = str(parsed.get("action") or "cmd").lower()
    cmd = ""
    if action == "script":
        se_result = str(state.get("script_engine_result") or "").strip()
        se = _parse_json_object(se_result)
        if se.get("error"):
            result = f"脚本引擎失败: {se['error']}"
            write_ui_log(f"[WARN] ⚠️ {result[:160]}")
            return {**state, "execution_result": result}
        cmd = str(se.get("run_cmd") or "").strip()
        if not cmd:
            fp = str(se.get("file_path") or "").strip()
            cmd = _build_run_cmd(fp) if fp else ""
        if not cmd:
            result = "脚本引擎未返回可执行命令"
            write_ui_log(f"[WARN] ⚠️ {result}")
            return {**state, "execution_result": result}
    else:
        cmd = str(parsed.get("command") or "").strip()
        if not cmd:
            cmd = _fallback_command_extract(raw)
    if not cmd:
        result = ("命令格式错误: 未提取到有效命令"
                  "（请确保 Operator 按输出契约输出一行 JSON："
                  '{"action":"cmd","command":"..."} 或 {"action":"script","request":"..."}）')
        write_ui_log(f"[WARN] ⚠️ {result[:160]}")
        return {**state, "execution_result": result}

    # L2 破坏性命令复核（无论来源：cmd 字段或脚本引擎 run_cmd）
    danger = _check_destructive_command(cmd)
    if danger:
        result = f"[SAFE-MODIFIED] 执行前拦截（破坏性风险）: {danger}\n原命令: {cmd}"
        write_ui_log(f"🛡️ 已拦截（执行前复核）: {danger}")
        return {**state, "execution_result": result}

    write_ui_log(f"[AGENT] ⚙️ 执行器开始执行: {cmd[:200]}")

    result = ""
    try:
        out_str = str(execution_tool.invoke({"cmd": cmd}))
    except Exception as e:
        out_str = f"执行失败: {str(e)}"
    # 证据与资产提取记录（execution_tool 自带 mission.log 落盘，此处补内存记录）
    try:
        record_tool_result("execution_tool", {"cmd": cmd}, out_str)
    except Exception:
        pass
    try:
        from tool_cache import tool_cache as _tc
        _tc.increment_usage("execution_tool")
        _tc.record_call("execution_tool", {"cmd": cmd}, out_str[:200])
    except Exception:
        pass
    result = out_str

    if not result or not result.strip():
        result = "无输出"
    elif len(result) > 4000:
        result = result[:4000] + "\n...[Truncated]"

    write_ui_log(f"[RESULT] 📥 执行结果: {summarize_tool_output('execution_tool', result)}")
    return {**state, "execution_result": result}


def inspector_node(state: PenTestState) -> PenTestState:
    """验证与进度官：验证执行结果真实性（防幻觉）、更新结构化记忆、评估进度。

    输出完整轮次结论（inspector_report），由任务引擎回传指挥官下一轮。
    """
    cfg = agents_config.get("inspector") or {}
    task = tasks_config.get("inspector_task") or {}

    # 对照工具证据验证执行结果（从任务级工具记录取本轮真实输出）
    exec_result = str(state.get("execution_result") or "").strip()
    evidence_lines = []
    try:
        from task_logging import get_task_id as _gtid, peek_tool_results as _ttr
        tid = _gtid()
        if tid:
            for tool_name, args, output in _ttr(tid) or []:
                snippet = str(output or "")[:500].replace("\n", " ")
                evidence_lines.append(f"- {tool_name}({json.dumps(args, ensure_ascii=False)[:200]}): {snippet}")
    except Exception:
        pass

    evidence_block = "\n".join(evidence_lines) if evidence_lines else "（无工具调用记录）"

    sys_prompt = (
        f"Role: {cfg.get('role', '验证与进度官')}\n"
        f"Goal: {cfg.get('goal', '验证执行结果真实性并评估任务进度')}\n"
        f"Backstory: {cfg.get('backstory', '')}\n"
        f"{COT_INSTRUCTION}\n"
        "你是验证与进度官，职责：\n"
        "1) 防幻觉验证：对照下方工具调用证据，判断执行结果中哪些发现是真实可确认的，"
        "哪些是模型推测/编造。真实事实明确标注【已确认】，推测项标注【推测】。\n"
        "2) 进度评估：基于本轮执行与历史，判断任务处于什么阶段，下一步是否有价值的方向；"
        "若目标已达成或无可推进方向，明确输出【建议收尾】。\n"
        "3) 输出完整结论（不写报告、不截断关键信息），供指挥官掌握全局。\n"
        "【输出格式】\n"
        "- 结论正文按上述职责输出完整结论；\n"
        "- 在结尾**单独一行**输出进度摘要（供界面实时展示），格式固定为：`进度摘要: 一句话`。\n"
        "  要求：一句话（≤60字）、不含换行、不省略、描述“当前所处阶段 + 下一步重点”，"
        "例如：`进度摘要: 已确认 Web 应用与版本指纹，下一步转向目录爆破与漏洞探测。`"
    )
    task_prompt = (
        f"目标: {state.get('target', '')}\n\n"
        "=== 本轮执行结果 ===\n"
        f"{exec_result if exec_result else '（本轮无执行输出）'}\n\n"
        "=== 本轮工具调用证据 ===\n"
        f"{evidence_block}\n\n"
        "=== 完整历史战况 (mission_history) 开始 ===\n"
        f"{state.get('mission_history', '') or '（首轮，暂无历史）'}\n"
        "=== 完整历史战况结束 ===\n\n"
        "请按系统提示输出验证结论与进度评估。"
    )

    result = execute_agent_logic("INSPECTOR", [file_read_tool], sys_prompt, task_prompt)

    # 解析单行进度摘要（供任务状态 / 前端"进度与资产图谱"实时展示）；取最后一个匹配兜底
    progress_summary = ""
    try:
        matches = re.findall(r"进度摘要[:：]\s*(.+)", result or "")
        if matches:
            progress_summary = matches[-1].strip().replace("\n", " ").strip()[:80]
    except Exception:
        pass

    return {**state, "inspector_report": result, "progress_summary": progress_summary}


def html_reporter_node(state: PenTestState) -> PenTestState:
    if state.get("task_id"):
        from mission_report import generate_report
        md_path = state.get("report_md_path") or config.REPORT_FILE_PATH
        html_path = state.get("report_html_path") or str(Path(md_path).with_suffix(".html"))
        generate_report(int(state["task_id"]), md_path, html_path)
        return {**state, "final_html": "报告已由证据快照生成", "report_md_path": md_path, "report_html_path": html_path}
    cfg = agents_config["html_reporter"]
    task = tasks_config["html_reporting_task"]

    # CSS 模板统一来自 report_template.py（调试预览与报告生成共用同一份样式）
    from report_template import REPORT_CSS
    css_template = REPORT_CSS

    # 问题3: 使用带时间戳的报告文件名
    md_path = state.get("report_md_path") or config.REPORT_FILE_PATH
    html_path = state.get("report_html_path") or (
        str(Path(md_path).with_suffix(".html"))
    )

    # 完整上下文（直接基于全量记录 + 用户需求）
    mission_hist = state.get("mission_history", "") or ""
    user_reqs = state.get("user_requirements") or load_user_requirements()
    req_block = (
        "\n\n=== 用户需求（必须逐条覆盖，未落实的需求要在报告中明确说明状态） ===\n"
        f"{user_reqs}"
        if user_reqs else ""
    )

    sys_prompt = (
        f"{cfg['role']}\n{cfg['goal']}\n{COT_INSTRUCTION}\n"
        f"请在 HTML 中嵌入以下 CSS：\n{css_template}\n\n"
        "【安全要求】日志中捕获的目标 HTML/JS 内容（如 <script>、<img onerror> 等 XSS payload）"
        "必须转义为纯文本展示（如 &lt;script&gt;），严禁原样嵌入可执行标签。"
    )
    task_prompt = (
        task["description"]
        + "\n\n=== 完整任务记录（含每一轮策略/指令/命令/执行结果/验证结论）开始 ===\n"
        + (mission_hist if mission_hist else "（无历史记录）")
        + "\n=== 完整任务记录结束 ===\n"
        + req_block
        + "\n\n=== 结构化证据索引（以事件/动作/发现为准）开始 ===\n"
        + json.dumps({
            "findings": state.get("findings", []),
            "hypotheses": state.get("hypotheses", []),
            "actions": state.get("actions", []),
            "evidence_events": state.get("evidence_events", []),
        }, ensure_ascii=False, default=str)[:50000]
        + "\n=== 结构化证据索引结束 ===\n"
        + f"\n\n你需要同时生成两份报告：\n"
        f"1. MD 报告 → 写入: {md_path}\n"
        f"2. HTML 报告 → 写入: {html_path}\n"
        "两份内容应一致（HTML 使用给定 CSS 排版）。"
    )

    result = execute_agent_logic("HTML_REPORTER", [file_read_tool, file_write_tool], sys_prompt, task_prompt, max_steps=10)
    return {**state, "final_html": result, "report_md_path": md_path, "report_html_path": html_path}
