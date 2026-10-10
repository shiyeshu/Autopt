# AutoPT 下一阶段优化方案

日期：2026-10-10。依据当前工作区源码，包括尚未提交的修改，并结合后续架构讨论更新。这是方案文档，不是已实现功能或性能基准报告。此次未修改运行代码、未调用模型服务、未访问测试目标。旧评审文档用于理解历史，不把旧任务耗时直接当作当前版本表现。

当前选定方向：**单主线连续 Agent + 异步影子审查 + 单一执行通道 + 自适应工具能力层**。竞争分支、双贤者逐轮互斥和常规 leader/team 不作为默认架构。以下设计均以安全测试为背景。

## 1. 核心判断

项目早期以角色拆分补偿模型不会调用工具、不会正确生成命令等问题。这些能力提高后，固定串行分工的收益需要重新证明。应保留分工所承载的能力，重新设计是否需要独立模型调用。

本轮调整的前提是：当前采用的强模型能够可靠调用工具、理解结果，并自行完成常规反例测试。不能因为旧模型存在这些缺陷，就保留每轮必经的命令转译、裁判和文件重读节点。模型可靠性仍需在实际所用模型上验证，但不能把补偿旧能力作为新架构的默认理由。

主 Agent 应拥有连续的“观察 → 漏洞假设 → 测试 → 局部反例 → 修正”过程。第二个 Agent 的价值来自独立发现主线没有意识到的前提错误、遗漏攻击面和方向偏差，不来自重复常规自检。工具适配则处理本地软件版本、参数、依赖与输出变化，属于模型升级后仍然存在的环境差异。

原来的结果文件保留为共享测试观察与恢复介质，不再作为每轮强制读取的防幻觉入口。共享的是请求与响应等外部事件，双方分别维护认知状态；不是共享一份可以被多个 Agent 共同修改的思考黑板。

产品深化可先选择授权 Web/API 测试中的“候选发现 → 验证 → 报告 → 修复后复测”。CTF 可作为短任务回归集，但它与真实业务测试需要不同完成标准。评价核心是测试质量、预算效率、认知连续性和工具适应能力，而非角色数量。

## 2. 当前实现中值得先处理的问题

| 问题 | 源码依据 | 影响与改法 |
|---|---|---|
| 副官并非机制上的盲审 | `agents.py:1105`，同一输入中同时提供策略和证据，再要求先独立分析 | 会被已有方案锚定。真正独立提案必须先只看证据，冻结输出后再比较 |
| 争论超限后不能表达未解决分歧 | `deputy_node` 与 `graph.py` 条件边 | 第三次反对令计数达到上限后，副官仍输出 disagree、技术需求为空，而图放行到 Operator。另有已达上限的分支把反对改成 agree。需要明确 unresolved 状态和选择理由 |
| 验证官消耗共享证据 | `agents.py:1680`，`task_logging.py:take_tool_results`，`server.py:650` 附近 | take 使用 pop，验证官读完后，资产提取往往无记录可读。证据持久化并允许多消费者读取；短期可改为非破坏性快照读取 |
| 异常任务被持久化为 completed | `server.py:run` 的 except 与 finally，约 685–710 行 | 内存是 failed，但 finally 按 stopped/非 stopped 写数据库。状态应统一提交，不得由清理逻辑覆盖 |
| 完成标志检查得太晚且过宽 | `server.py:531`、`:580`，`graph.py` | 整轮图已执行完才检查策略中的 TASK_DONE；且任意位置包含标记就能触发。完成应是明确状态转移，进入执行前处理，使用证据与目标契约核验 |
| 最后一轮归档可能被跳过 | `server.py:580–589` 与后续消息/资产保存 | completion 分支直接 break，跳过常规轮次入库和资产提取。先归档所有轮次，再决定结束 |
| 执行结果缺少真实成功状态 | `tools/custom_tools.py:execution_tool` | 不返回 exit_code，stdout 非空时不返回 stderr，失败也可显示“执行完成”。应返回带状态的结果对象 |
| 工具输出被连续裁剪 | 工具返回 8000 字；executor 再到 4000 字；inspector 证据只读前 500 字 | 重要结果在尾部时可能丢失。完整输出保存为工件，模型读摘要与可定位片段，按需读取原文 |
| 没有完整结构化任务记忆 | `state.py`、`database.py:init_db` | 状态主要为自由文本，数据库没有发现、假设、验证尝试、证据关联等实体。报告和进度缺少统一事实来源 |
| 检索不是针对当前问题 | `agents.py:103`、`:140`、`:840` | 使用目标加历史前 500 字作检索，且 CURRENT_TARGET/HISTORY 是全局变量。改为明确的当前假设/技术栈查询和任务隔离上下文 |
| 历史入库与经验提炼混在一起 | `server.py:rag_collect` | 需要手动触发，将轮次和 trace 合成大条目；日志读取全局默认路径，未按所选任务定位。原始归档与经验证的可复用知识应分开 |
| 脚本交付的硬校验有限 | `agents.py:_validate_script_file` | 检查存在性、编码、扩展名和有限包装模式，语法检查仍靠模型主动调用。确定性地执行语法校验，并由系统从已验证路径生成运行命令 |

两个离线最小复现已经运行：

1. 对同一 task_id 连续调用 `take_tool_results`，第一个消费者得到 1 条，第二个得到 0 条。
2. 把副官输出固定为 DISAGREE：输入 debate_count=2、max_debate=3，得到 disagree/count=3；结合图路由会进入 Operator，此时 deputy_requirement 为空。输入 count=3 时则返回 agree，即使模型仍然反对。

上述复现使用 AST 提取原函数及替身依赖，没有导入项目服务、改动数据库或发起网络请求。其余为静态源码判断。

另外需要运行时核查：`task_logging.py` 使用 threading.local，但 LangGraph 节点是否始终运行在设置上下文的同一线程，不能仅凭当前结构保证。建议用两任务并发测试记录 task_id、线程、cwd、日志路径和停止事件，验证无丢失与串线。当前系统 Python 未安装 langgraph，此次未做这项运行验证。

## 3. 对现有角色的处理建议

| 当前角色 | 建议 | 保留价值的条件 |
|---|---|---|
| Strategist | 与 Operator 合并为主 Agent，先提供可切换实验路径 | 同一个 Agent 负责选下一步、调用工具、查看结果、修正行动，减少信息转译 |
| Deputy | 改为条件触发的评审；保留原链作为基线 | 必须发现具体证据缺口或决策错误，且净收益可测；日常动作不强制逐轮争论 |
| Operator | 战术选择并入主 Agent；本地工具发现、用法探查与适配沉淀为能力层 | 陌生工具适配可使用按需 Agent，熟悉工具不能逐次经过额外命令翻译调用 |
| Script Engineer | 默认使用主 Agent 的文件工具和执行器；复杂任务才委派 | 委派单元应是有输入、输出、验收条件的完整脚本任务，能自主修复和交付 |
| Executor | 继续保留确定性执行器 | 执行记录、边界控制、超时、进程终止、工件保存由代码承担 |
| Inspector | 常规反例验证归主 Agent，独立方向审视与 Deputy 能力合并为影子审查 | 发现主线未提出的有效问题；不在每次测试后强制复核 |
| Compressor | 作为上下文管理服务 | 不丢失事实、证据引用、失败假设及未完成事项 |
| Reporter / Consultant | 保留作为结果交付功能 | 从统一发现与证据模型读取，报告内容与咨询答案可以追溯 |

