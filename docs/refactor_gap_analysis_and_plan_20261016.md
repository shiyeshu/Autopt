# AutoPT 重构差距排查与后续实施方案

> 排查日期：2026-10-16  
> 范围：Agent loop、任务入口、工具能力、轮次预算、日志、资产图谱、报告与风险评级  
> 结论性质：基于当前代码、数据库和 `task_65`/`task_66` 实际产物的工程方案，不把设计文档或离线测试数量当作已交付功能。

## 1. 结论

这次重构目前是“新后端骨架已经存在，但生产入口仍走旧链路”。连续主线 `continuous_agent.py`、运行时和影子审查模块已经加入代码库，然而任务页面没有传 `engine`/`shadow_review`，后端默认值仍是 `legacy`。因此用户实际看到的 strategist、deputy、operator、executor、inspector 和旧提示词，是当前实现的真实结果，不是错觉。

工具能力模块也没有形成闭环：`tool_capabilities.py` 能建立指纹和适配租约，但生产 Agent 没有调用 `ensure_capability()`；数据库中的 `tool_capabilities` 记录数为 0。任务仍然通过 `list_custom_tool` 列目录、阅读 README、猜参数。`tool_cache.py` 缓存的是通用 wrapper 和调用预览，不能代替 httpx、nmap 等实际工具的版本化参数档案。

报告问题同样是数据边界问题。`task_66` 的报告把公开注册页推断成“可批量注册”，把 CORS 未验证组合、缺少 CSP/X-Frame-Options、shop 的 502/nginx 等分别列为中低危；同时报告把编排失败和脚本准备混入目标结论。当前 `mission_findings` 为空，报告模型直接从完整历史自由提炼，代码没有强制“证据—候选—验证—发现”的门槛。

目标不是再增加一组角色，而是让同一条可恢复主线拥有明确的任务契约、工具能力目录、结构化证据和受预算控制的验证流程。旧 graph 保留为兼容回退，不能继续作为默认用户路径。

## 2. 已核实的差距与证据

| 领域 | 现状证据 | 直接后果 | 处理优先级 |
|---|---|---|---|
| 新 Agent loop 未成为入口 | `web/src/views/MissionView.vue` 的 `startMissionPayload()` 只发 `target/max_rounds/project_id/scene_id/debate_limit/task_title`；`server.py:1202` 的 `MissionStartReq.engine` 默认 `legacy`；续跑 `server.py:1451` 也未保留 engine/shadow | 新主线代码存在但用户任务仍进入旧五角色 graph | P0 |
| 提示词和角色仍旧 | `agent_manager.py` 的内置角色仍是 strategist/deputy/operator/inspector；operator 仍要求先查目录和说明；旧提示词还引用已移除的内置 HTTP 工具 | 空谈、重复交接、猜参数和谏言回炉 | P0 |
| 谏言 UI 未随架构变化 | 页面仍显示“谏言上限(次)”，`debateLimit=3`；设置页仍主要配置四个旧角色和 HTML_REPORTER | 用户无法理解当前引擎，也无法配置新主线/影子审查 | P1 |
| 工具目录未预索引 | `tool_capabilities` 当前记录数为 0；生产代码没有 `ensure_capability()` 调用 | 每个任务重新 `ls`、猜目录和参数，错误调用占用上下文和时间 | P0 |
| 工具知识来源污染 | `task_66` 注入了 `skill_c0u444`，引用 `userData/mopmonk_tools`、Unix 命令和另一应用路径；当前项目实际是 Windows `aptools` | Agent 得到错误路径和平台参数，无法区分通用技能与本机能力 | P0 |
| 轮次预算混在一起 | `_run_continuous()` 在每个 unit 开始时递增 `budget_usage["rounds"]`；shell 工具固定 `request_kind=target`；准备、修复和目标请求没有独立预算 | PS1 修复、帮助查询和工具适配会挤占目标测试轮 | P0 |
| 报告被 Agent 自行安排 | 统一 `_finalize_report()` 已在循环外，但模型可在测试单元内生成 `r10_report.md` 等收尾动作 | 额外消耗一个测试 unit，轮号还出现 R1–R10 与系统计数不一致 | P0 |
| 控制台泄漏任务数据 | `tools/custom_tools.py`、`tools/system_tools.py` 和遗留 builtin tool 直接 `print` 命令、路径、HTTP/DNS 结果 | 终端噪音、可能泄露敏感参数，且多任务输出互相混杂 | P1 |
| 资产图谱不是证据图谱 | 资产提取只从 execution stdout 正则提取；脚本落盘文件不一定进入资产；图组件只建 domain/ip/port/url，端口按值全局去重 | 图上有数量但缺少来源、关系和验证状态；进度条只是 `current_round/max_rounds` | P1 |
| findings 没有结构化闭环 | `mission_findings` 当前为空；`validate_main_decision()` 只检查 id/evidence_ids 类型；报告模型读取完整历史并写 MD/HTML | 平台故障会被写成目标发现，严重性和“已验证”由模型自由决定 | P0 |

