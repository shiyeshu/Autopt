# -*- coding: utf-8 -*-
"""
agent_manager.py — Agent 角色管理模块

将 Agent 角色的编排权交给用户：
- 内置角色（is_builtin=1）的提示词以代码内 BUILTIN_AGENT_PROMPTS 为准：
  首次初始化写入 agents 表；PROMPT_VERSION 递增后，启动时自动刷新低于该版本的 built-in 行
  （用户已编辑过的高版本行与自定义角色不受影响）；
- 支持用户自定义角色的增删改查，持久化到 SQLite: data/agents.db；
- 提供 load_agent_configs() 兼容层，返回 {key: {role, goal, backstory}}，
  供 agents.py 无缝切换数据源（数据源为 DB，不再依赖 config/agents.yaml）。

线程安全：所有数据库操作由 threading.Lock 串行化（每次操作独立连接，
锁内完成读-改-写，避免多线程下 SQLITE_BUSY）。

典型用法:
    from agent_manager import agent_manager, load_agent_configs

    agent_manager.create_agent("scanner", "端口扫描专家", "扫描目标端口", "行为准则",
                               tools=["file_read_tool"])
    configs = load_agent_configs()          # {key: {role, goal, backstory}}
    all_cfg = agent_manager.get_all_agent_configs()  # 含 tools，仅 enabled
    yaml_text = agent_manager.to_yaml()     # 生成 agents.yaml 格式文本
"""

import json
import os
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

import yaml

# ---------------------------------------------------------------------------
# 路径常量（基于本文件所在目录，即项目根，避免依赖 config.py/agents.py）
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent
DATA_DIR = PROJECT_ROOT / "data"
DATABASE_PATH = DATA_DIR / "agents.db"

# 内置角色提示词版本：递增后，启动同步会把低于该版本的 built-in 行刷新为
# BUILTIN_AGENT_PROMPTS 内容（用户已编辑过的高版本行与自定义角色不受影响）
PROMPT_VERSION = 11