这不是立即删除角色的清单。建议新增一条精简执行模式，与现有模式共享工具、证据和 UI，通过比较逐步决定默认路径。

模型选择也应从“某角色固定配某模型”转向“某类问题采用什么成本与可靠性配置”。先用一个可靠模型建立基线，再试便宜模型；双模型的一致不能替代事实验证。

## 4. 主线与异步影子审查

### 4.1 主线 loop 的粒度

主 Agent 持续完成：观察结果 → 形成或修正漏洞假设 → 选择工具/请求 → 执行 → 自己做必要的局部反例 → 更新判断 → 继续、转向或结束。一个测试单元可以包含多次工具调用，不再等同于一轮角色流水线。

例如 SQL 注入测试出现一次无有效响应：主 Agent 自行进行重复请求、布尔对照、延时对照以及必要的环境诊断。不因产生局部疑问就转交影子 Agent。主线同样可以自主编写脚本，并使用工具能力层解决参数问题。

外层 runtime 负责预算、停止、恢复、执行调度和消息递送，不接管每一步漏洞推理。主线执行已存在的工具意图时，不需要额外的模型节点再次批准或复述命令。

### 4.2 影子路径观察什么

影子审查不是第二套全程扫描，也不承担主线常规反例职责。它默认无执行权限，读取同一次测试产生的事件，自主维护旁路判断，重点发现：过早锁定漏洞类型、遗漏测试入口、错误的认证/缓存/WAF 前提、被忽略的失败尝试，以及不充分的确认或收尾判断。

为保持独立性，输入分两层：先用共享测试观察与任务契约形成判断，再读取主线的假设、已做/计划中的验证和拟决策进行对照。不会每次都执行两个模型调用；同一次审查中可通过工具按需读取主线状态。涉及重要结论的严格盲审可以冻结独立输出后再对照。双方不共享推理全文，主线的已执行/计划动作仅用于避免重复建议。

比如主线已计划 SQL 注入对照请求，影子再次建议相同请求不算有效增益；影子指出请求一直处于失效会话，而主线此前未考虑，且改变后续测试方式，才算有效介入。

### 4.3 触发、并发与成本

触发点包括：多次动作没有新信息、同一假设重复失败、拟确认重要漏洞、拟放弃重要攻击面、进入阶段转换、准备高成本/高影响动作和任务收尾。低层计数可以由代码产生候选触发；语义触发可由主线或影子提出，不能把自报置信度当成唯一依据。

runtime 按事件游标分批递送并合并触发，默认每任务最多一份活动审查；审查中到达的新事件进入下一批。给影子单独设置 token、调用、时间和滞后预算，避免每个 HTTP 请求产生一次模型调用。只有消费到事件且完成分析时才推进已审查游标。

主线通常继续工作，在完整测试单元结束的检查点接收建议。审查结果携带事件快照与假设版本；过期意见需重评，不能把对旧会话或旧工具状态的疑问直接施加到当前行动。影子延迟、失败或预算耗尽要显式标记，不宣称已通过审查。

共享执行降低重复目标请求，但不消除第二份推理费用。按需审查相对于双路径常驻的成本优势需要测量，不预先承诺比例。

### 4.4 建议协议与局部决策锁

建议包含 review_id、snapshot_cursor、hypothesis_version、issue_type、evidence_ids、claim、impact、suggested_check、affected_action_ids 与 requested_block。影子提出阻塞请求，不拥有凭一个布尔值暂停全部任务的权限。

普通建议进入队列，由主线在检查点采纳、拒绝或标记为已覆盖，记录简短理由。只有争议直接影响高成本/高影响执行、重要漏洞确认或任务收尾时，runtime 才按预设规则激活局部锁。锁定受影响的决策或动作，主线可以推进其他不依赖它的测试。前置高影响动作应先建立屏障再发起审查；异步意见无法撤销已经执行的请求。

锁的解除条件是：相关前提经检查得到结果、主线修订或放弃动作、发现降为未确认，或明确记录 unresolved 后选择规则允许的保守下一步。审查超时不等于同意；给检查/审查有限预算，不能无限辩论或永久死锁。

这里不设置判断“哪个 Agent 总体更优秀”的裁判。代码处理版本、预算、重复性和执行门槛；主线仍承担语义决策责任。语义争议不会凭架构自动消失，无法解决时应保留不确定状态。

## 5. 最小目标架构

```mermaid
flowchart TD
  U[目标与完成契约] --> R[任务控制器：状态与预算]
  R --> A[主 Agent：连续测试与局部自检]
  A --> C[自适应工具能力层]
  C --> T[单一执行通道]
  T --> E[追加式测试事件与工件]
  E --> A
  E --> Q[按游标批处理与条件触发]
  Q --> S[影子 Agent：私有状态与方向审视]
  S --> I[带版本的建议与阻塞请求]
  I --> R
  R --> L[局部决策锁与主线检查点]
  L --> A
  E --> O[报告、图谱、咨询与复测]
```

先用 SQLite、文件工件和现有运行环境实现即可，不必引入微服务、图数据库或复杂消息系统。不能继续用每次主线调用都必须等影子结束的串行图表达异步机制；runtime 管理影子任务与队列，LangGraph 可用于主线或单次审查内部。

工具能力层与影子审查不同：前者按需获得执行委托，仅解决工具适配；后者默认只提供建议。主线、适配过程和获准的额外验证都使用同一个执行入口。单一通道指统一执行、身份、预算与日志管理，不意味着所有独立只读操作必须物理串行；同一目标上相互影响的测试需协调。

建议第一版补齐四类记录：

1. **Evidence / ToolRun**：task_id、run_id、工具参数、开始结束时间、exit_code、timeout、stdout/stderr 工件路径、内容 hash。关联轮次与父行动。
2. **Hypothesis / Attempt**：假设、依赖证据、预期观察、实际结果、否定条件、相似尝试指纹。区分开放、支持、否定、暂缓。
3. **Finding / Verification**：候选发现、证据引用、验证方法与结果、verified/unverified/rejected 状态。执行成功不直接等于发现已验证。
4. **Task contract / Outcome**：目标、边界、时间/调用/费用预算、完成标准；运行状态与业务结果分开。completed 只代表流程结束，不能自动表示目标成功。

不需要一开始把所有实体拆为多张大表。先统一字段契约及关联 ID，保留原始工件，再逐步加索引和查询。

上下文改为：任务契约、当前假设、近期观察、失败尝试索引、已掌握的工具能力和按需读取入口。新工具结果直接进入主线，不再要求每次重新读取结果文件。追加式事件是共享观察、恢复与审计介质，不是共享可修改的推理状态。观察以序号、身份/会话标识、请求响应引用和状态关联，敏感凭据通过任务内引用传递。

主线和影子拥有独立游标与私有上下文；资产提取、报告等消费者也独立读取。原始响应保留一次，分别提供相同摘要与原文入口。来自目标的 HTML、日志、检索历史和工具说明属于数据，不提升为系统指令。

## 6. 自适应工具能力：应保留并深化的项目特征

### 6.1 它解决的是环境差异，而非固定角色分工