已读取的主要实证文件：

- task 65 报告：脚本引擎未返回路径、工具清单路径错误等我方故障被写入“发现详情”。报告为本地运行产物，不随仓库发布。
- task 66 报告：第一轮 `httpx -paths` 不支持，第二轮 PS1 有 35 个语法错误；后续才通过 curl 获得 HTTP 数据。报告为本地运行产物，不随仓库发布。
- `data/autopt.db`：`task 65` 的 `current_round=0`、`task 66` 的 `current_round=9`；`tool_capabilities=0`、`mission_runtime=0`、`mission_findings=0`。

## 3. 目标架构

```mermaid
flowchart LR
  UI[任务创建/续跑 UI] --> TC[TaskContract
  scope + engine + budgets]
  TC --> MAIN[MAIN continuous session]
  TC -.可选.-> SHADOW[SHADOW review
  只读事件游标]
  MAIN --> INTENT[结构化 intent/action]
  INTENT --> CAT[Tool Capability Catalog
  SQLite 权威档案]
  CAT --> GW[ExecutionGateway
  argv 校验 + scope + timeout]
  GW --> EV[Evidence/Event store]
  EV --> ASSET[资产与覆盖状态]
  EV --> VERIFY[验证规则与 finding 状态机]
  VERIFY --> REPORT[独立报告阶段]
  ASSET --> UI2[进度与资产图谱]
  EV --> LOG[任务日志/服务器概要]
```

主线只提交结构化意图和工具调用，不生成自由 shell 字符串来猜参数。能力目录返回短描述、入口、平台、版本、已验证 schema 和示例；原始 README/help 只在需要时按引用读取。目标测试必须通过 gateway，适配探查与目标请求分别记账。影子审查只能读取事件快照，不能隐式执行或把一次 disagree 变成同步回炉死循环。

## 4. 分阶段实施

### Phase 0：契约、数据迁移和回归基线（先做）

1. 为任务增加持久字段：`engine`（`continuous|legacy`）、`shadow_review`、`effective_config_json`、`task_contract_json`、`test_budget_json`、`report_status`。创建任务时保存最终生效值；续跑、服务重启和历史查看都从任务记录恢复，不能回落到接口默认值。
2. 固化 `TaskContract`：目标和授权范围、允许动作、禁止动作、目标侧请求预算、准备/适配/修复预算、总 wall-clock、停止条件和报告策略。工具注册本身不授予新的目标范围；子域也不能由模型自动扩大范围。
3. 扩充事件契约：`ActionRecord`、`ToolRunResult`、`EvidenceEvent`、`Hypothesis`、`FindingCandidate`、`Finding`。事件必须有 `task_id`、actor、阶段、父 action、来源和内容 hash。
4. 先建立本地隔离 fixtures：成功、非零退出、超时、403、空响应、脚本语法错误、疑似漏洞但验证失败等场景。记录 legacy 与 continuous 的工具调用数、目标请求数、适配调用数、模型调用数和完成状态。

退出条件：任务状态、停止/超时/异常、续跑、事件游标和多任务隔离都有回归测试；旧任务可读、可暂停、可回退，不能用“已有 45 项测试通过”替代这些验收。

### Phase 1：让 continuous 成为实际用户入口

