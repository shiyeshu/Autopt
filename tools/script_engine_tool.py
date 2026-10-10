# tools/script_engine_tool.py - 脚本工程师工具
# 独立于任务循环的脚本编写能力：由 Operator 在 ReAct 中按需调用，
# 面向批量/复杂/多步任务（高频请求、并发遍历、容错逻辑等）。
# 只负责"写脚本并保存到任务工作目录"，不执行；执行由 execution 命令承担。
import os
import re
import sys
import time
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from pydantic import BaseModel, Field

THIS_FILE = Path(__file__).resolve()
PROJECT_ROOT = THIS_FILE.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


class ScriptEngineInput(BaseModel):
    request: str = Field(
        ...,
        description="简明脚本需求：目标、输入输出格式、运行平台（win/linux）、期望文件名。只写要点，不要粘贴大段日志/上下文（超长会自动截断为要点）。",
    )


MAX_REQUEST = 2500  # request 上限（字）：防 operator 把整段任务分析塞进来、拖慢生成
MAX_CODE = 4000     # 脚本上限（字符）：防单次脚本过大


@tool(args_schema=ScriptEngineInput)
def script_engine_tool(request: str) -> str:
    """脚本工程师：按需求编写并保存一个可执行的批处理脚本（Python/Shell/PowerShell）到任务工作目录。

    编排式用法（供调用方参考）：
    - request 只需简明要点（目标/输入输出/平台/文件名），不要粘贴完整日志或大段上下文；
    - 生成期间会在任务台输出进度（接收→生成→保存）；
    - 返回脚本绝对路径 + 用途 + 一行执行命令，下游用 execution 命令运行。
    """
    import agents as _ag
    from task_logging import get_work_dir

    request = str(request or "").strip()
    _ag.write_ui_log(f"[SCRIPT] 🛠️ 脚本工程师接收需求（{len(request)} 字），正在等待生成…")
    if len(request) > MAX_REQUEST:
        request = request[:MAX_REQUEST] + f"\n…（超长已截断，仅保留前 {MAX_REQUEST} 字要点）"
        _ag.write_ui_log(f"[SCRIPT] ⚠️ request 超长，已截断为前 {MAX_REQUEST} 字要点")

    work_dir = get_work_dir() or getattr(_ag, "TASK_WORK_DIR", "") or str(os.getcwd())
    os.makedirs(work_dir, exist_ok=True)

    try:
        llm = _ag.create_llm("SCRIPT_ENGINE", temperature=0.1)
    except Exception as e:
        msg = f"脚本引擎不可用: {str(e)[:120]}"
        _ag.write_ui_log(f"[SCRIPT] ❌ {msg}")
        return msg

    sys_prompt = (
        "你是脚本工程师（独立于任务循环，由 Operator 按需调用）。你只负责编写脚本，不执行、不决策攻击方向。\n"
        "要求：\n"
        "1. 语言按运行平台匹配：Windows 优先 PowerShell 或 Python 跨平台脚本；Linux 用 bash 或 Python；\n"
        "2. 脚本必须：使用绝对路径、默认幂等可重复执行、异常捕获与超时、输出精简摘要（每步一行）；\n"
        "3. 严禁包含破坏性操作（删除/格式化/写入系统关键路径/原始磁盘）；仅允许在任务工作目录内写临时文件；\n"
        "4. URL/IP/口令等参数化定义在脚本头部，便于复用与修改；\n"
        "5. 并发/批量请求时加适当的频率控制与失败重试，避免打崩目标或自身资源耗尽；\n"
        "6. 优先给出精炼实现（<350 行），避免过度设计。\n"
        "输出格式（严格，三部分）：\n"
        "【脚本用途】一行说明\n"
        "【脚本内容】完整代码块（```python 或 ```powershell/```bash）\n"
        "【执行命令】一行（执行该脚本的命令，含绝对路径）"
    )
    _ag.write_ui_log("[SCRIPT] ⏳ 正在生成脚本…")
    try:
        resp = llm.invoke(
            [SystemMessage(content=sys_prompt), HumanMessage(content=f"脚本需求：\n{request}")]
        )
        text = str(getattr(resp, "content", "") or "").strip()
    except Exception as e:
        msg = f"脚本生成失败: {str(e)[:160]}"
        _ag.write_ui_log(f"[SCRIPT] ❌ {msg}")
        return msg
    if not text:
        _ag.write_ui_log("[SCRIPT] ❌ 脚本生成失败: LLM 返回为空")
        return "脚本生成失败: LLM 返回为空"

    # 提取代码块（最后一个代码块为准，防解释性文本混入）
    fences = re.findall(r"```([a-zA-Z]*)\n(.*?)```", text, re.S)
    if fences:
        lang_tag, code = fences[-1]
        code = code.strip()
    else:
        lang_tag, code = "", text

    lang = "py"
    tag_lower = (lang_tag or "").lower()
    if tag_lower in ("powershell", "ps1", "cmd", "dos", "bat"):
        lang = "ps1"
    elif tag_lower in ("bash", "sh", "shell", "zsh"):
        lang = "sh"
    elif tag_lower in ("py", "python"):
        lang = "py"
    else:
        # 未标注语言时按平台推断
        lang = "ps1" if os.name == "nt" else "sh"

    if len(code) > MAX_CODE:
        code = code[:MAX_CODE] + f"\n# …（脚本过长已截断至 {MAX_CODE} 字符）"
        _ag.write_ui_log(f"[SCRIPT] ⚠️ 脚本超长，已截断至 {MAX_CODE} 字符")

    ts = time.strftime("%Y%m%d_%H%M%S")
    fname = f"engine_script_{ts}.{lang}"
    fpath = str(Path(work_dir) / fname)
    try:
        with open(fpath, "w", encoding="utf-8") as f:
            f.write(code)
    except Exception as e:
        msg = f"脚本保存失败: {str(e)[:160]}"
        _ag.write_ui_log(f"[SCRIPT] ❌ {msg}")
        return msg

    run_cmd = (
        f'powershell -ExecutionPolicy Bypass -File "{fpath}"'
        if lang == "ps1"
        else (f"bash {fpath}" if lang == "sh" else f'python "{fpath}"')
    )
    usage = ""
    m = re.search(r"【脚本用途】\s*(.+)", text)
    if m:
        usage = m.group(1).strip()
    brief = (
        f"脚本已生成（脚本工程师）: {fpath}（{len(code)} 字符）"
        + (f"\n用途: {usage}" if usage else "")
        + f"\n执行命令: {run_cmd}"
    )
    _ag.write_ui_log(f"[SCRIPT] ✅ 脚本已保存: {fpath}（{len(code)} 字符）")
    return brief