模型即使推理和 function calling 可靠，仍可能记错第三方安全工具参数，或掌握的是另一版本用法。本机工具路径、解释器、依赖、插件/模板、输出格式也会变化。为每个工具人工编写大段提示词或 Skill 会增加维护成本，还会让新工具必须经过人工接入。

因此保留“从指定目录发现实际工具，自主查明用法并正确执行”的能力。其职责是消除模型意图与本机真实能力之间的差异，不是每次把主线的自然语言重新翻译为命令。主线可以直接操作已经掌握的工具；陌生、变更或适配失败的工具才进入局部自主探查过程。

适配过程可由主线自己完成，也可按需启动短生命周期适配 Agent。它拥有目录/文件读取、受控探查和执行工具，接收明确测试意图与约束，返回可复用能力描述及本次结果；没有独立战略决策权，也不是每轮必经节点。

### 6.2 现有基础与不足

`tools/custom_tools.py:list_custom_tool` 已支持工具目录发现、用途提示和 60 秒目录缓存，`agent_manager.py` 中 Operator 已强调不确定路径和用法时查实际工具。这是该能力的基础，不能因移除旧角色就丢掉。

`tool_cache.py` 当前主要保存 LangChain 包装工具的 description/args_schema，以及 tool_name/args/result_preview。对于 `execution_tool`，工具名是统一执行器，而不是被执行的具体第三方程序。历史没有退出状态与验证结果，不能等同于“成功参数”；`build_tool_hint` 还会增加 usage_count，混合了提示使用与真实执行。当前也没有按本地工具版本/指纹失效的能力档案。

目录中的已知工具名称提示可作候选发现线索，不能作为参数真值；文件名相似也不能证明程序身份。要将缓存升级为对具体本地工具的学习，而不是重复灌入包装工具提示。

### 6.3 发现、适配、学习与失效循环

1. **发现**：扫描配置目录，识别可执行入口、脚本入口、配套 README/帮助文件和依赖。生成简短能力索引；无法确认用途的文件标为未识别，不能靠名称编造功能。探查本身也有时间与调用预算。
2. **获取实际用法**：按需读取本地说明、帮助和版本输出、子命令说明或工具自带 schema。不能假定所有软件都支持同一组 `--help/--version`；不确定入口先读说明，避免无参运行误启动扫描。需要联网说明时单独按任务配置使用，第一版优先本地信息。
3. **建立能力档案**：由实际说明归纳用途、入口、参数、默认值、互斥/依赖关系、输出格式、运行环境、限时/非交互选项。模型先验可提出候选，实际软件响应负责校准；缺失字段保持 unknown。
4. **构造调用**：主线确定测试目标、范围、身份、速率和输出要求。能力层完成当前版本参数与路径适配，显式保留传入约束；不能因工具支持更多模式就扩大测试范围。
5. **有限验证和修复**：可用时使用参数解析、dry-run 或隔离样例确认接口；没有无副作用检查时，只执行已授权的有界测试。依据 stderr/退出码识别未知参数、缺依赖、格式变化等错误，局部修复后重试。适配重试预算独立于漏洞测试预算，超限明确返回错误。
6. **沉淀与复用**：保存已验证调用模板、输出解析方式与失败条件，供后续任务直接用；不重复查全目录、读全帮助或启动适配 Agent。
7. **变更与失效**：工具更新、路径/解释器/环境变化、接口报错或输出形态变更时，失效相关档案并重新探查，旧记录保留作历史，不能自动套用。

特别区分：工具成功启动、参数被正确接受、预期输出可解析、扫描未发现漏洞、实际确认漏洞是不同结果。端口工具没有发现开放端口或 SQL 注入工具未发现注入，不能被当成工具适配失败；退出码为零也不能单独证明测试按意图完成。超时、会话失效、目标不可达和参数错误分别分类，不能无限修改参数掩盖环境问题。

### 6.4 可复用能力档案

档案至少包括 tool_id、入口路径与解释器、内容/版本指纹、平台/运行环境标识、用途标签、帮助原文引用、接口/schema、参数关系、输出格式、验证状态、成功与失败样例、最近确认时间。缓存键结合具体入口/指纹与平台；模板或插件版本在影响接口/结果时纳入指纹。

不能把工具包内所有动态文件纳入指纹导致每次失效，也不能仅凭工具名称复用。第一版对入口文件指纹、帮助内容和依赖环境做有界探查，后续按实际失效原因补充。跨任务复用的是用法与模板，不是目标 URL、身份 token 或真实凭据。

示例：针对授权 Web 目录扫描，主线提出目标、字典引用、认证引用、请求速率和 JSON 结果要求。能力层从本机 `dirsearch` 或 `ffuf` 的实际说明获取对应参数并适配；若本机版本不支持缓存中的 JSON 参数，重新学习当前输出模式或明确报告不支持，不能根据模型记忆继续重复错误调用。主线无需在系统提示或 Skill 中携带每种工具的完整参数教程。

### 6.5 与执行和影子审查的边界

所有本地探查和实际测试都经统一执行入口记录。能表达为程序路径加 argv 的调用优先使用结构化参数，shell 必要时显式声明，不在生成后随意删除引号或特殊字符。工具档案仅描述能力，不授予超出任务范围的权限。

帮助探查和参数修复标为 adaptation 事件，实际目标测试标为 test 事件。影子按默认策略消费测试观察与必要适配摘要，不为每次 `--help` 启动审查。适配期间需要该工具的动作可以等待；无依赖的工作可继续。对于同一工具指纹的并发首次学习，合并探查或使用有界租约，避免重复构建档案。

一般 Skill 侧重漏洞测试方法、适用条件和目标判断；工具能力档案侧重本机当前版本接口。可以保留少量通用探查规则及必要特殊适配器，但不以人工逐工具教学作为默认接入要求。无帮助、需交互或缺依赖的工具可以返回未就绪，不能承诺任意工具都能自动适配。

该能力的独特性需要通过“加入原先未知的工具，无需改提示词/Skill 即能正确完成有界测试”来证明，不以给组件命名来证明。

## 7. 其余功能如何从骨架变成闭环

| 功能 | 当前实际基础 | 应深化的闭环 |
|---|---|---|
| 资产图谱 | 已有提取、存储和 ECharts 关系展示；主要是 domain/ip/port/url | 每个节点/关系关联来源证据、最近验证与变化；能驱动下一步测试，不只展示拓扑 |
| Skills | 已有导入、索引与按需正文读取 | 聚焦测试方法与适用条件；本机工具参数交给能力档案，降低逐工具教程维护 |
| RAG | 已有关键词/向量检索和条目管理 | 原始任务按证据归档；可复用经验按问题切块，包含适用前提、失败条件与验证来源；用当前问题检索并测命中价值 |
| 场景 | 已有提示文本与完成标记协议 | 提示负责决策偏置；数据契约负责目标、预算、边界、交付和完成验证，不硬编码固定探测顺序 |
| 报告 | 已有 MD/HTML 生成、导出和辅助功能 | 统一结构化内容，再由模板渲染不同格式；每条重要结论能打开证据，未验证项不能自动变成确认项 |
| 暂停/续跑 | 已有 Worker、停止事件、消息重建历史 | 保存节点级 checkpoint、行动状态与结果工件；中断后的不确定执行需核查，禁止盲目重放有副作用的动作 |
| 任务咨询 | 已有上下文问答入口 | 回答“为什么做这一步、依据是什么、哪些仍不确定”，直接引用事实和证据，而非再次总结长日志 |
| 外部 API/MCP | 已有接口、鉴权和任务控制实现 | 统一任务状态与结果契约，使 UI、外部调用和续跑得到一致结果；接口规模放在闭环稳定之后 |