1. MissionView 增加“执行引擎”选择，默认 `continuous`；`legacy` 放到高级兼容选项。增加“影子审查：关闭/异步”，并在任务详情显示 effective config。
2. `startMissionPayload()`、续跑 API、外部 API 和数据库全部传递并保存 engine/shadow；同一任务续跑不得切回 legacy。
3. continuous 主线使用一个可恢复 session。每个测试单元从 checkpoint、最近事件摘要和未决 action 恢复；不能每轮仅截取历史后假装是同一会话。
4. MAIN 的工具仅保留结构化执行、目录索引查询、按需 schema 查询和任务工作目录读写。移除旧提示词中“只能生成命令、不能验证、必须先查目录”等边界；删除过期的内置 HTTP 工具描述。
5. legacy graph 保留 feature flag 和回退路径，但不再与 continuous 共用模糊的“当前轮次”字段。

退出条件：新建任务日志只出现 MAIN（以及明确开启的 SHADOW）；日志、API 状态和 UI 都显示 `engine=continuous`；服务重启/续跑仍保持该值；对照任务可明确选择 legacy。

### Phase 2：工具能力目录和自动发现

#### 2.1 三层目录模型

SQLite 的 `tool_capabilities` 作为执行权威，建议字段包括：

- `tool_id`、`entrypoint`、`wrapper`、`platform`、`arch`、`interpreter`、`dependencies`；
- `fingerprint`（文件 hash/size/mtime、wrapper hash、解释器及依赖版本）；
- `version`、`status`（`discovered|adapting|ready|unsupported|stale|failed`）；
- `purpose`、`subcommands`、`options_schema`、`constraints`、`verified_examples`；
- `last_probe_at`、`probe_exit_code`、`probe_artifact_id`、`error_code`。

目录分三层提供给模型：

1. **索引层**：工具名、绝对入口、平台、用途短描述、状态、版本和 schema 引用，任务每次可直接注入。
2. **能力层**：经本机验证的子命令、参数类型/必填项、互斥关系、超时和已验证示例，按需读取。
3. **原始层**：README、`--help`、`--version` 输出和探查工件，仅在适配或人工诊断时读取；RAG 只作为辅助检索，不能覆盖 SQLite 执行规范。

#### 2.2 设置工具目录时的发现作业

保存 `TOOLS_ROOT_DIR` 后创建后台 discover job，状态可在 UI 查看。流程为：

1. 静态扫描文件名、扩展名、签名和 README，识别候选入口；不直接执行目录中的所有 exe，避免运行安装器、卸载器或未知程序。
2. 对白名单入口在独立进程中有界执行 `--version`/`--help`，限制超时、输出大小、环境变量和工作目录；不带目标、不读取凭据。
3. 解析出参数草案并保存原始工件，初始状态为 `adapting`；只有通过确定性本机 fixture 或无目标安全验证的选项才标记 `ready`。
4. 记录失败和不支持原因；非零退出不能写入成功缓存。指纹变化、权限变化、wrapper/解释器变化时标记 `stale` 并增量刷新。
5. 复杂工具采用渐进学习：先保存版本和最小安全调用，再由真实任务反馈补充 schema，不承诺一次摸清所有参数。

`list_custom_tool` 改成查询目录索引/能力引用，不能把每次目录列表当作能力学习。`execution_tool` 接受结构化 argv，经工具档案校验后使用 `shell=False`；原始字符串仅保留兼容通道并默认拒绝不符合 schema 的调用。

#### 2.3 技能与路径隔离

技能记录必须有 `source_app`、版本、平台、根目录参数和适用项目。运行时优先使用本机能力档案；通用技能中的 `userData/mopmonk_tools`、Unix `/dev/null` 等路径不能直接注入 Windows AutoPT 任务。旧技能迁移时做冲突标记和失效处理，禁止把过期示例当成已验证参数。

退出条件：同版本第二个任务不再重复 `ls`/`--help`；错误 flag 不会进入目标执行；不支持的版本明确返回 `unsupported`；工具适配调用不计入目标测试请求。

### Phase 3：预算、轮次和报告调度

把当前单一 `rounds` 拆成以下计数，并在 API/UI 中分别展示：

| 计数 | 是否消耗测试单元 | 说明 |
|---|---:|---|
| `model_calls` | 否（受总调用/token预算限制） | 主线决策、结构化解析 |
| `catalog_calls` | 否 | 查询能力档案、有限 help/version |
| `repair_calls` | 否 | 本地脚本修复和语法校验，有独立上限 |
| `adaptation_calls` | 否 | 工具参数探查，有独立上限和超时 |
| `target_requests` | 否 | 真实目标请求数，按 gateway 事件统计 |
| `test_units` | 是 | 一个假设/目标、预期、实际观察和停止条件闭环 |
| `report_runs` | 否 | 任务结束后只执行一次，独立于测试预算 |