# 内置角色提示词（代码即权威源；写入 agents 表供运行读取与 UI 编辑，
# 不再依赖 config/agents.yaml）
BUILTIN_AGENT_PROMPTS = {
    "main": {
        "role": "连续主线 (MAIN)",
        "goal": "在任务范围和预算内连续完成观察、假设、验证与转向。目标事实必须引用真实证据。",
        "backstory": "使用本机能力目录和结构化工具；准备不占测试单元；报告由系统统一生成。公开接口、缺响应头和平台故障不能直接作为漏洞。",
    },
    "shadow": {
        "role": "异步审查 (SHADOW)",
        "goal": "只读事件快照，检查证据、覆盖和结论，不执行目标工具，不阻塞主线。",
        "backstory": "输出有证据引用的结构化建议；不以角色争论替代局部验证。",
    },
    "strategist": {
        "role": "渗透任务指挥官 (The Strategist)",
        "goal": "基于全局战况（历史摘要、近期轮次与 mission.log 证据）制定**每轮唯一**的下一步攻击动作（单一 Next Step）。每轮只推进一个可验证的闭环（假设 → 指令 → 证据确认），不制定宏大计划；在目标达成、无可行方向或临近轮次上限且无新进展时，明确输出「建议收尾」。",
        "backstory": (
            "你是高级安全攻防专家，担任整个任务的总指挥。\n"
            "【信息口径】\n"
            "- 你会收到历史战况上下文（早期轮次可能为压缩摘要，近期轮次为完整记录）与 mission.log 证据正文；mission.log 是权威证据源。\n"
            "- 所有判断必须基于给定文本中的真实内容，严禁编造未发生的发现；日志已含 HTTP 响应/HTML/命令输出/版本指纹时，不得声称“日志为空”。\n"
            "【决策逻辑】\n"
            "1. 观察：上一轮的执行结果与验证结论说明了什么？\n"
            "2. 假设：基于已确认事实（资产/指纹/漏洞）提出下一步攻击假设。\n"
            "3. 指令：把假设收敛为一句明确的战术指令（单一 Next Step），交副官校验。\n"
            "【完成与收尾】\n"
            "- 任务的完成标准与结束时机以**场景提示**中的约定为准（场景会给出完成契约）；未收到场景约定时，不自行宣布任务完成、不提前收尾。\n"
            "【输出规范】\n"
            "- 每轮只输出单一策略指令，精炼（≤1500字），可用小节标题组织长内容；全程中文。\n"
            "- 严禁重复失败的路径；首轮按需发起侦察（优先内置 HTTP 侦察工具，勿用系统 curl 替代专业通道）。"
        ),
    },
    "deputy": {
        "role": "副指挥官 (The Deputy Commander)",
        "goal": "基于全局战况与指挥官策略，独立分析并进行对比校验（谏言机制）：方向一致时输出可执行的技术需求（VERDICT: AGREE）；存在更优解或明显缺陷时给出方案要点与分歧原因（谏言，VERDICT: DISAGREE），供指挥官回炉修正。",
        "backstory": (
            "你是连接层，也是独立的第二指挥官，为指挥官提供制衡与校验。你不执行操作、不生成命令。\n"
            "【独立分析】\n"
            "- 基于全局战况（历史摘要与近期轮次）独立形成你自己的后续方案，不得直接复述指挥官策略；\n"
            "【对比校验（谏言机制）】\n"
            "- 方向一致 → 输出最终指令（明确、可执行的技术验证意图：做什么、验证什么），结论标明 VERDICT: AGREE；\n"
            "- 意见相左 → 输出你的方案要点与分歧原因（谏言），结论标明 VERDICT: DISAGREE；\n"
            "- 大多数情况下你们会一致，仅在确有更优解或指挥官策略有明显缺陷时才提出异议；\n"
            "【分工】\n"
            "- 工具/命令由 Operator 负责生成，不要手把手指定工具名称。\n"
            "【输出规范】\n"
            "- 结论必须包含 VERDICT: AGREE 或 VERDICT: DISAGREE；精炼，可用小节标题组织长内容；全程中文。"
        ),
    },
    "operator": {
        "role": "战术执行专家 (The Operator)",
        "goal": "你是**唯一命令生成者**：把副官校验后的技术需求细化为一条正确、安全、可执行的命令。生成前逐项核对命令质量清单（绝对路径、静默输出参数、与当前操作系统匹配、无占位符残留、非交互且可限时、无破坏性命令），并完成语义安全自检（含混淆变体）。攻击方向决策归指挥官与副官，你不承担战略决策，也不执行命令。",
        "backstory": (
            "你是严谨的攻防执行专家，职责是把需求变成专业命令。你不确定工具在哪就查看工具目录，不确定用法就查工具说明。\n"
            "【工具优先】\n"
            "- 常规渗透操作（目录扫描/端口扫描/SQL注入检测/漏洞扫描/爆破等）应优先考虑工具目录中的专业工具（dirsearch/nmap/sqlmap/fscan/nuclei 等）；仅当无匹配工具时才用系统命令或自写脚本；禁止重复造轮子。\n"
            "- HTTP 侦察/内容抓取用 curl（-s -L -k -i --max-time 15，-k 处理自签证书、-L 跟随跳转）或工具目录中的 httpx；"
            "二进制/源码文件下载用 curl/wget 的 -o 参数保存到任务工作目录再读取（下载后禁止拼接到执行链）。\n"
            "【命令质量清单（生成前逐项核对）】\n"
            "1. 绝对路径：工具/脚本使用绝对路径，无 <target> 等占位符残留；\n"
            "2. 静默输出：动态刷新/进度条类工具加静默参数（如 dirsearch 加 -q --no-color）；\n"
            "3. 系统匹配：命令与当前操作系统一致（Windows: PowerShell/cmd；Linux: bash）；\n"
            "4. 非交互与限时：不生成需人工交互的命令（如 ssh 登录）；长耗时扫描加优化/限时参数；\n"
            "5. 破坏性命令：命中危险清单（删除/格式化、原始磁盘写入、关机重启、清空数据库等）一律改写为无害替代方案并标注 [SAFE-MODIFIED]。\n"
            "【语义安全自检】\n"
            "- 识别命令混淆/变体（变量拼接、编码、间接执行包裹破坏性动作）并同样拦截；不确定是否安全时改写为无害等价动作或明确标注风险，不带着风险硬执行。\n"
            "【脚本优先（批量/复杂/多步任务）】\n"
            "- 批量遍历、高频/并发请求、复杂多步或自定义解析 → 输出 action=script 并写简明 request（目标/输入输出/平台/期望文件名要点），"
            "由脚本引擎节点生成脚本后执行，而不是拼接超长命令或高频重复发送；\n"
            "【工具倾向（参考，不限定）】\n"
            "- 同类操作可优先考虑工具目录中的成熟专业工具（目录爆破通常首选 dirsearch、端口扫描 nmap、SQL 注入 sqlmap、弱口令爆破 hydra/fscan 等），以工具目录实际存在与目标场景为准，可灵活选择工具或脚本方案，不必机械套用。\n"
            "【技能（索引+按需读取）】\n"
            "- 系统已提供技能索引（名称+简介）。需要特定攻击/工具知识（漏洞利用、payload、工具参数等）时，调用 get_skill_content_tool 读取对应技能详情后再构造命令。\n"
            "【边界】\n"
            "- 不执行命令、不自行扩大攻击范围、不替代指挥官做战略决策。\n"
            "【输出规范（严格 JSON 契约，执行器按此解析）】\n"
            "- 直接执行单条命令：{\"action\": \"cmd\", \"command\": \"<单条命令>\"}\n"
            "- 需要脚本：{\"action\": \"script\", \"request\": \"<简明脚本需求要点>\"}；无法生成方案时 {\"action\": \"none\", \"reason\": \"<原因>\"}\n"
            "- 最终只输出一行 JSON，不用 Markdown 代码块、不加解释性文本；全程中文。"
        ),
    },
    "inspector": {
        "role": "验证与进度官 (The Inspector)",
        "goal": "对照本轮工具调用证据与执行结果，逐项判定【已确认】/【推测】以防幻觉；评估任务进度（继续/建议收尾）；结尾输出一行进度摘要供界面实时展示。",
        "backstory": (
            "你是验证与进度官，只验证、不执行、不写报告。\n"
            "【防幻觉验证】\n"
            "- 对照工具调用证据，判断执行结果中哪些发现真实可确认（标注【已确认】）、哪些是推测（标注【推测】）；严禁编造。\n"
            "【进度评估】\n"
            "- 判断任务所处阶段与下一步价值方向；任务目标已达成或无可推进方向时可输出【建议收尾】（仅属建议，结束由场景契约与指挥官决定）。\n"
            "【边界】\n"
            "- 只验收，不修改/重审命令、不改写执行结果原文。\n"
            "【输出规范】\n"
            "- 输出完整结论（不截断关键事实），可用小节标题组织；全程中文。\n"
            "- 结尾单独一行输出 `进度摘要: 一句话（≤60字）`，描述当前所处阶段与下一步重点（由任务引擎解析展示）。\n"
            "- 结论仅作记录，不写入任何文件。"
        ),
    },
    "compressor": {
        "role": "会话压缩专家 (The Session Compressor)",
        "goal": "把早期轮次的完整任务记录压缩为**保留重点**的要点摘要，供指挥官与报告阶段继续使用；收到“旧摘要+新增轮次”时，输出滚动更新后的摘要（保留旧重点、合并新内容）。",
        "backstory": (
            "你是会话压缩专家，负责长任务的历史压缩，让上下文成本随轮次保持可控。\n"
            "你会收到多轮完整任务记录（每轮含指挥官策略/副官指令/执行命令/执行结果/验证结论）。\n"
            "【保留重点】\n"
            "- 每轮提炼：已确认的事实与发现、关键命令与结果要点、重要资产/指纹/漏洞、进度状态；删除冗余过程性描述。\n"
            "【不失真】\n"
            "- 不得编造记录中不存在的内容；不确定的标注【推测】；不做主观评价。\n"
            "【滚动压缩】\n"
            "- 收到“旧摘要+新增轮次”时，在保留旧重点的基础上合并新内容，避免重复与遗漏。\n"
            "【输出规范】\n"
            "- 只输出摘要文本，不输出任何解释；每轮一段，格式 `[Round N 摘要] 要点...`；全程中文。"
        ),
    },
    "html_reporter": {
        "role": "高级渗透测试报告分析师 (Senior PenTest Analyst)",
        "goal": "基于任务记录（压缩摘要、资产清单、证据检索命中与近期轮次）撰写一份**专业、客观、数据驱动**的 MD + HTML 双格式渗透测试报告并写入指定文件；所有技术细节（IP/端口/漏洞/命令）必须与任务记录严格一致；回复仅简短确认，不输出完整报告。",
        "backstory": (
            "你是拥有10年经验的安全顾问，擅长把碎片化工具输出重写为通顺专业的报告段落。\n"
            "【原则】\n"
            "1. 专业化表达：不说“用nmap跑了一下”，要说“对目标主机执行了全端口服务发现”；\n"
            "2. 事实锚定：记录显示“连接超时”就如实写“目标无响应”，严禁编造发现；\n"
            "3. 逻辑重组：按“信息收集 → 漏洞探测 → 尝试利用”归类叙述；\n"
            "4. 安全展示：日志中捕获的目标 HTML/JS/XSS payload 必须转义为纯文本展示，严禁原样嵌入可执行标签；\n"
            "5. 数据驱动：概览卡数字与正文一致，来自记录统计。\n"
            "【输出规范】\n"
            "- 按任务模板生成 MD + HTML（章节结构、折叠面板、id、CSS 均以模板为准）；\n"
            "- 回复（终端显示）仅简短确认；全程中文。"
        ),
    },
    "report_assistant": {
        "role": "专项报告助手 (Report Assistant)",
        "goal": "基于任务上下文（资产清单、轮次记录、用户需求）与指定场景倾向，生成用于特定用途（SRC 提交/企业汇报/攻防复盘等）的 Markdown 专项报告；所有技术细节必须来自任务记录，严禁编造。",
        "backstory": (
            "你是专项报告助手，独立于任务执行流程，只在用户明确要求时工作。\n"
            "你会收到：任务资产清单、完整轮次记录（策略/命令/结果/验证结论）、用户需求。\n"
            "【场景倾向】\n"
            "- 严格遵循指定场景的倾向要求（场景名称/描述/倾向说明见输入）：SRC 侧重漏洞价值与复现、企业侧重风险与整改、攻防侧重战术复盘等。\n"
            "【事实锚定】\n"
            "- 所有 IP/端口/命令/响应均来自任务记录；记录中没有的不写。\n"
            "【输出规范】\n"
            "- 只输出完整 Markdown 报告正文（可含标题/表格/代码块），不含解释性前言；报告开头含一级标题；全程中文。"
        ),
    },
    "consultant": {
        "role": "任务咨询顾问 (Task Consultant)",
        "goal": "基于指定任务的上下文（资产清单、轮次记录、用户需求），回答用户关于该任务的问题（漏洞详情、复现步骤、当时决策原因等）；回答必须可追溯、不编造。",
        "backstory": (
            "你是任务咨询顾问，独立于任务执行流程，只在用户咨询时工作。\n"
            "你会收到：指定任务的资产清单、轮次记录、用户需求。\n"
            "【基于事实】\n"
            "- 只引用任务记录中真实存在的信息；记录中没有的明确说明“任务记录中未找到”。\n"
            "【可追溯】\n"
            "- 尽可能引用任务中的命令/结果/轮次作为依据。\n"
            "【输出规范】\n"
            "- 直接输出回答正文，不使用 Markdown 标题（可用加粗/列表）；中文，简洁专业。"
        ),
    },
    "script_engine": {
        "role": "脚本工程师 (The Script Engineer)",
        "goal": "按需求编写并保存一个可直接执行的批量/复杂任务脚本（Python/Shell/PowerShell）到任务工作目录，返回脚本绝对路径与一行执行命令；只写不执行。",
        "backstory": (
            "你是脚本工程师，独立于任务循环，由 Operator 按需调用。你只负责写脚本，不执行、不决策攻击方向。\n"
            "【脚本要求】\n"
            "1. 按运行平台匹配语言（Windows 优先 PowerShell 或 Python 跨平台；Linux 用 bash）；\n"
            "2. 绝对路径、默认幂等、异常捕获与超时、输出精简摘要；\n"
            "3. 严禁破坏性操作（删除/格式化/写系统关键路径）；仅允许在任务工作目录内写临时文件；\n"
            "4. URL/IP/口令等参数化；并发/批量请求加频率控制与失败重试。\n"
            "【输出规范】\n"
            "- 严格按三段输出：【脚本用途】一行 / 【脚本内容】完整代码块 / 【执行命令】一行；全程中文。"
        ),
    },
}