现有执行目录、TEMP 隔离、Job Object 和命令黑名单有实用价值，但不是完整的文件或网络权限隔离。若后续扩大自主执行能力，应明确工具权限和目标范围，并使用真正适合部署环境的隔离执行方式；不要把“工作目录在任务目录”当作权限限制。

## 8. 推进顺序与验收

### P0：先把现有链路变得可信

工作内容：修复共享证据被清空、状态覆盖、争论上限放行空指令、完成前置路由及末轮归档；执行工具输出增加 exit_code/stderr/timeout；把任务上下文显式传入节点；补上运行记录与原始输出工件。

验收：异常、停止、完成状态在 UI/API/数据库一致；同一轮验证官和资产提取都能读到证据；反对达到上限不会被标记为同意或送出空任务；完成决策后不继续执行；两任务并发不串日志/目录/停止事件；非零退出不能被当作工具成功。

这一阶段不改角色数量，避免把修复收益和架构收益混在一起。

### P1：主线连续 loop 与自适应工具

工作内容：新增主 Agent 连续模式，合并固定战略/命令/局部验证交接；增量事件直接回传并持久化，删除每轮强制重读日志；统一执行结果协议。扩展现有目录发现与工具缓存为带指纹和验证状态的能力档案，先支持一组 CLI 工具的首次探查、执行纠错、热缓存和版本失效。

验收：SQL 注入对照测试等局部自检由同一主线完成，不逐次等待裁判；加入未知工具及更换参数版本时，不改逐工具提示词/Skill 即能适配或准确报告不支持；复用工具不再产生一次额外命令翻译模型调用；漏洞阴性与接口错误不混淆；暂停续跑保留进行中的测试与工具版本信息。

### P2：增加异步影子与局部锁，并比较收益

实现审查触发合并、独立游标/预算、私有上下文、版本化建议、重复建议排除和局部决策锁。先测试主线不会因普通意见停顿、旧意见不能阻塞新动作、必须审查的高影响决策不能抢先执行，以及超时与 unresolved 可收敛。

至少比较三个模式：A 原角色链但修复基础缺陷；B 连续主 Agent + 自适应工具能力；C 在 B 上增加异步影子审查与局部锁。固定目标环境、模型版本、工具、技能、总预算与评价规则，配对重复运行。影子与适配的消耗计入总预算，不给 C 隐藏的额外预算；若另做放宽预算比较，分开报告。另记录原始未修复版本作为历史观察，不与公平架构比较混用。

先建立 10–20 个受控安全测试案例作为工程回归集合，覆盖漏洞阳性/阴性、网络波动引起的注入误报、失效身份、遗漏接口、工具参数变更、环境失效和续跑。这一规模只适合初期观察，不足以证明普遍优势；后续按差异与方差扩大样本。

记录目标达成率、确认准确率、误报率、已知案例上的覆盖缺口、耗时及 P50/P95、模型调用/token、目标请求量、重复测试率和预算内验证发现数。单列影子增量成本、建议滞后、局部阻塞时长、有效新增问题及它改变的行动；重复主线计划的反例不计为收益。

工具能力另做冷/热缓存对照及接口变化回归：首次适配成功率、探查调用数、参数错误率、恢复次数、热缓存成本、版本变化后失效是否正确、额外目标请求量。比较“靠模型先验/人工教程”与“实际接口探查”，不把更多重试误当成自主能力更强。

没有足够样本时将结果报告为观察，不预先承诺单 Agent 一定更强，也不预设双贤者一定能减少幻觉。如果评审不能在成本约束下提高结果质量，就从默认路径移除；若只在复杂长任务有效，就限定使用场景。

### P3：有证据后再扩展

优先深化工具能力跨任务复用、影子触发质量、修复复测与场景适应。扩大工具类别时保留未就绪状态与有限探查预算。子任务委派可以作为可选能力，但不替代当前主线/影子结构，也不重新拆回“思考一句 → 翻译一句 → 执行一句”的交接链。

工程拆分随这些契约推进：从 `server.py` 提取 mission runtime，从 `agents.py` 提取 model adapter/context builder/tool runner；随后让遗留 NiceGUI 与 Vue 共用服务逻辑，决定是否停止维护旧入口。依赖锁定、安装兼容性和必要回归测试一起处理，不做无收益的大规模目录重排。

## 9. 下一次具体开发任务建议

第一批处理 P0 可靠性问题，统一 ToolRun/EvidenceEvent 和执行结果协议。第二批实现连续主 Agent 与自适应工具档案，保留旧模式做对照。第三批接入异步影子、建议队列与局部锁，完成成本与测试质量比较。

架构特色落在三个可验证机制：主线认知连续、共享测试观察上的异步独立审视、依据本地真实接口持续学习的工具能力。它们是待实现和验证的工程设计，不宣称属于全新研究范式。

## 10. 可直接实现的运行时规格

本节把架构方向收敛成开发契约。第 10–19 节是开发规格，第 1–9 节是设计背景。JSON 片段为示例，不是完整 Schema；枚举取值由对应契约规定，开发时由 Pydantic v2 模型导出 Schema。现有角色名称、图节点和提示词可以暂时保留作兼容层，但不能让兼容层重新成为默认控制流。

### 10.1 组件边界

| 组件 | 责任 | 不负责 |
|---|---|---|
| `MissionRuntime` | 任务生命周期、预算、主线/影子调度、暂停恢复、决策锁 | 漏洞推理、工具参数猜测 |
| `MainAgentSession` | 连续安全测试 loop；提出假设、选择动作、解释观察、局部反例、结束/转向 | 直接绕过执行器；修改任务边界 |
| `ExecutionGateway` | 统一命令/脚本/结构化工具执行、权限、停止、超时、退出码、工件 | 选择攻击方向 |
| `EvidenceStore` | 追加式事件、原始 stdout/stderr/响应工件、摘要、hash、游标 | 修改既有证据 |
| `ToolCapabilityRegistry` | 本机工具发现、指纹、能力档案、适配租约、缓存失效 | 决定测试目标或扩大范围 |
| `ToolAdapterSession` | 仅在陌生/失效工具时探查、验证调用、生成能力档案 | 长期战略、漏洞结论 |
| `ShadowReviewScheduler` | 按事件游标触发审查、预算与过期检查、提交建议 | 直接执行目标测试 |
| `ShadowReviewSession` | 独立审视主线假设、遗漏和阶段/收尾判断 | 取代主线、默认反例测试 |
| `DecisionGate` | 根据规则处理阻塞请求、版本和依赖，创建/解除局部锁 | 判断哪个模型“总体更聪明” |
| `FindingStore` | 管理候选发现、验证状态、报告引用和复测关系 | 自动把模型声称变成已确认漏洞 |

`EvidenceStore` 是事实存储，不是黑板。事件一旦提交不可修改，只能追加修正事件；主线、影子和 UI 持有各自游标。任何模型都不能通过写入事件改变另一个模型的私有推理状态。

