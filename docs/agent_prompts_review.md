# 渗透智能体提示词梳理与现代化评审

> 目的：汇总当前参与渗透的各智能体提示词（配置 + 代码动态拼接），
> 逐项评估其与"当前模型能力"和"新职责矩阵"（见 token_optimization_plan.md）的匹配度，
> 输出过时点清单与落地建议。仅为评审，不含代码改动。

---

## 0. 提示词生效机制（先看这个，否则改了不生效）

| 事实 | 说明 |
|---|---|
| **角色三段（role/goal/backstory）权威源 = 代码常量 → DB** | 内置提示词定义在 `agent_manager.BUILTIN_AGENT_PROMPTS`（代码即权威源，带 `PROMPT_VERSION`）；启动时 `_import_builtins_if_empty` 把低于版本的 built-in 行同步进 `data/agents.db`（用户已编辑的高版本行不受影响） |
| **`config/agents.yaml` 已删除** | 不再存在"改 YAML 不生效"的问题；想要调整内置提示词：改代码常量并递增 `PROMPT_VERSION`，或直接在管理界面编辑 DB 行 |
| **任务模板（tasks.yaml）始终读 YAML** | `agents.py:43-44` 直接 `yaml.safe_load`，改 tasks.yaml 即时生效 |
| **`expected_output` 是死配置** | `tasks.yaml` 中每个 task 都写了该字段，但全仓库无任何代码引用（grep 确认） |
| **动态拼接的第二层提示词在代码里** | 各 node 的 `sys_prompt / task_prompt`（COT、工具优先、命令安全、OS 适配、注入段等），改这一层需要动 `agents.py` |

## 1. 参与渗透的智能体提示词组（5 个）

| 角色 | 配置层（YAML/DB） | 代码层（agents.py 拼接） | 体量（粗略） |
|---|---|---|---|
| strategist 指挥官 | `strategist` + `strategy_task` | node `974-1054`：COT + batch_hint + workdir_hint + scene_hint + "mission_history/mission.log 权威源"长段 + 完整历史/日志注入 | 大（受注入裁剪影响） |
| deputy 副官 | `deputy` + `deputy_task` | node `1064-1119`：COT + "与指挥官相同信息" + VERDICT 标记 + 完整历史/日志注入 | 大 → 拟裁剪 |
| operator 战术执行专家 | `operator` + `operator_task` | node `1191-1259`：COT + batch + workdir + scene + 破坏性命令过滤 + 按系统生成 + 工具推荐 | 中（skill 按需 full） |
| auditor 执行引擎 | `auditor` + `auditor_task` | node `1262-1288`：COT + "必须执行/不要改话术/兼容性提示" + 命令注入 | 中（**计划退役**，P0-7/9） |
| inspector 验证与进度官 | `inspector`（无 tasks.yaml 模板，`tasks_config.get("inspector_task")` 为空） | node `1291-1353`：3 职责 + 输出格式（含已新增的进度摘要） | 中 |

> 注：压缩/报告/咨询等非 loop 角色的提示词不在本评审范围（职责与渗透行为无直接关系）。

---

## 2. 全局过时点（影响所有角色）

1. **"禁止 Markdown 标题（#/##/###）"——终端时代的显示约束**
   - 现在输出走 Web 任务台（`web/src` 有独立终端渲染），且下游解析（verdict 标记、进度摘要 marker、报告结构）越来越依赖结构化文本；"标题会改变字号"是早期纯终端展示的顾虑，已不成立。
   - 代价：压制了模型的结构化表达能力（小节标题对长结论的排版与可读性很有用）。
   - 建议：放开标题约束；需要机器解析的字段改用**显式 marker/JSON 行**（进度摘要已在用 marker 法，可推广到 verdict、安全改写 [SAFE-MODIFIED]）。

2. **`COT_INSTRUCTION`："请全程使用中文思考与输出"**（`agents.py:186`）
   - 若使用思考型/推理模型，思考语言由模型自行决定，"强制中文思考"是一句无效甚至矛盾的指令；且思考 token 现在计费，应只约束"输出"，不约束"思考"。
   - 建议：改为"输出使用中文；思考过程不要刻意约束语言"（或仅保留输出语言要求）。