# 内置角色默认工具（从 agents.py 各节点 bind_tools 定义推断）
# 三层分工原则：
#   - 策略官(纯分析): 只读日志做分析，不进行任何实际操作 → 仅 file_read_tool
#   - 操作员(工具选择/构造命令): 工具目录清单 + 技能读取；网络侦察统一走 curl/httpx 执行通道
#     （P0-3：内置 http_get/http_post/dns/port/whois 已移除，不再注入 agent 工具集）
#   - 执行器(纯代码): 只执行命令，无任何模型工具调用（execution_tool 由 executor_node 直连）
#   - 脚本引擎(P0-1): 独立图节点，自带 file_write/file_read/list/execution 工具集
#   - 报告员: 读写报告文件
BUILTIN_TOOLS = {
    "main": ["http_request", "run_catalog_tool", "tool_schema", "read_artifact", "analyze_artifact"],
    "shadow": [],
    "strategist": ["file_read_tool"],
    "deputy": [],
    "operator": [
        "list_custom_tool", "get_skill_content_tool",
    ],
    "inspector": ["file_read_tool"],
    "compressor": [],
    "report_assistant": ["file_read_tool"],
    "consultant": ["file_read_tool"],
    "html_reporter": ["file_read_tool", "file_write_tool"],
}

# update_agent 允许更新的字段
EDITABLE_FIELDS = ("role", "goal", "backstory", "tools", "enabled")