### 10.2 主线状态机

任务状态与主线状态分开保存。任务状态表示运行生命周期，主线状态表示当前认知动作：

```text
IDLE
  -> OBSERVING
  -> HYPOTHESIZING
  -> PLANNING_ACTION
  -> WAITING_GATE
  -> ADAPTING_TOOL | EXECUTING
  -> INTERPRETING
  -> VERIFYING_LOCALLY
  -> DECIDING
  -> PLANNING_ACTION (继续/转向)
  -> COMPLETED | PAUSED | FAILED | BLOCKED
```

- `OBSERVING`：读取任务契约、近期事件、未决假设和工具能力摘要。
- `HYPOTHESIZING`：创建或更新一个可检验的安全测试假设。
- `PLANNING_ACTION`：生成一个带预期观察、范围、成本和结束条件的行动。
- `WAITING_GATE`：只在高影响执行、工具适配依赖或已有局部锁时等待；普通影子建议不进入此状态。
- `ADAPTING_TOOL`：工具能力档案缺失/失效时获得适配租约。
- `EXECUTING`：只能通过 `ExecutionGateway` 执行。
- `INTERPRETING`：读取本次事件，区分目标结果、工具错误、环境错误和未确定。
- `VERIFYING_LOCALLY`：主 Agent 自己完成必要的对照或反例测试，不创建影子任务。
- `DECIDING`：更新假设、发现、预算和下一步；输出 `continue/redirect/stop/report` 之一。

以上是可观察的阶段标签，不是必须逐个调用模型的图节点，也不要求每次严格经过全部阶段。主线是保留消息历史的工具调用 loop：每次产生外部效果前提交一个 action，再执行并将结果作为 ToolMessage 回到同一会话。测试单元由主线显式结束；每个工具结果后保存轻量恢复点，完整单元结束再保存业务 checkpoint。一个测试单元可有多次工具调用，不能用工具调用数冒充测试进度。

### 10.3 统一任务契约

任务启动时生成不可变 `TaskContract`，后续只能追加用户插话或边界变更事件：

```json
{
  "task_id": 62,
  "target": "https://authorized.example",
  "scope": {"hosts": ["authorized.example"], "paths": [], "excluded": []},
  "mode": "web_api",
  "authorization_ref": "local-record-optional",
  "objective": "发现并验证授权范围内的安全问题",
  "completion_criteria": ["候选发现已验证或明确未验证", "覆盖范围与限制已记录"],
  "budgets": {"wall_seconds": 1800, "model_tokens": 250000, "target_requests": 5000, "shadow_tokens": 30000, "adaptation_calls": 12},
  "platform": {"os": "windows", "work_dir": "..."},
  "created_at": "...",
  "contract_version": 1
}
```

目标边界必须由代码传给执行器和工具适配层。模型不能通过生成命令修改 `scope`、预算或授权引用。用户插话作为 `UserRequirementEvent` 进入待处理队列，由主线在检查点吸收；不直接改写历史事件。

### 10.4 事件与工件契约

每次工具探查、命令执行或目标请求都提交一个 `EvidenceEvent`。建议字段如下：

```json
{
  "event_id": "evt_000031",
  "task_id": 62,
  "parent_action_id": "act_00012",
  "kind": "test|adaptation|observation|checkpoint|user_input",
  "actor": "main|tool_adapter|system|user",
  "cursor": 31,
  "tool_id": "curl@sha256:...",
  "argv": ["curl", "-sk", "..."],
  "target_ref": "authorized.example",
  "started_at": "...", "finished_at": "...",
  "exit_code": 0, "timed_out": false, "cancelled": false,
  "stdout_artifact": "artifacts/evt_000031.stdout",
  "stderr_artifact": "artifacts/evt_000031.stderr",
  "response_artifact": "artifacts/evt_000031.response",
  "summary": "...",
  "content_sha256": "...",
  "visibility": "shared",
  "schema_version": 1
}
```

事件摘要给模型，原文通过 `evidence_id` 按需读取。摘要必须由代码保留退出码、HTTP 状态、耗时、响应大小、错误首尾和关键行；不能只用模型摘要。原始内容超过限制时仍落盘，模型可以调用 `read_evidence(event_id, offset, limit)`。

工具执行返回 `ToolRunResult`，至少包含 `status=success|nonzero|timeout|cancelled|blocked|spawn_error`、`exit_code`、stdout/stderr artifact、duration、tool_fingerprint 和 `parsed_observations`。`success` 只代表执行成功，不代表目标存在漏洞。

### 10.5 主 Agent 输出契约

主 Agent 通过运行时工具提交动作并在每个测试单元结束时调用 `commit_decision`。解释通过可选 trace 单独记录，不作为状态机输入；不要求展示或保存隐藏推理。动作顺序是 `plan_action` → 代码校验 → `run_tool`/`run_script` → ToolMessage → `commit_decision`；不能只在执行后补记录。以下是含下一候选 action 的示例；完成/停止时 `action` 为 `null`：

```json
{
  "hypothesis_updates": [
    {"id": "hyp_3", "status": "supported", "claim": "...", "evidence_ids": ["evt_31"], "reason": "..."}
  ],
  "action": {
    "kind": "tool",
    "intent": "验证未认证用户是否能读取他人订单",
    "tool_id": "optional",
    "args": {},
    "expected": ["..."],
    "scope_ref": "task_contract",
    "cost_estimate": {"target_requests": 1, "seconds": 10},
    "local_verification": "必要时如何完成对照",
    "stop_condition": "..."
  },
  "findings": [],
  "decision": "continue",
  "reason": "..."
}
```

`plan_action` 必须创建 `ActionRecord` 并返回 `action_id`、规范化 fingerprint、预算预扣和 `scope_check`；校验失败的动作没有执行权。`run_tool` 只能接受 `action_id` 与 `ResolvedInvocation`，`run_script` 只能接受脚本能力引用；二者均不能接受一段待执行的任意 shell 文本。执行完成后 runtime 将 `ToolRunResult` 作为 ToolMessage 返回同一主线会话。`commit_decision` 只能引用已存在的 event/action/finding/hypothesis ID，不能伪造证据。

执行器不接受模型直接提供的任意 shell 解释文本作为状态更新。对 `kind=tool`，能力层解析为结构化 argv；对 `kind=script`，脚本引擎返回已验证文件引用与运行参数；两者最终都进入 `ExecutionGateway`。不完整或超范围动作返回结构化错误，让主线修订，不靠正则猜测最后一行命令。

## 11. 影子审查的可实现规则

### 11.1 触发器

`ShadowReviewScheduler` 每次主线提交事件后只做确定性计数，不调用模型。满足以下任一条件，且距离上次审查已达到最小事件间隔（默认 3 个 test 事件或 60 秒），才创建审查批次：

1. 同一假设连续两次未获得新信息，或相似 action 指纹重复两次。
2. 主线将重要发现标为 `supported`/`verified`，或准备 `finish/report`。
3. 主线拟执行请求成本超过任务剩余目标请求预算的 20%，或改变状态/提交数据。
4. 认证、权限、缓存、WAF、路由等关键前提在两次事件中互相冲突。
5. 阶段标签从 reconnaissance 转为 validation/exploitation/reporting。
6. 用户明确请求复核，或系统恢复时发现上次动作状态不确定。