3. **配置与模板重复堆叠**
   - operator 的工具优先流程、auditor 的检查清单等，在 `agents.yaml`（goal/backstory）与 `tasks.yaml`（description）各写一遍，且 `agents.py` 里还拼第三遍（batch_hint）。
   - 代价：同义指令 ×3 占用 token，且三处措辞漂移时产生**指令冲突**（典型：auditor backstory 说"转换命令"，node 层又说"原样执行"——正是漂移的温床）。
   - 建议：单一职责源——**意图与人设放 agents.yaml，单次任务的流程约束放 tasks.yaml，系统性规则（安全/工具原则）放代码常量**，互相不重复。

4. **对"早期模型能力"的补丁性措辞**
   - 大量提示词在"模型会瞎编路径/假装执行/不会调用工具"时代写成（各角色细节见 §3）。
   - 现在 function calling 已可靠、推理模型已成熟，这类"防呆条款"应删除或转为确定性代码兜底（如工具目录缓存、禁止模拟执行由纯代码执行器承担）。

5. **`expected_output` 死配置**——清理或启用（建议启用：作为解析契约文档，但解析仍用 marker）。

6. **改提示词的生效链路不透明**——见 §0，需要 DB 同步机制（建议：内置角色提示词版本化，启动时比对 YAML 与 DB，不同则提示/同步）。

---

## 3. 逐角色分析

### 3.1 strategist 指挥官（方向层 —— 保持战略家设定，只做措辞现代化）

**当前要点**：单一 Next Step；基于 mission.log 与历史判断；严禁宏大计划；严禁重复失败路径；决策逻辑三步（观察/决策/输出）；首轮建议 curl 侦察。

**过时/不匹配点**：
- "首次轮次时建议使用 curl 对目标进行侦察"——硬编码了 curl，而系统有 `http_get_tool` 且工具优先原则（batch_hint）禁止用 curl 替代专业通道，**与自身收到的约束冲突**；
- node 层长段宣称"你会收到完整历史战况…mission.log 权威证据源"——与 P0-4/P0-5 的注入裁剪（改为摘要+近 3 轮+日志增量）冲突，措辞必须随之更新；
- 决策逻辑对当前模型过浅（3 行 if-else 式），但"保持战略家设定"下不建议加"多候选"（六-B 已撤回），可从"知识补给"角度让提示词引用 skill/RAG 输出更专业。

**建议**：删 curl 硬编码（改为"按需侦察，优先内置 http_get_tool"）；更新注入口径措辞；保留单一 Next Step 与严禁编造；可选增加"每轮推进一个可验证的闭环（假设→行动→证据确认）"。

### 3.2 deputy 副官（制衡层 —— 信息口径必须改）

**当前要点**：连接层；把战略转技术需求；"寻找并使用某类工具/命令"式暗示；VERDICT 标记（代码层 1084-1089 要求独立分析后对比）。

**过时/不匹配点**：
- 代码层"你与指挥官拥有相同信息"——P0-5 裁剪后 deputy 只拿摘要+近 1~2 轮+策略，**这句话与新注入口径直接冲突**，必须改；
- "必须包含'查找某类工具/命令'暗示"是给早期"不会自主选工具"的 operator 的拐杖；operator 已有工具目录+skill，deputy 的职责应是**解读策略为明确的验证意图**而非手把手教选工具。

**建议**：更新为"你持有全局摘要与指挥官策略，独立形成己见；输出明确的技术验证意图 + VERDICT: AGREE/DISAGREE"；删除"手把手暗示工具"措辞；VERDICT 标记法保留（结构简单可靠）。

### 3.3 operator 战术执行专家（执行层 —— 与新职责对齐的核心改动点）

**当前要点**：工具优先铁律；严格查工具目录；绝对路径/无占位符；破坏性命令过滤（代码层 + yaml）；"严谨执行机器"人设。