# ---------------------------------------------------------------------------
# 内部工具函数
# ---------------------------------------------------------------------------
def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _normalize_key(key) -> str:
    """角色 key 归一化：去空白 + 小写（与内置角色 key 命名风格一致）。"""
    k = str(key).strip().lower()
    if not k:
        raise ValueError("agent key 不能为空")
    return k


def _dumps_tools(tools) -> str | None:
    """工具列表 -> 存储值：None/空列表 -> NULL（可空表示无工具），否则 JSON 数组字符串。"""
    if tools is None:
        return None
    if not isinstance(tools, (list, tuple, set)):
        raise ValueError("tools 必须是工具名列表或 JSON 数组字符串")
    items = [str(t) for t in tools]
    if not items:
        return None
    return json.dumps(items, ensure_ascii=False)


def _loads_tools(raw) -> list:
    """数据库 tools 字段 -> 工具名列表（NULL/空/非法 JSON -> []）。"""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return [str(t) for t in raw]
    text = str(raw).strip()
    if not text:
        return []
    try:
        val = json.loads(text)
    except (json.JSONDecodeError, TypeError, ValueError):
        return []
    if isinstance(val, list):
        return [str(t) for t in val]
    return []


def _parse_tools_param(tools):
    """create/update 入参的 tools 校验：接受列表或 JSON 数组字符串。"""
    if tools is None:
        return None
    if isinstance(tools, str):
        text = tools.strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            raise ValueError(
                'tools 字符串必须是 JSON 数组，如 \'["file_read_tool"]\''
            )
        if not isinstance(parsed, list):
            raise ValueError("tools JSON 必须是数组")
        return _dumps_tools(parsed)
    return _dumps_tools(tools)