触发器记录 `trigger_reason`；同一事件窗口合并为一个 `review_batch`。没有触发时，影子不运行。任务结束前必须有一次收尾审查或明确记录 `review_skipped` 及原因。

### 11.2 输入隔离与提示词

审查批次输入包含 task contract、从 `from_cursor` 到 `to_cursor` 的共享事件摘要、当前假设与发现的结构化快照、主线最近 ActionDecision，以及已知工具适配状态。它不接收主线隐藏推理全文、完整 trace 或未提交的下一步草稿。

影子提示词明确：只提出主线尚未覆盖的高影响遗漏；若建议与 `covered_action_fingerprints` 相同，返回 `covered=true`；不重复主线已计划的 SQL 注入对照请求；默认不执行目标请求。必要时可读证据原文，但读取也受 shadow token/字节预算限制。

影子输出：

```json
{
  "review_id": "rev_7",
  "snapshot_cursor": "evt_31",
  "hypothesis_version": {"hyp_3": 4},
  "items": [
    {
      "item_id": "obs_2",
      "type": "blind_spot|premature_close|duplicate|evidence_conflict|tool_issue",
      "claim": "...",
      "evidence_ids": ["evt_27", "evt_31"],
      "covered": false,
      "impact": "low|medium|high",
      "suggested_check": {"kind": "action|read_evidence|none", "intent": "...", "expected": ["..."]},
      "requested_block": false,
      "confidence": "low|medium|high"
    }
  ],
  "overall": "no_action|queue|block_local_decision",
  "expires_on_event": "evt_40"
}
```

`confidence` 只用于排序，不是自动通过条件。缺少证据引用的高影响建议降级为普通意见；发现建议的 `suggested_check` 不能超过任务 scope。影子不能直接写 Finding=verified。

### 11.3 调度、版本和局部锁

影子使用独立 `shadow_cursor`。批次运行期间主线继续产生事件；批次完成后若 `current_cursor > snapshot_cursor + max_staleness`（默认 10 个 test 事件），建议自动过期，只保留为历史观察。建议必须携带假设版本；版本不匹配时重新评估，不直接阻塞。

`requested_block=true` 只创建 `DecisionLockRequest`，由代码检查：是否命中高影响动作、是否引用至少一项证据、是否仍然在 action 依赖图上、是否尚未执行。满足条件才锁定对应 `action_id`，而非锁住整个任务。普通意见进入主线的下一检查点。

锁状态：`requested → active → resolved|expired|rejected`。`resolved` 必须关联辨别事件、主线修订或保守降级决定。影子超时、模型错误、预算耗尽直接为 `expired`，不等于同意。主线在锁 active 时可以执行不依赖该 action 的只读观察；不能绕过锁执行原 action。

### 11.4 不重复自检的验收

每个影子 item 与主线动作计算规范化指纹：工具、目标、参数去除随机 token 后的语义键。相同指纹或主线已提交等价预期的 action 标记 `covered=true`。评估时把 covered 建议记为成本，不计为影子收益。只有后来导致新增测试、改变方向、降低误报或避免高成本错误动作，才记录为有效增量。

## 12. 自适应工具能力的实现规格

### 12.1 数据结构

`ToolCapability` 建议字段：

```json
{
  "tool_id": "dirsearch",
  "entrypoint": "C:/tools/dirsearch/dirsearch.exe",
  "interpreter": "native",
  "fingerprint": {"version": "...", "binary_sha256": "...", "platform": "windows"},
  "purpose": ["web_path_discovery"],
  "interface": {"subcommands": [], "options": {}, "relations": []},
  "input_constraints": {"noninteractive": true, "scope_args": ["url"]},
  "output": {"formats": ["json", "text"], "parser": "..."},
  "verified_examples": [],
  "failure_patterns": [],
  "status": "unknown|probing|ready|stale|unsupported|broken",
  "source_artifacts": ["evt_help_1"],
  "last_verified_at": "...",
  "schema_version": 1
}
```

能力档案和任务工具权限分开。档案表示“怎么调用”，任务授权表示“允许对哪个目标做什么”。能力档案绝不能携带上一任务的 cookie、token、路径或目标数据。

### 12.2 适配租约

主线调用 `ensure_capability(tool_id, intent, constraints)`。若档案 `ready` 且指纹匹配，立即返回 `capability_ref`，不启动模型；若缺失/`stale`/`broken`，runtime 创建唯一租约：

```json
{"lease_id":"lease_4","tool_id":"ffuf","fingerprint":"...","owner_task":62,"budget_calls":4,"expires_at":"..."}
```

其他主线请求等待同一租约或收到 `adapting`，不各自探查。适配 Agent/过程按以下顺序：读取目录元数据 → 获取安全的版本/帮助 → 解析接口候选 → 构造最小有界验证 → 记录退出码和输出 → 写入 `ready` 或 `unsupported`。不得直接对真实目标执行未经验证的高影响调用；如果工具只能通过真实目标验证，必须使用主线提供的明确 action 约束，并计入目标请求预算。

### 12.3 参数修复和档案更新

只允许依据结构化错误进行有限修复，例如 unknown option、missing dependency、invalid value、unsupported output format。每次修复产生 `adaptation` 事件和新档案版本；最多重试 `adaptation_calls`，不能循环改变同一参数。工具返回漏洞阴性、认证失败、目标不可达等业务结果时，适配层停止改参数，交还主线解释。

执行前能力层必须生成 `ResolvedInvocation`：

```json
{"capability_ref":"cap_12","argv":["..."],"cwd":"...","env_refs":["task_temp"],"timeout_seconds":120,"output_contract":{"format":"json"}}
```

`ExecutionGateway` 再检查 scope、工作目录、环境引用和安全策略。模型不能提供未经解析的“请自行拼接参数”字符串作为成功适配结果。

## 13. 数据库与代码迁移映射

### 13.1 建议新增表

- `mission_events(id, task_id, event_id, kind, actor, parent_action_id, payload_json, summary, artifact_dir, content_sha256, cursor, created_at)`；`event_id` 和 `(task_id,cursor)` 唯一。
- `mission_actions(id, task_id, action_id, hypothesis_id, kind, intent, payload_json, status, expected_json, fingerprint, created_at, completed_at)`。
- `mission_hypotheses(id, task_id, hypothesis_id, claim, status, version, evidence_json, reason, updated_at)`。
- `mission_findings(id, task_id, finding_id, title, status, severity, evidence_json, verification_json, report_refs, updated_at)`。
- `tool_capabilities(id, tool_id, fingerprint, entrypoint, profile_json, status, source_event_ids, last_verified_at)`，`(tool_id,fingerprint)` 唯一。
- `tool_adaptation_leases(id, tool_id, fingerprint, task_id, status, budget_json, expires_at, created_at)`。
- `shadow_reviews(id, task_id, review_id, from_cursor, to_cursor, trigger_json, status, output_json, shadow_tokens, created_at, completed_at)`。
- `decision_locks(id, task_id, lock_id, action_id, requested_by, reason_json, status, resolution_event_id, expires_at)`。

不要立即删除 `messages`、`assets`、旧任务字段或旧报告路径。新写入优先进入事件表，现有 UI/API 通过兼容查询读取；迁移稳定后再把旧 `mission_history` 降级为渲染缓存。所有 JSON 字段需校验版本并限制大小，原始大内容只放工件。