**过时/不匹配点**：
- **人设"严谨的执行机器"与"不做攻击路径决策"边界模糊**——提示词没有一句"你不负责选择攻击方向（那是指挥官/副官的事），只负责把需求变成专业命令"，这正是此前 operator 职责漂移的诱因之一；
- 缺少 P0-8 要下放的**适配职责显式条款**：绝对路径、静默参数（如 dirsearch `-q --no-color`）、OS 匹配（目前靠 node 层 os_hint + 通用提示，未成检查清单）；
- 缺少 **L1 语义安全自检条款**：现有"严禁破坏性命令"是列表式，没有"识别混淆/变体命令、黑名单外的破坏意图也要拦、必要时 [SAFE-MODIFIED]"语义级要求；
- "先查看工具目录"每轮重复 → 工具目录内容应缓存进提示（tool_cache/一次性注入），避免每轮一次 list_custom_tool 调用；
- "任务立即失败"（生死红线）式惩罚性语气——可保留后果表述，但现代模型不需要"威胁"来守规则。

**建议**：重写 goal 为"唯一命令生成者"；显式声明职责边界（不决策攻击方向）；加入命令质量检查清单（绝对路径/静默参数/OS 匹配/无占位符/危险命令）；加入 L1 语义自检条款；工具目录缓存。

### 3.4 auditor 执行引擎（整段过时 —— 与 P0-7/9 一致，应退役）

**当前提示词全部是"模型假装执行"时代的产物**：
- backstory"检查/转换命令"、"保证参数无错误"——审查+改写职责，已被判定为与 operator 重合且不安全（绕过 `_check_destructive_command`）；
- task"检查 rm -rf/添加静默参数/绝对路径/禁止交互命令/**必须实际运行而不是只描述**/**禁止模拟运行结果**"——后者是早期"模型只给命令不执行"的补丁；执行现在由确定性代码 `execution_tool` 承担，模型层语义过滤收敛到 operator 生成点（L1）。

**结论**：本段提示词应整体删除（或保留仅作 UI 致敬），不退化为"保留但改写"。此角色的消失正是"提示词演进滞后于能力"的最典型证据。

### 3.5 inspector 验证与进度官（与现状最匹配，一处超前）

**当前要点**：只验证不执行不写报告；防幻觉标注【已确认】/【推测】；进度评估 + 【建议收尾】；完整结论；**已新增进度摘要 marker**（本次开发）。

**过时/不匹配点**：
- goal 写"更新结构化记忆"——代码中尚无结构化记忆写入（事实表是 P1-3 未落地项），**提示词超前于实现**，模型会试图"更新记忆"而代码里没有去接收；
- 建议补充硬边界：**不得修改/复核命令**（验收层不碰命令），防止 inspector 也出现 auditor 式越权。

**建议**：将"更新结构化记忆"改为"输出可入库的结构化要点（资产/指纹/漏洞/进度）"，与 P1-3 事实表落地时对接；补充"只验收、不重审命令"边界；进度摘要格式说明保留在代码层（已实现）。

---

## 4. 优先级与落地建议

| 优先级 | 事项 | 对应计划 |
|---|---|---|
| P0-A | **删除 auditor 整段提示词**，operator 承接适配/静默参数/危险检查条款 | P0-7/P0-8/P0-9 |
| P0-B | deputy"相同信息"措辞改为新注入口径；operator 加职责边界 + 命令质量检查清单 + L1 语义自检 | P0-5/P0-8/六修订 |
| P0-C | strategist 删 curl 硬编码、措辞对齐摘要+窗口+增量注入 | P0-4/P0-5 |
| P0-D | COT_INSTRUCTION 去"中文思考"，只保留输出语言；放开"禁止 Markdown 标题"（解析改用 marker） | —— |
| P1-A | 提示词单一职责源去重（yaml/tasks/代码三层各管一段）；`expected_output` 启用或清理 | —— |
| P1-B | 工具目录缓存进提示（省每轮 list_custom_tool 调用） | P1（RAG/缓存复用） |
| P1-C | inspector"更新结构化记忆"措辞与 P1-3 facts 对齐 | P1-3 |
| 机制 | 内置角色提示词版本化 + DB 同步（YAML→agents.db 对 built-in 行的提示词刷新生效） | —— |