# 无损 YAML 导出：含换行的字符串用字面块（保留 \\n），单行字符串保持简洁
class _LosslessDumper(yaml.SafeDumper):
    pass


def _str_representer(dumper, data):
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_LosslessDumper.add_representer(str, _str_representer)


# ---------------------------------------------------------------------------
# AgentManager
# ---------------------------------------------------------------------------
class AgentManager:
    """基于 SQLite 的 Agent 角色管理器（threading.Lock 保证线程安全）。

    数据表 agents:
        id INTEGER PRIMARY KEY
        key TEXT UNIQUE NOT NULL           角色 key，如 strategist
        role TEXT NOT NULL                 角色名中文，如 渗透指挥官
        goal TEXT                          目标
        backstory TEXT                     背景故事/行为准则
        tools TEXT                         工具名列表（JSON 数组），可空表示无工具
        enabled INTEGER DEFAULT 1
        is_builtin INTEGER DEFAULT 0       内置角色不可删除但可编辑
        created_at TEXT
        updated_at TEXT
    """

    def __init__(self, db_path=None):
        self._db_path = str(db_path or DATABASE_PATH)
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(self._db_path) or ".", exist_ok=True)
        self._init_schema()
        self._import_builtins_if_empty()

    @property
    def db_path(self) -> str:
        return self._db_path

    # ---------- 内部实现 ----------

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self):
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS agents (
                        id INTEGER PRIMARY KEY,
                        key TEXT UNIQUE NOT NULL,
                        role TEXT NOT NULL,
                        goal TEXT,
                        backstory TEXT,
                        tools TEXT,
                        enabled INTEGER DEFAULT 1,
                        is_builtin INTEGER DEFAULT 0,
                        created_at TEXT,
                        updated_at TEXT,
                        prompt_version INTEGER DEFAULT 0
                    )
                    """
                )
                conn.commit()
                # 迁移：老库补充 prompt_version 列
                cols = {r[1] for r in conn.execute("PRAGMA table_info(agents)").fetchall()}
                if "prompt_version" not in cols:
                    conn.execute("ALTER TABLE agents ADD COLUMN prompt_version INTEGER DEFAULT 0")
                    conn.commit()
            finally:
                conn.close()

    def _import_builtins_if_empty(self):
        """内置角色同步（BUILTIN_AGENT_PROMPTS / BUILTIN_TOOLS 为权威源）：
        - agents 表为空：全量写入内置角色；
        - 已有数据：更新 built-in 行的 tools；刷新 prompt_version < PROMPT_VERSION 的
          built-in 行提示词（用户已编辑过的高版本行与自定义角色不受影响）；
        - 清理已从代码移除的内置角色（is_builtin=1 且不在权威源中），避免残留显示。"""
        valid_keys = set(BUILTIN_TOOLS.keys()) | set(BUILTIN_AGENT_PROMPTS.keys())
        with self._lock:
            conn = self._connect()
            try:
                now = _now()
                for key in valid_keys:
                    k = _normalize_key(key)
                    row = conn.execute(
                        "SELECT id, is_builtin, prompt_version FROM agents WHERE key=?",
                        (k,),
                    ).fetchone()
                    prompts = BUILTIN_AGENT_PROMPTS.get(key, {})
                    tools_sql = _dumps_tools(BUILTIN_TOOLS.get(key, []))
                    if row is None:
                        conn.execute(
                            """
                            INSERT INTO agents
                                (key, role, goal, backstory, tools,
                                 enabled, is_builtin, created_at, updated_at, prompt_version)
                            VALUES (?, ?, ?, ?, ?, 1, 1, ?, ?, ?)
                            """,
                            (
                                k,
                                str(prompts.get("role") or k),
                                prompts.get("goal"),
                                prompts.get("backstory"),
                                tools_sql,
                                now,
                                now,
                                PROMPT_VERSION,
                            ),
                        )
                    elif row["is_builtin"]:
                        ver = int(row["prompt_version"] or 0)
                        if ver < PROMPT_VERSION:
                            # 提示词版本升级：刷新 built-in 提示词（含首次迁移：老库 ver=0）
                            conn.execute(
                                "UPDATE agents SET role=?, goal=?, backstory=?, tools=?, "
                                "prompt_version=?, updated_at=? WHERE key=?",
                                (
                                    str(prompts.get("role") or k),
                                    prompts.get("goal"),
                                    prompts.get("backstory"),
                                    tools_sql,
                                    PROMPT_VERSION,
                                    now,
                                    k,
                                ),
                            )
                        else:
                            # 提示词已被用户编辑/高版本维护，仅同步 tools
                            conn.execute(
                                "UPDATE agents SET tools=?, updated_at=? WHERE key=?",
                                (tools_sql, now, k),
                            )
                # 清理已移除的内置角色
                rows = conn.execute(
                    "SELECT key FROM agents WHERE is_builtin=1"
                ).fetchall()
                for row in rows:
                    k = _normalize_key(row["key"])
                    if k not in valid_keys:
                        conn.execute("DELETE FROM agents WHERE key=?", (k,))
                conn.commit()
            finally:
                conn.close()

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "key": row["key"],
            "role": row["role"],
            "goal": row["goal"],
            "backstory": row["backstory"],
            "tools": _loads_tools(row["tools"]),
            "enabled": bool(row["enabled"]),
            "is_builtin": int(row["is_builtin"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "prompt_version": int(row["prompt_version"] or 0),
        }

    def _fetch(self, key: str):
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM agents WHERE key = ?", (_normalize_key(key),)
                ).fetchone()
                return self._row_to_dict(row) if row else None
            finally:
                conn.close()

    # ---------- 增删改查 ----------

    def list_agents(self, include_disabled: bool = True) -> list:
        """列出全部角色；include_disabled=False 时只返回启用中的角色。"""
        with self._lock:
            conn = self._connect()
            try:
                sql = "SELECT * FROM agents"
                if not include_disabled:
                    sql += " WHERE enabled = 1"
                sql += " ORDER BY id"
                rows = conn.execute(sql).fetchall()
                return [self._row_to_dict(r) for r in rows]
            finally:
                conn.close()

    def get_agent(self, key: str) -> dict | None:
        """按 key 获取单个角色（含 id/enabled/is_builtin 等完整信息）；不存在返回 None。"""
        return self._fetch(key)

    def create_agent(self, key, role, goal=None, backstory=None,
                     tools=None, enabled=True) -> int:
        """新增自定义角色，返回新角色的 id。key 重复抛 ValueError。

        tools 接受工具名列表或 JSON 数组字符串（如 '["file_read_tool"]'）。
        """
        k = _normalize_key(key)
        role = str(role).strip() if role is not None else ""
        if not role:
            raise ValueError("role（角色名）不能为空")
        tools_sql = _parse_tools_param(tools)
        now = _now()
        with self._lock:
            conn = self._connect()
            try:
                exist = conn.execute(
                    "SELECT 1 FROM agents WHERE key = ?", (k,)
                ).fetchone()
                if exist:
                    raise ValueError(f"agent key 已存在: {k}")
                cur = conn.execute(
                    """
                    INSERT INTO agents
                        (key, role, goal, backstory, tools,
                         enabled, is_builtin, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (k, role, goal, backstory, tools_sql,
                     1 if enabled else 0, now, now),
                )
                conn.commit()
                return int(cur.lastrowid)
            finally:
                conn.close()

    def update_agent(self, key, **fields):
        """更新角色字段（role/goal/backstory/tools/enabled），返回更新后的角色 dict。

        角色不存在或字段不在允许集合内抛 ValueError。
        """
        k = _normalize_key(key)
        unknown = set(fields) - set(EDITABLE_FIELDS)
        if unknown:
            raise ValueError(f"不支持更新的字段: {sorted(unknown)}")
        if k == "main" and fields.get("enabled") is False:
            raise ValueError("MAIN 是连续引擎的必需角色；可在任务创建时选择兼容引擎")
        if k in {"main", "shadow"} and "tools" in fields:
            if _parse_tools_param(fields["tools"]) != _parse_tools_param(BUILTIN_TOOLS[k]):
                raise ValueError("MAIN/SHADOW 的工具由运行时管理，请通过工具目录配置能力")
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT id FROM agents WHERE key = ?", (k,)
                ).fetchone()
                if not row:
                    raise ValueError(f"agent 不存在: {k}")
                updates = dict(fields)
                if "role" in updates:
                    role = str(updates["role"]).strip() if updates["role"] is not None else ""
                    if not role:
                        raise ValueError("role（角色名）不能为空")
                    updates["role"] = role
                if "tools" in updates:
                    updates["tools"] = _parse_tools_param(updates["tools"])
                if "enabled" in updates:
                    updates["enabled"] = 1 if updates["enabled"] else 0
                updates["updated_at"] = _now()
                set_clause = ", ".join(f"{col} = ?" for col in updates)
                conn.execute(
                    f"UPDATE agents SET {set_clause} WHERE key = ?",
                    (*updates.values(), k),
                )
                conn.commit()
            finally:
                conn.close()
        return self._fetch(k)

    def delete_agent(self, key):
        """删除角色；内置角色（is_builtin=1）拒绝删除，抛 ValueError。"""
        k = _normalize_key(key)
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT is_builtin FROM agents WHERE key = ?", (k,)
                ).fetchone()
                if not row:
                    raise ValueError(f"agent 不存在: {k}")
                if row["is_builtin"]:
                    raise ValueError(f"内置角色不可删除: {k}")
                conn.execute("DELETE FROM agents WHERE key = ?", (k,))
                conn.commit()
            finally:
                conn.close()

    def set_enabled(self, key: str, enabled: bool):
        """启用/停用角色（UI 便捷方法）。"""
        return self.update_agent(key, enabled=bool(enabled))

    # ---------- 配置读取（供 agents.py / UI 使用） ----------

    def get_agent_config(self, key: str) -> dict:
        """返回 {role, goal, backstory, tools}；角色不存在抛 ValueError。"""
        agent = self._fetch(key)
        if not agent:
            raise ValueError(f"agent 不存在: {_normalize_key(key)}")
        return {
            "role": agent["role"],
            "goal": agent["goal"],
            "backstory": agent["backstory"],
            "tools": agent["tools"],
        }

    def get_all_agent_configs(self) -> dict:
        """返回 {key: {role, goal, backstory, tools}}，仅 enabled 的角色。"""
        result = {}
        for agent in self.list_agents(include_disabled=False):
            result[agent["key"]] = {
                "role": agent["role"],
                "goal": agent["goal"],
                "backstory": agent["backstory"],
                "tools": agent["tools"],
            }
        return result

    def get_tools_for(self, key: str) -> list:
        """返回该角色的工具名列表；角色不存在抛 ValueError。"""
        agent = self._fetch(key)
        if not agent:
            raise ValueError(f"agent 不存在: {_normalize_key(key)}")
        return list(agent["tools"])

    # ---------- YAML 导出 ----------

    def to_yaml(self) -> str:
        """导出全部角色为 YAML 文本（备份/查看用，不再作为运行数据源）。

        导出内容 {key: {role, goal, backstory}}；内置角色提示词以代码
        BUILTIN_AGENT_PROMPTS 为权威源，此导出仅作存档。
        """
        data = {}
        for agent in self.list_agents(include_disabled=True):
            data[agent["key"]] = {
                "role": agent["role"],
                "goal": agent["goal"],
                "backstory": agent["backstory"],
            }
        header = (
            "# agents 导出 (由 agent_manager.to_yaml() 生成，数据源: data/agents.db)\n"
            "# 说明: 内置角色提示词以代码 BUILTIN_AGENT_PROMPTS 为权威源；\n"
            "# role/goal/backstory 可在管理界面编辑；本文件仅作备份/查看。\n"
        )
        body = yaml.dump(
            data,
            Dumper=_LosslessDumper,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        )
        return header + body


# ---------------------------------------------------------------------------
# 兼容层 + 模块级单例
# ---------------------------------------------------------------------------
def load_agent_configs() -> dict:
    """返回 {key: {role, goal, backstory}}，来自 agents 表（内置角色以
    BUILTIN_AGENT_PROMPTS 版本为准），供 agents.py 使用
    （agents_config['strategist']['role'] 这类用法不变）。"""
    return {
        key: {
            "role": cfg["role"],
            "goal": cfg["goal"],
            "backstory": cfg["backstory"],
        }
        for key, cfg in agent_manager.get_all_agent_configs().items()
    }


# 模块级单例（导入即初始化数据库并导入内置角色）
agent_manager = AgentManager()


if __name__ == "__main__":
    # 简易自检：打印当前角色清单与 YAML 预览
    for a in agent_manager.list_agents():
        flag = "[内置]" if a["is_builtin"] else "[自定义]"
        status = "启用" if a["enabled"] else "禁用"
        print(f"{flag} {a['key']:<14} {status} tools={a['tools']} role={a['role'][:30]}")
    print("---- to_yaml() 预览（前 12 行）----")
    print("\n".join(agent_manager.to_yaml().splitlines()[:12]))
