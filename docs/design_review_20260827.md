# Autopt 设计缺陷分析与优化方案（基于最新任务数据 · 修订版 v2）

> v2 修订说明（按用户决策）：
> - **P0-1** 脚本引擎升级为**参与编排的独立智能体**（图中新增 script_engine 节点，不再是被 Operator 内联调用的 @tool）；
> - **P0-3** 取消"修内置 HTTP 工具"，改为**移除内置网络工具**，统一走 `curl / httpx 等命令执行通道`；
> - **P1-1** 副官（含谏言回炉）**不得关闭**，会破坏现有编排与验收闭环；提速仅做上下文瘦身等非结构性改动；
> - **P1-2** 不写死工作流、不做 flag 专项扫描、不新增技能；只优化场景提示词文本（原则级偏置）。

- **分析对象**：最新任务 `mission_61`（ctf.show web10 / CTF 解题模式，目标提取 flag）
- **数据来源**：`logs/mission_61.log`（4599 行）、`task_workspace/20260827_121714_https_22d3cfa4-4091-40b0-90cf-21c316bb44/`（脚本产物）、
  `reports/autopt_20260827_124841_*.md`（结案报告）、DB `scenes` 表（CTF 场景提示词）
- **结论先行**：任务耗时 33 分钟 / 6 轮，最后**未拿到 flag**。正确解法（`WITH ROLLUP` 弱比较绕过，源码一读便知）
  直到 R5 环境已失效（12:45 全站 404）才被尝试。7 个问题相互耦合，根因集中在 5 个设计点：
  **脚本引擎是"无上下文的工具"、工作目录/路径缺乏单一可信源、内置网络工具易错且诱发手动请求、
  批量操作缺少强制脚本化机制、CTF 场景是"倡导文本"而非"决策偏置"**。

---

## 一、任务数据画像（mission_61）

| 指标 | 数值 | 备注 |
|---|---|---|
| 目标 | `https://22d3cfa4-...-bb44cc.challenge.ctf.show/` | 输入为 https，服务实际为 http |
| 轮次 | 6 / 7（未达上限即因环境失效收尾） | 12:17:14 → 12:50:20，约 33 分钟 |
| LLM 节点调用 | ≥4 次/轮（strategist→deputy→operator→inspector）+ ReAct 多轮 + 脚本引擎内联调用 | 每轮约 5–8 次 LLM 往返 |
| 工具调用 | http_post_tool ×39、http_get_tool ×38、list_custom_tool ×9、script_engine_tool ×5、dns_lookup_tool ×1 | HTTP 单发请求共 **77 次** |
| 路径/环境错误 | 3 处（httpx 输出目录不存在、2 处 `No such file or directory`） | 全部失分轮次 |
| 证书错误 | 2 处 CERTIFICATE_VERIFY_FAILED（首次 https 必失败一次，再手动改 http） | "先错一次才对"的直接证据 |
| 脚本引擎产出 | 5 次调用：4 次产出**一行包装脚本**（.sh/.ps1 指向不存在的 .py），1 次产出真 .py 但带 3 个隐患 | 有效产出率 ~20% |
| 结果产物 | `engine_script_*.sh/ps1/py` 共 5 个，`sqli_test.py`/`pwd_brute.py` **从未被创建** | 引擎生成的脚本引用不存在的文件 |

---

## 二、七个问题的证据定位与根因

### 问题 1：script_engine_tool 是"工具"而不是"Agent"

**证据**（`tools/script_engine_tool.py` 全文 + 任务日志 12:23–12:42 的 5 次调用）：

- 它是 `@tool`，在 Operator 的 ReAct 循环内被**同步内联调用**：`llm.invoke([SystemMessage, HumanMessage(request)])`，
  入参只有一个自由文本 `request`，**不带任何任务上下文**（目标、真实工作目录、OS、已确认证据都不传入）。
- 引擎 LLM 无环境 grounding，输出无从校验：**没有语法检查、没有文件存在性检查、没有路径归一化、没有试运行**——
  模型吐一段文本（哪怕是 `python xxx.py` 一行包装）就"生成成功"。