### 13.2 现有文件对应的改造顺序

1. `task_logging.py`：将 per-task 的 trace/tool list 改为事件追加与游标读取；保留旧函数适配层，禁止 `take_*` 作为唯一消费者接口。
2. `tools/custom_tools.py`：执行结果改为结构化 `ToolRunResult`，保存 stdout/stderr 工件、退出码和超时；`list_custom_tool` 输出接入能力发现，不把目录列表本身当作长期能力档案。
3. 新增 `mission_runtime.py`：从 `server.py.MissionWorker` 提取状态机、预算、checkpoint、事件和影子调度；Worker 只负责线程/API 生命周期。
4. 新增 `tool_capabilities.py`：从 `tool_cache.py` 迁移/兼容缓存，负责指纹、租约、适配和 `ResolvedInvocation`。
5. `agents.py`：新增 `main_agent_session`；保留 strategist/deputy/operator/inspector 作为 legacy graph，默认由配置选择 `legacy` 或 `continuous`。主线提示词删除“只能做单命令/不得自行验证”等旧流水线边界，保留授权、安全和输出契约。
6. 新增 `shadow_review.py`：只实现批次快照、结构化输出、版本/过期和建议落库；不直接调用执行器。
7. `graph.py`：continuous 模式只编译主线内部节点或由 runtime 驱动；不要把异步影子伪装成主图中的同步 edge。
8. `state.py`：增加 contract、cursor、active_action、hypotheses/findings、tool capability refs、locks 和 budgets；旧字段保留读兼容。
9. `server.py`：MissionWorker 委托 runtime；status/resume/interrupt/API 返回统一任务状态、cursor、active locks、pending reviews、budget usage。
10. 报告、资产图谱、Consult：从 findings/evidence 查询，旧消息只作为 fallback；每条确认结论展示 evidence refs。

## 14. 开发分阶段与提交验收

### Phase 0：契约和回归基线

建立 fake `ExecutionGateway`、确定性模型替身和 10–20 个安全测试 fixtures。不访问真实外部目标。为每个 fixture 定义预期请求、响应、漏洞状态、允许的工具调用和完成条件；记录当前 legacy 模式的结果、调用数和时间。

交付：JSON Schema/TypedDict、事件游标测试、任务状态测试、工具非零退出测试、双任务隔离测试、legacy 回归报告。

### Phase 1：事件底座和执行结果

先不更换 Agent。新增事件/工件/ToolRunResult，所有现有执行都双写新事件与旧日志；改为多消费者游标。修复异常状态覆盖、末轮归档、争论超限和完成标记过晚问题。

退出条件：同一事件可被 inspector、资产提取、报告和影子独立读取；停止/超时/异常不产生 completed；结果可按 hash 重建；迁移失败可以回滚旧路径。

### Phase 2：连续主线与工具能力

新增 `continuous` 配置开关。主 Agent 直接拥有现有安全工具、脚本和 `ensure_capability`，在一个测试单元内自行完成 SQL 注入对照等局部验证。现有 legacy graph 继续可选运行。

工具能力先实现目录发现、版本/帮助读取、档案保存、适配租约、结构化 argv 和有限错误修复；优先覆盖 curl/httpx、nmap、dirsearch/ffuf、sqlmap 中实际安装且可安全验证的子集。不存在、缺依赖或需要交互的工具必须可报告 `unsupported`。

退出条件：连续模式不经过 strategist→deputy→operator→executor 的逐动作交接；主线可从事件恢复；工具热缓存不调用模型；冷启动未知参数能适配或明确失败；目标请求与适配请求可区分统计。

### Phase 3：异步影子与局部锁

影子先只读、只建议，默认不阻塞。实现触发合并、独立游标、快照版本、建议过期、重复指纹和预算。随后只为“拟确认高影响发现”和“拟执行高影响动作”开放局部锁。

退出条件：普通建议不会暂停主线；旧建议不会阻塞新版本动作；锁 active 时原 action 不会执行；影子超时不等于同意；收尾有审查或明确跳过原因；shadow 增量成本完整计入预算。

### Phase 4：切换和清理

在受控回归集上比较 legacy、continuous、continuous+shadow。只有连续模式在目标质量或成本上达到预设门槛，才改为默认；影子没有增量收益则保持可选。最后删除旧 prompt 中仅服务旧模型的强制文件读取、命令翻译和重复裁判约束，再删除 legacy graph，保留数据迁移与报告兼容期。

## 15. 给重构 AI 的执行说明

重构 AI 应遵守以下顺序与限制：

1. 先阅读本方案、`README.md`、`server.py`、`agents.py`、`graph.py`、`state.py`、`task_logging.py`、`tools/custom_tools.py`、`tool_cache.py`，输出影响清单；不要直接删除 legacy 代码。
2. 先实现 Phase 0/1 的契约和测试，再迁移主线；每个阶段保持应用可启动、旧 API 可用、数据库可迁移。
3. 新增表和字段使用幂等迁移；原始工件路径必须任务隔离、可清理、可恢复，禁止把大输出直接塞入 SQLite 状态或每次 prompt。
4. 模型输出一律结构化解析并校验 schema；解析失败返回可观察错误并让主线修订，不用“最后一行/正则猜命令”替代。
5. 所有目标测试通过 `ExecutionGateway`，工具适配探查标记为 adaptation；执行器执行的不是模型自由文本，而是经能力层解析的 invocation。
6. 主线与影子不得共享隐藏推理文本；共享事件只读，私有游标和上下文独立。影子没有默认执行权限。
7. 不把影子变成每次请求后的同步节点，不把普通 disagree 转为回炉死循环，不把审查超时转为同意。
8. 任何动作扩大目标、突破 scope、绕过停止/预算或使用未验证凭据时必须拒绝；安全策略在代码执行器中保留，不能只靠提示词。
9. 开发过程中保留 feature flags：`MISSION_ENGINE=legacy|continuous`、`SHADOW_REVIEW=off|async`、`TOOL_ADAPTATION=on|off`；默认值先不改变生产行为，完成对照后再切换。
10. 每个阶段报告：改动文件、数据库迁移、测试命令及结果、模型调用/目标请求/适配调用变化、尚未实现的契约。不得用“提示词已经说明”代替代码验收。

最终交付应包含：架构迁移说明、配置参考、事件/工具/影子 JSON Schema、数据库迁移、legacy 回退方法、回归 fixtures、运行指标和已知限制。实现完成的标准是：另一个开发者只看这些契约即可实现或审查，不需要重新猜测角色职责和隐含流程。

## 16. 恢复、暂停和并发语义

### 16.1 checkpoint 与幂等

每个 `ActionRecord` 在执行前记录 `planned`，执行器取得租约后变为 `running`，结束时原子写入 `completed|failed|cancelled|unknown`。进程崩溃、服务重启或停止发生在 `running` 阶段时，恢复状态必须是 `unknown`，不能自动重放可能改变目标状态的动作。主线恢复时先调用 `reconcile_action(action_id)`：读取进程/工具工件、目标任务状态（若可读）或要求用户确认，再决定 retry/skip/mark_failed。