规则如下：

- 主线必须在每个 unit 开始时声明 hypothesis、expected、stop condition；只做本地准备不能递增 `test_units`。
- 一条 shell 命令可以包含多个请求，不能把 shell tool call 当作目标请求数；gateway 按实际结构化请求或工具回执计数。
- 脚本生成采用短请求、静态语法校验和固定最大修复次数；超过 repair budget 就记录 `blocked_by_tooling`，转向或结束，不继续耗尽测试单元。
- 达到最大测试单元、提前满足停止条件、用户停止或目标侧阻断后，先冻结证据，再由系统调度一次报告；MAIN 不得调用报告写入工具，不得在测试循环内自行生成 `rN_report.md`。
- 报告模型只能读结构化 evidence/finding/coverage/diagnostic 数据，不能执行目标工具；报告失败可重试报告阶段，不重跑目标测试。

退出条件：十个测试单元只代表十个目标测试闭环；本地修复不会增加该数；报告一次且计数为零；状态页能解释“准备/适配/修复/目标测试/报告”各自消耗。

### Phase 4：证据、验证和风险评级

采用不可跳过的状态机：

```text
Observation -> Hypothesis -> VerificationPlan -> VerificationResult
    -> ConfirmedFinding / Refuted / Uncertain / Informational
```

每个 `Finding` 必须包含：目标资产、证据事件 ID、复现条件、验证动作及结果、影响依据、置信度、严重性、限制和修复建议。没有验证事件只能是 `candidate` 或 `uncertain`，不能出现在“已确认漏洞”列表。平台诊断、工具失败、覆盖限制单独存为 `diagnostic`，不能进入目标 findings。

报告生成使用代码校验后的结构化数据：

- `confirmed findings`、`informational observations`、`coverage limitations`、`platform diagnostics` 四个区块分离；
- 目标报告不显示 AutoPT 本机路径、脚本引擎故障和内部 agent 对话；需要审计时放到内部诊断附录；
- 报告中“零已确认漏洞”是摘要状态，不创建一个名为“漏洞发现为 0”的漏洞条目；
- 未执行 POST、鉴权、写入或被 WAF 阻断时，明确写“未验证”，不能据此宣称安全或漏洞存在。

针对 `task_66` 的六项报告结论，规则应为：

| 原报告结论 | 新分类与最低证据 |
|---|---|
| 商户注册页在 sitemap 中 | `informational/attack-surface`；必须实际验证短信/验证码、频率限制、会话和业务状态后，才可讨论批量注册风险 |
| `ACAO: *` 与 `ACAC: true` | `candidate`；需从受控攻击源携带目标会话，证明敏感响应可被跨域读取，不能用“假设 Origin 反射”确认 |
| 缺 CSP | 默认 `hardening observation`；除非有可执行注入证据和影响链，不定为中危 |
| 缺 X-Frame-Options | 默认 `hardening observation`；需检查 `frame-ancestors`、可嵌入页面和敏感操作可达性 |
| HSTS 缺 `includeSubDomains/preload` | 场景化配置观察；先确认所有子域和业务要求，不能机械判漏洞 |
| shop 502/nginx/公网 IP | 被动资产观察；需证明资产归属及绕过 CDN 后的实际安全影响，版本名和公网解析本身不等于源站泄露 |

反射 XSS 也不应固定为高危或低危：以可执行上下文、是否需要登录、影响用户、持久性、绕过 CSP 的难度和实际 PoC 结果定级。严重性与置信度/验证状态分开保存，避免“猜测的中危”。

### Phase 5：UI、图谱和日志

#### UI

- 任务创建区显示引擎、影子审查、测试单元、准备/适配/修复预算和目标请求预算；显示 effective config。
- “谏言次数”仅在 legacy 高级模式显示；continuous 模式改为“影子审查建议上限/是否阻塞”，异步建议不会自动消耗测试单元。
- 任务详情把进度拆为阶段状态、当前 hypothesis、已验证/待验证、目标请求、工具适配和剩余预算，而不是单一百分比。
- 续跑和历史任务展示其实际 engine；旧任务没有字段时按 legacy 兼容并提示迁移状态。