- 日志实证（5 次调用）：
  1. 12:23 要求"生成 .py 文件 sqli_test.py" → 产出 `.sh`，内容仅为 `python "...\sqli_test.py"`（文件不存在）；
  2. 12:25 明确"**不要生成 .sh/.ps1**" → 仍产出 `.ps1` 包装脚本；
  3. 12:29 再次要求 .py → 又产出 `.ps1`，执行报 `can't open file ... No such file or directory`；
  4. 12:34 终于产出真 `.py`，但 WORKDIR 写错（`...bb44cc`，实际目录 `...bb44`）且命中关键词是乱码（`鐧婚檰鎴愬姛`=GBK 乱码的"登录成功"）；
  5. 12:42 又产出 `.ps1` 指向不存在的 `pwd_brute.py`，执行再失败。
- 结论：一个"写脚本"的工具，80% 的产出是**不可执行的包装脚本**；唯一可运行的脚本还带着错误目录和乱码关键词，
  导致它跑了 160 次请求却**永远检测不到命中**。

### 问题 2：脚本生成不看系统环境

**证据**：

- **路径单一可信源缺失**：`server.py:770` 工作目录由 `re.sub(...)[:40]` 截断目标域名生成，
  真实目录 `20260827_121714_https_22d3cfa4-...-bb44`（截断丢了 `cc` 和 `.challenge.ctf.show` 后缀），
  而 LLM 引用的是完整域名路径 `...bb44cc`。任务日志 12:18:51 httpx `-o ...bb44cc\httpx_recon.txt` 直接"找不到路径"，
  之后所有脚本路径全部对不上。**LLM 无法从任何工具输出中得知"正确的目录到底叫什么"**。
- 引擎 prompt 只写"使用绝对路径"，**从未把 `get_work_dir()` 的真实值注入**（`tools/script_engine_tool.py:59-72`），
  于是 LLM 只能照抄 request 里的（错误）路径。
- **OS 不匹配**：Windows 环境下产出 `.sh`（执行命令用 `bash`）；PowerShell 包装脚本里又用 `python` 直调，两不搭边。
- **编码无人管**：脚本内嵌的 UTF-8 中文关键词在生成中被破坏成 GBK 乱码，命中检测形同虚设。

### 问题 3：下载/访问网站经常出错，"先错一次才对"

**证据**（`builtin_tools.py:93-172`）：

- `http_get_tool/http_post_tool` **没有 scheme 自动降级**：任务 12:18:29 先 `https://` 请求 → CERTIFICATE_VERIFY_FAILED，
  12:18:33 LLM 手动改 `http://` 才通。每一次"先错一次"都白耗一个 LLM 往返。
- 工具失败以**长文本错误串**返回，模型要自己解读、自己决定换 scheme/加头/加参数；HTTPS 证书问题连 `-k` 类选项都没有。
- **下载没有专用通道**：二进制/源码下载只靠提示语"用 curl/wget -o"（`agents.py:183`、`agent_manager.py:92`），
  全靠 LLM 临场拼命令；本次 httpx `-o` 因路径错误直接失败，没有任何兜底。

### 问题 4：倾向用 curl/请求工具反复多次请求，而不是写脚本

**证据**：

- 77 次 http_get/http_post 单发调用全部发生在 Operator 的 ReAct 内，**每次都是完整 LLM 往返**（上下文里带着前面全部
  5000 字符级响应体）；R3 里一个 `'||'1'='1'#` 载荷配 10 个密码被拆成十来次手动 POST。
- 12:34 生成的暴力脚本一次跑 160 请求仅 22.5 秒——**脚本化效率高一个数量级**，但模型在工具不可靠时本能退回手动请求，
  形成"工具越烂 → 越手动 → 越慢"的恶性循环。
- 提示语层面写了"批量优先脚本"（`get_batch_hint`），但只是**建议**，没有任何**机制**拦截/引导（同 URL 重复请求检测、批量工具、脚本引擎可用性保障）。
- 脚本 stdout **全量灌回上下文**：160 行 `url|user|pwd|200|647|...` 全量进入证据（execution_tool `MAX_RETURN=20000`），成了下一轮上下文包袱。

### 问题 5：整个 loop 很慢

**证据**：

- 每轮节点链：strategist（读 100k mission.log + 全量历史）→ deputy（**再读同样的 100k**）→ operator（ReAct 5–30 步）→
  executor（偶尔再触发一次 LLM 规范化）→ inspector（又一个完整 LLM），即每轮 ≥4 次带超长上下文的 LLM 调用；
  本次 6 轮 33 分钟 ≈ 5.5 分钟/轮。