---

## 5. 落地记录（本次已完成）

| 项 | 状态 | 改动文件 |
|---|---|---|
| auditor 角色退役（纯代码执行器 `executor_node`，零 LLM） | ✅ | `agents.py`、`graph.py`、`state.py`、`agent_manager.py`、`config/agents.yaml`、`config/tasks.yaml`、`server.py`、`gui_app.py`、`database.py`、`gui_pages.py` |
| operator 承接适配职责（绝对路径/静默参数/OS 匹配/非交互限时）＋ 职责边界（不决策攻击方向）＋ L1 语义安全自检条款 | ✅ | `agents.py`（node）、`config/agents.yaml`、`config/tasks.yaml` |
| deputy 改注入口径（"持有全局战况摘要与近期轮次"替代"相同信息"）；去掉手把手选工具措辞 | ✅ | `agents.py`（node）、`config/agents.yaml` |
| strategist 删 curl 硬编码、注入口径措辞对齐（摘要/近期轮次/日志证据） | ✅ | `config/agents.yaml`、`agents.py`（node） |
| inspector 输出格式：放开标题 + "只验收不重审命令"边界 | ✅ | `config/agents.yaml` |
| 放开"禁止 Markdown 标题"约束（strategist/deputy/inspector 结论可用小节标题） | ✅ | `config/agents.yaml`、`config/tasks.yaml` |
| **保留**：COT "全程中文思考"（用户明确要求保留） | — | 未改动 |
| 执行器使能：侦察工具（dns/port/whois）迁入 operator；AUDITOR 模型配置退役 | ✅ | `agent_manager.py`、`database.py`、`gui_pages.py`、`server.py`、`gui_app.py` |
| **YAML→代码常量迁移**：删除 `config/agents.yaml`；内置提示词迁入 `BUILTIN_AGENT_PROMPTS` + `PROMPT_VERSION` 版本化同步；已有 DB 全部角色迁移并校验一致（prompt_version=1） | ✅ | `agent_manager.py`（删除 + 迁移）、`agents.py`（兜底改代码常量） |
| **副官 backstory 补全谏言/VERDICT 机制（v2 迁移）**：修复 v1 迁移覆盖 Web 自定义内容的副作用——把代码层"独立分析→对比→VERDICT/谏言"机制并入 backstory，Web 界面可见；代码层副官节点改为引用 backstory | ✅ | `agent_manager.py`（deputy backstory + PROMPT_VERSION=2）、`agents.py`（deputy_node 精简） |
| **全部 8 角色提示词整体重写（v3）**：按方案逻辑全新编写每角色的 Goal + Backstory——职责边界（operator 唯一命令生成者不决策方向 / inspector 只验收不重审 / deputy 制衡校验）、现代注入口径（摘要+近轮+日志证据）、安全三层（L1 语义自检并入 operator）、进度摘要 marker、滚动压缩语义、放开 Markdown 标题、去除一切旧时代防呆措辞；Goal+Backstory 完整性逐角色校验 PASS | ✅ | `agent_manager.py`（BUILTIN_AGENT_PROMPTS 全部重写 + PROMPT_VERSION=3，DB 已迁移校验） |

> ⚠️ **教训（重要）**：v1 迁移以 `prompt_version=0（老库无版本列）` 判定"旧版"，覆盖了迁移前用户在 Web 中编辑过的内置角色提示词（如副官的谏言自定义文字，且 `data/agents.db` 为 gitignored 运行时数据，无备份可恢复）。现版本保护已生效：**当前版本（=2）下的 Web 编辑不会被覆盖**；今后修改内置提示词需递增 `PROMPT_VERSION` 且务必先确认无未备份的自定义内容。

**仍未落地（后续计划）**：P0-4 mission.log 游标增量、P0-5 角色上下文裁剪（提示词已按"摘要+近轮"口径写好，注入裁剪落地后即一致）、工具目录缓存进提示、expected_output 启用/清理、DB 提示词版本化同步、inspector 措辞与 P1-3 事实表对齐。