#### 进度与资产图谱

资产数据改为事件驱动，至少区分 `in_scope`、`observed`、`passive_candidate`、`inferred`，并保存 evidence IDs、首次/最近观察、HTTP 状态、协议、端口和验证状态。节点唯一键使用 host+protocol+port，不能只按“443/tcp”全局去重；URL、域名、IP、服务和证据之间保存显式关系。脚本输出文件也必须作为工件读取后再提取资产，不能只依赖 stdout 正则。

图谱显示“资产—证据—状态”，支持点击回到对应事件；进度显示阶段和覆盖限制。`AssetGraph.vue` 中 `v-if` 切换、`nextTick`/ResizeObserver 和 category 大小写问题需在浏览器中验证后修复，当前只能列为待验证风险，不能把它们当作已复现根因。

#### 日志

使用命名 logger 和结构化事件：服务器终端只保留启动、HTTP/access、任务概要、错误和生命周期日志；命令正文、工具 stdout/stderr、目标响应和用户插话写入按任务隔离的日志/工件及应用日志。敏感 header/token 脱敏。不要全局重定向 stdout，避免破坏 MCP stdio 协议和多任务输出；遗留 `print` 改为 logger，CLI 显式请求查看 key 的命令除外。

### Phase 6：迁移、灰度和切换默认值

1. 数据库迁移为旧任务填充 `engine=legacy`、`shadow=off`，并保留原始日志和报告；新任务默认 continuous。
2. 先在本地 fixture 和隔离靶场开启 continuous，再以相同模型、目标范围和预算与 legacy 对照；统计目标请求成功率、错误工具调用率、适配调用占比、每个测试 unit 的有效证据数、报告误报数和总时延。
3. 只有满足验收门槛后才把生产默认设为 continuous；任一任务可通过高级设置回退 legacy，回退不得改变已产生的证据。
4. 影子审查先只读和异步；建议过期、超时或模型失败都记录为 `review_unavailable`，不能默认为同意，也不能阻塞主线。

## 5. 验收场景

以下场景必须在隔离 fixture/靶场中自动化，不能只看日志中出现了某个模块名：

1. 创建任务后 API、数据库、UI 和日志均显示 `continuous`；续跑与服务重启保持不变；legacy 只有显式选择时出现。
2. 工具目录首次保存触发 discover job；第二个同版本任务直接拿到 ready schema，不再列目录或重复 help；错误参数在 gateway 被拒绝，不能发出目标请求。
3. 工具版本/指纹改变后档案变 stale；help 非零退出记录 failed/unsupported，不写成功缓存；不同任务的工具日志和 work directory 隔离。
4. 复杂脚本语法错误最多消耗 repair budget；修复过程不递增 test unit；达到上限后任务可转向或结束。
5. 一个测试 unit 产生多次本地/目标动作时，状态显示真实 `target_requests` 和 `tool_calls`；不把 shell 调用数冒充请求数。
6. 测试预算用尽或提前满足停止条件后，系统自动运行一次 report stage；报告阶段不能调用目标工具，也不增加 test unit。
7. 仅有工具失败、脚本路径错误、WAF 阻断或授权材料缺失时，报告只能生成 diagnostics/coverage limitation，`confirmed findings=0`。
8. 注册页面、CORS、缺响应头、502 等 fixture 按上表分类；只有验证流程满足时才晋级 finding，并能追溯 evidence IDs。
9. 图谱点击节点能看到来源事件；同一端口在不同主机不会合并；无 stdout 但有落盘响应的脚本仍可提取资产。
10. 服务器终端没有命令正文和任务大段数据；任务日志和应用 UI 仍能按权限查看完整工件。

## 6. 交付顺序与完成定义

建议按 **P0 入口/契约与报告边界 → P1 工具目录/预算 → P2 UI/日志/图谱 → P3 灰度切换** 实施。每个阶段交付代码、数据库迁移、回归测试、示例事件和已知限制；不得用“提示词已说明”“模块已存在”或离线 stub 数量作为完成依据。

本轮排查不建议直接继续扩写旧提示词或增加更多 Agent。先完成 P0，确保用户创建的任务真的进入新主线、轮次口径可解释、平台故障不会进入目标报告；随后再接入工具目录和渐进能力学习，才能解决当前最浪费时间的错误调用问题。