- ReAct 内每次工具调用都是新的 LLM 往返：77 次 HTTP + 9 次重复的 `list_custom_tool`（12:17–12:32 之间同一根目录列了 4 次）
  + 2 次拉取大段技能正文。
- 脚本引擎是**同步内联 LLM 调用**，单次生成阻塞整条图 2 分钟；生成后 LLM 还要在 ReAct 里"复述执行命令"，
  executor 再解析一遍（二次抄写正是 `cc` 截断错误的来源之一）。
- 会话压缩默认 `min_rounds=5`（`server.py:278-283`），6 轮任务实际只在最后压了一次，前期上下文只增不减。

### 问题 6：CTF 场景下仍走通用 WEB 渗透流程，靶场超时还在看正文

**证据**：

- R1（12:17–12:23）第一反应是通用侦察：拉 recon_workflow 技能、列工具目录、httpx 枚举 robots/flag/.git/备份等 16 个路径，
  第一步就用 https 撞证书失败——**没有一个动作是"先看一眼主页"**。
- R2（12:20）拿到 `/style.css` → `/index.phps` **完整源码**（过滤正则、SQL 拼接、`$password==$row['password']` 弱比较、flag 出口），
  这正是本题唯一需要的信息。
- 但 R3（12:29–12:35）仍按通用渗透流程做 8×10×2 组合的**万能密码/0e 哈希矩阵爆破**，且命中关键词乱码导致"永远测不出命中"；
  **有源码的情况下完全没做源码级推理**（正确做法：从过滤正则反推可绕过字符集，从 `==` 弱比较直接构造
  `'/**/group/**/by/**/password/**/with/**/rollup#` + 空密码，单发即中）。
- 12:41 起目标全路径 404（环境已过期），R4 仍在枚举路径/重测弱比较；**正确的 WITH ROLLUP 载荷直到 12:45（R5）才发出**，
  收到的是 ctf.show 的"题目已重置"加载页；R6 才确认环境失效、收尾。
- 场景提示词（DB `scenes` id=4，注入 strategist/operator system prompt）写了"快速信息收集（源码、注释、响应头）"，
  但是**一段倡导性文字**：没有决策偏置（拿到源码先推理再发请求、避免无证据大范围爆破、
  环境失效按证据收尾），模型默认回到它最熟悉的通用流程。

### 问题 7：代码层提取从未命中，建议去掉、由 LLM 直接操作命令

**证据**（`agents.py:1294-1358`）：

- `executor_node` 先走 `_extract_command`（脆弱正则链：找 `CMD:` 标记→取最后一行→拒绝 CJK/多行），
  未命中时再交 `_llm_normalize_command`——**额外一次完整 LLM 调用**（还要再经 `_extract_command` 二次清洗）。
- 近 12 个 mission 日志统计：`代码层提取未命中` 日志为 0，即该自卫链基本没被触发过、白白挂着复杂度；
  它真正要防的"解释性文本混入"在结构化输出方案下根本不该出现。
- 命令从 Operator 自由文本 → 正则提取 → 规范化 → 复核，链条越长，二次抄写类错误（`...bb44cc`/`...bb44`）越容易混入。

---

## 三、优化方案（按优先级 P0/P1/P2 · 已按用户决策修订）

### P0-1 脚本引擎升级为"参与编排的独立智能体"（对应问题 1、2、4）

把脚本引擎从"Operator 内联 @tool"升级为**图中一等公民 Agent 节点**：

1. **图中新增 `script_engine` 节点 + 条件路由**：Operator 输出结构化意图
   `{action: "cmd", command: "..."}` 或 `{action: "script", request: "...", 目的: "..."}`；
   图条件边：`action=script` → 进入 `script_engine` 节点，否则直连 executor。
2. **script_engine 是带自己工具集的 ReAct Agent**（角色 SCRIPT_ENGINE），工具集：
   `file_write_tool` / `file_read_tool` / `list_custom_tool` / `execution_tool`（用于语法校验与试运行）/ `get_skill_content_tool`（可选）。
   它自己列目录、写文件、跑 `py_compile` / PowerShell Parser / `bash -n` 校验、修复重写，不再是一次性 `llm.invoke`。