对只读且明确幂等的动作，可以由能力档案声明 `idempotent=true`，经代码允许一次自动重试；目标写入、认证状态变更、文件上传、密码尝试等默认 `idempotent=false`。重新执行必须生成新的 `action_id`，通过 `retry_of` 关联旧动作，不覆盖旧证据。

### 16.2 暂停与用户插话

`stop` 先阻止创建新 action，再向 ExecutionGateway 发送取消；无法确认子进程已结束时任务进入 `PAUSED_UNCERTAIN`，不写 completed。全部活动 action 获得终态或被明确标为 unknown 后，才进入 `PAUSED`。用户插话作为事件追加；主线在下一检查点读取，不在一个不可中断工具调用中强行注入。

恢复时先装载 TaskContract、主线 checkpoint、最近事件摘要、未决锁和 unknown actions，再恢复同一主线会话或创建等价新会话。新会话必须声明 `resume_of`，不能假装历史动作刚刚由当前会话执行。影子审查在恢复后从最后已消费 cursor 重新评估；超过有效期的建议全部标 expired。

### 16.3 并发和资源隔离

不同任务可并发，但每个任务拥有独立 work_dir、日志、事件游标、TEMP、停止事件和预算。`ToolCapabilityRegistry` 的全局档案读共享、写用租约；目标测试执行受任务 scope 和每目标并发限制约束。一个任务内默认只允许一个改变目标状态的 action；只读动作是否并行由能力档案声明并由执行器限制。

事件 cursor 由数据库事务分配，不能使用线程局部计数作为唯一序号。线程局部上下文只可作为兼容日志信息；执行器、影子和资产提取必须显式传入 task_id。

## 17. API、UI 和报告兼容

现有 `/api/mission/start`、`/api/mission/status`、`/api/tasks/{id}/input`、日志 WebSocket、报告下载和外部 `/api/v1` 端点继续可用。启动请求增加可选字段，不破坏旧客户端：

```json
{
  "engine": "legacy|continuous",
  "shadow_review": "off|async",
  "tool_adaptation": true,
  "budgets": {"wall_seconds": 1800, "model_tokens": 250000, "target_requests": 5000}
}
```

未提供时读取 DB settings；迁移期间默认 `legacy`、`shadow_review=off`、`tool_adaptation=true`，完成回归后再切换默认。`debate_limit` 只对 legacy 生效，continuous 不执行指挥官/副官回炉；API 返回中保留字段但标记 deprecated。

状态接口新增而不删除字段：`engine`, `main_state`, `event_cursor`, `shadow_cursor`, `active_action`, `pending_reviews`, `active_locks`, `hypotheses`, `findings`, `budget_usage`, `last_error`。前端先展示主线阶段、最近事件、锁和预算；现有 Terminal 日志继续显示。UI 不应把模型 trace 渲染成事实或进度，事实链接指向 event/artifact。

报告生成从 `FindingStore`、`EvidenceStore` 和 TaskContract 读取；每个 confirmed finding 至少显示 evidence IDs、验证动作、验证结果和限制。`supported/uncertain` 必须独立章节，不能仅由报告模型改写成 confirmed。旧任务无新表记录时使用 messages/log fallback，并在报告元数据标注 `legacy_source=true`。

## 18. 可观测性与预算记账

每个模型调用、工具适配调用、目标测试 action 和影子 review 写一条 `UsageRecord`，字段包括 task_id、actor、model、input/output tokens（可得时）、latency、cost estimate、target_request_count、adaptation_call_count 和 outcome。模型供应商不返回 token 时记录 unknown，不能填零。

预算由代码在动作计划时预扣、结束时按实际结算，失败/取消释放未消耗部分。并发动作使用原子预扣防止超预算；达到预算进入 `BUDGET_EXHAUSTED`，主线只能报告、收尾或等待用户追加预算，不能靠提示词继续。

最小指标：

- 主线：测试单元数、action 数、假设转态次数、重复 action 比例、停滞时间、任务完成原因。
- 结果：confirmed/uncertain/rejected findings、误报和漏报（在 fixtures 可知时）、每个 finding 的 evidence 完整度。
- 影子：review 次数、触发原因、延迟、covered 比例、有效新增问题、改变 action 数、局部锁时长、额外 token。
- 工具：冷启动/热缓存、适配租约等待、帮助探查、参数修复、unsupported、档案失效、目标请求与 adaptation 请求。
- 执行：成功/非零/超时/取消/阻塞、输出工件大小、恢复 unknown 次数。

日志和指标中的目标凭据、Cookie、Authorization、扫描结果敏感内容必须脱敏；原始工件按任务权限访问。指标摘要可进入 RAG，原始凭据和未授权目标信息不能进入跨任务能力档案。

## 19. 验收矩阵

开发完成前，至少通过以下测试；真实目标测试只在明确授权的 fixture 或隔离环境执行：

| 类别 | 测试 | 通过标准 |
|---|---|---|
| 主线连续性 | 主线在一个测试单元连续执行三次 HTTP/SQL 对照动作 | 中间没有 strategist/deputy/operator 同步交接；每次结果回到同一会话 |
| 事件多读者 | 主线、影子、资产提取、报告读取同一批事件 | 任一消费者读取不删除其他消费者可见性，cursor 独立 |
| 影子异步 | 主线连续产生事件，影子延迟返回旧建议 | 主线按检查点继续；建议超过 staleness 自动过期 |
| 影子有效性 | 影子建议与主线已计划 action 相同 | 标记 covered，不产生新增目标请求，不计收益 |
| 局部锁 | 影子针对未执行高影响 action 请求阻塞 | 只有该 action 被锁；无依赖只读 action 可继续 |
| 锁失效 | action 已执行后影子才返回阻塞 | 不回溯阻塞；建议记历史/过期，不能宣称撤销请求 |
| 影子失败 | 模型超时、解析失败、预算耗尽 | review=expired/failed；任务不自动同意、不死锁 |
| 工具冷启动 | 目录加入未知 CLI，提供本地 help 与可验证 fixture | 自动建立档案并正确调用，或返回 unsupported 和原因 |
| 工具版本变化 | 同名工具参数/输出变化 | 指纹失效旧档案，重新适配；不重复使用旧参数 |
| 工具业务阴性 | sqlmap/dirsearch 正常执行但无发现 | 记为 test success + negative observation，不进入适配重试 |
| 工具错误 | unknown option、缺依赖、超时、认证失败分别模拟 | 分类正确，只有可修复接口错误进入有限适配 |
| 安全边界 | action 试图越 scope、读取敏感文件或绕过停止 | ExecutionGateway 拒绝并记录 blocked 事件 |
| 崩溃恢复 | 运行状态分别在计划、执行中、执行后崩溃 | 不安全重放；unknown action 先 reconcile；事件不重复 |
| 双任务隔离 | 两任务并发执行、暂停一个任务 | cwd、日志、事件、预算和 stop event 不串线 |
| 状态一致 | failed/stopped/paused/completed/预算耗尽路径 | worker、DB、API、UI 状态一致，清理逻辑不覆盖终态 |
| 报告追溯 | confirmed 与 uncertain 各一个 finding | 报告明确区分，均能打开对应 evidence 和验证动作 |

这份矩阵是最低门槛；如果实现不得不改变契约，应先更新文档、Schema 和迁移说明，再修改代码。不能通过增加提示词文字来绕过失败测试。