3. **grounding 注入**：真实 `work_dir`（`get_work_dir()`）、`build_os_hint()`、目标、近期证据摘要——四者强制注入其 system prompt；
   request 中出现的任何路径一律解析并断言落在 work_dir 内。
4. **规则层硬性自检（不靠 LLM）**：
   - 语言按 OS 匹配（Windows: py/ps1；Linux: py/sh），存在性/语法校验通过才交付；
   - 拒绝"包装脚本"（整段只有一行 `python x.py` 而 x.py 不存在）；
   - **编码卫生**：写盘前强制 `UTF-8 errors=strict` 校验，坏字节文件拒绝交付并触发重写（不专门检测 flag，只保证文件编码正确）；
   - 脚本内引用的文件路径必须 resolve 在 work_dir 内且存在。
5. **失败自愈（内部闭环 ≤2 次）**：自检/试运行失败 → stderr 喂回引擎重写；重写仍失败 → 返回**明确的结构化错误**
   给 inspector（如实记录，不空转外圈轮次）。
6. **结构化输出**：`{language, script, file_path, run_cmd, usage}`，executor 直接消费 `run_cmd` 字段，
   Operator 不再"复述执行命令"，消除二次抄写路径错误。
7. `tools/script_engine_tool.py` 的 @tool 从 Operator 工具集移除（文件保留或删除）。
8. **批量任务强制脚本化（对应问题 4）**：Operator ReAct 中加入**规则强约束**——同一 URL 出现第 3 次单发请求时，
   系统中断并提示"应提交 action=script 走脚本引擎或改用脚本批量执行"。

### P0-2 工作目录唯一可信源 + 路径提示修正（对应问题 2、3）

1. `server.py:770` 工作目录命名改为**短 task_id**（如 `task_61`）或**目标哈希缩写**，杜绝"截断域名造成歧义"；
   `task_workspace/` 下写 `.target` 文件记录原始目标，避免只凭目录名猜。
2. `get_work_dir_hint()`（`agents.py:151`）升级为强制注入：strategist/operator/script_engine 三处都注入
   "真实工作目录绝对路径"+"该目录内已生成的文件清单"（引擎每轮刷新），LLM 不再需要自己"猜/抄"路径。
3. 路径类错误信息**自带修正建议**：httpx `-o`、list、read/write 等失败时返回
   `目录 X 不存在；当前任务工作目录为 Y；请使用 Y 之下的路径`，把正确答案直接给模型。

### P0-3 移除内置网络工具，统一走 curl / httpx 执行通道（对应问题 3、4）

> 按用户决策：**不修内置 HTTP 工具，直接移除**，让智能体自然使用 curl / httpx（经 execution_tool）。

1. **移除内置网络工具**：从 Operator 工具集删除 `http_get_tool` / `http_post_tool` / `dns_lookup_tool` /
   `port_probe_tool` / `whois_lookup_tool`（改动点：`agents.py:852-854` 的 BUILTIN_TOOLS 合并 + `agent_manager.py:217-220`
   operator 工具清单）。`file_read_tool/file_write_tool` 等非网络工具保留。
2. **网络侦察统一走 execution_tool**：HTTP 侦察用 `curl -s -L -k -i --max-time 15 <url>` 或
   `httpx.exe -u <url> -title -status-code -web-server -tech-detect`；DNS 用 nslookup；端口用 nmap。
   - `-k` 天然解决自签证书"先错一次"问题；`-L` 跟随跳转；`--max-time` 限时；均一次到位，不再让模型自己试错换 scheme。
3. **提示词同步改写**：`agents.py:181`（"HTTP 内容侦察用内置 http_get 工具"）与 `agent_manager.py:92` 等
   一律改为"HTTP 侦察用 curl/httpx；下载用 `curl -L -k -o <work_dir>/<file> <url>`（二进制安全）"。
4. **资产提取零改动**：已确认 `_extract_assets_from_tool_results`（`server.py:168-190`）对 execution_tool 输出走通用提取，
   curl/httpx 输出照常产生 IP/URL/域名/端口资产。
5. **预期收益**：单一执行通道（证据、日志、限时、中止、沙箱全部统一）、77 次"手动单发请求"失去工具支撑后
   自然收敛到"脚本/批量命令"（与 P0-1 联动）、下载走 `curl -o` 成熟通道。

### P1-1 Loop 提速（不触碰副官与回炉机制；对应问题 5）

> 按用户决策：**副官及其谏言回炉保持不动**（关闭会破坏现有编排/验收闭环），提速只做非结构性的上下文瘦身。

1. **上下文瘦身**：strategist/deputy 不再各自吞 100k mission.log——由引擎每轮生成"本轮新增证据摘要"
   （复用 `summarize_tool_output` 能力），注入"摘要 + 最近 1 轮全文"；deputy 只看 strategy + 摘要。
2. **execution_tool 返回限长**：`MAX_RETURN` 20k → 8k（保留"命中/关键行"在摘要中），mission.log 落盘仍全量。
3. `list_custom_tool` 结果缓存 60s（同目录同参数）；`get_skill_content_tool` 正文按需截断。
4. **脚本引擎移出 ReAct**：P0-1 已实现——script_engine 是独立图节点，不再阻塞 Operator 的 ReAct。
5. 会话压缩 `min_rounds` 5 → 3（可配置），更早滚动压缩长历史。

### P1-2 场景提示词优化（不写死工作流、不扫 flag、不新增技能；对应问题 6）

> 按用户决策：**不硬编码工作流步骤、不做 flag 专项扫描、不新增技能**；只优化场景提示词文本，做成"决策偏置"。

1. **场景提示词由"倡导文本"改为"决策原则"**（只更新 DB `scenes` 表 prompt 文本，不动代码机制），要点（原则级，非步骤）：
   - 廉价信息优先：先取信息密度最高、成本最低的观察（主页、响应头、报错、注释、源码类入口），再决定下一步；
   - 证据驱动：拿到源码/关键证据时，先从证据反推考点与构造针对性请求，避免在证据不足时启动大范围通用流程
     （目录/口令爆破宜在确有必要时进行）；不要机械套用通用渗透流程；
   - 环境失效按证据判定：此前有 200 响应、近期全 404/超时 → 复核后如实收尾，不空耗；
   - 目标导向：CTF 场景下拿到 flag 即胜利，以解题为目的，不必追求完整攻击链。
   - 上述原则对 CTF 场景生效；通用场景可保留原提示词。
2. **不新增技能**：v1 方案中的"内置 CTF-Web 技能"取消。
3. **不做 flag 专项扫描**：v1 方案中的"引擎级正则扫描 flag{} 并注入 TASK_DONE"取消——flag 识别完全交给 AI 自己
   （从响应内容判断），引擎只保留现有 COMPLETION_MARKER 契约（strategist 自行判定达成并输出）。

### P1-3 结构化命令输出，去掉"代码层提取"（对应问题 7；维持 v1 决策）

1. Operator 输出契约改为**结构化命令字段**（与 P0-1 的 `{action, command/request}` 统一），executor 直接取字段执行；
   **删除 `_extract_command` 正则链与 `_llm_normalize_command` 额外 LLM 调用**。
2. 保守兜底仅保留"取最后一个非空行"（纯规则、无 LLM）；破坏性命令复核保留在 execution_tool 内不变。
3. 与 P0-1 对齐：script_engine 返回的 `run_cmd` 也是结构化字段，executor 直接消费。

### P2 可观测性与度量

- mission.log 增加 per-round 统计：LLM 调用次数、耗时、工具调用数、token 估算；
- UI 轮次卡片展示"本轮 LLM 调用/工具调用/上下文长度"，便于持续调优；
- 工具错误分类计数（路径/网络/超时/证书/语法）进 DB 报表，作为回归验证指标。

---

## 四、落地顺序建议

| 阶段 | 内容 | 预期收益 |
|---|---|---|
| 第 1 步（P0） | 脚本引擎独立智能体 + 工作目录可信源 + 移除内置网络工具 | 消灭 80% 的"空转轮次"；77 次手动请求失去支撑自然收敛；"先错一次"（证书/路径）根治 |
| 第 2 步（P1） | 上下文瘦身提速（保留副官）+ 场景提示词优化 + 结构化命令 | 单轮时间减半；CTF 类任务决策偏置生效，正确 payload 前置 |
| 第 3 步（P2） | 度量与回归 | 后续优化有数据闭环，防退化 |

> 备注：本次只输出方案，未改动代码。如需开始实施，建议从 P0-1（脚本引擎智能体节点）与 P0-2（工作目录）开始——
> 它们是本次任务失分的最大来源（4/5 脚本空转 + 全部路径错误），且相互独立、可单测验证。