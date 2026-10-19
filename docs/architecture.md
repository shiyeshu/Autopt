# AutoPT 架构

> 适用版本：2.1.5。本文描述默认 `continuous` 引擎；`legacy` 五角色图仅作为兼容模式。

![架构总览](assets/architecture.svg)

## 1. 设计目标

AutoPT 解决的是“长任务如何沿授权范围持续推进，并把过程变成可验证证据”的问题，而不是让模型自由生成更多命令。

- **范围先于模型**：目标、子域范围、排除项和预算写入任务契约，模型不能自行扩大授权边界。
- **动作可追踪**：每次目标请求、工具执行、脚本输出和决策都有事件 ID。
- **结论可证伪**：观察、假设、候选和已确认漏洞分层；没有证据不能晋级。
- **预算可解释**：测试单元、目标请求、准备调用、修复、模型调用、Token 和总时限分别计量。
- **任务可恢复**：服务重启或用户停止后，可从原契约、事件游标和会话继续。
- **审查不阻塞**：SHADOW 只读调用事件，不影响 MAIN 的执行顺序。

## 2. 运行时视图

```text
Browser / REST / MCP / CLI
           │
           ▼
     FastAPI gateway
  auth · scopes · rate limit · audit
           │
           ▼
      MissionManager
  worker per task · stop · resume · input
           │
           ▼
   ContinuousRuntime (MAIN)
  contract · context · budget · tools · evidence
           │
           ├──────────────► SHADOW review (async)
           │
           ▼
    ExecutionGateway
  HTTP · DNS · catalog adapters · scripts
           │
           ▼
  SQLite · workspace · reports · logs
```

## 3. 组件职责

| 组件 | 输入 | 输出 | 关键约束 |
| --- | --- | --- | --- |
| `server.py` | UI/API 请求 | 任务、日志、报告、设置 | 统一鉴权；外部 API 与 MCP 共用网关策略 |
| `MissionManager` | 启动/停止/续跑请求 | 每任务独立线程与状态 | 多任务隔离；同一任务只允许一个活动 worker |
| `continuous_runtime.py` | 模型消息、契约、预算 | 动作、证据、决策、用量 | 所有网络动作经网关；准备与测试单元分开 |
| `mission_contract.py` | 目标与参数 | 持久化契约 | 不依赖模型判断授权边界 |
| `execution_gateway.py` | 类型化调用 | 标准化结果与元数据 | 不拼接 shell；执行前再次检查范围 |
| `tool_catalog.py` | 工具根目录 | 版本、帮助、schema、适配器 | 未知程序不执行；帮助失败不写成功缓存 |
| `mission_tools.py` | MAIN 工具调用 | JSON 结果与事件 ID | schema 小、按需读取、工件与知识条目可检索 |
| `shadow_review.py` | 事件游标、审查策略 | 建议、覆盖标记、失败原因 | 只读、异步、建议不能直接成为漏洞 |
| `mission_report.py` | 结构化快照 | JSON/MD/HTML | 人类报告只列已确认漏洞；目标文本转义 |
| `database.py` | 状态与事件 | SQLite 记录 | 追加式事件；迁移和 schema 检查 |

## 4. 任务执行模型

### 4.1 启动

1. `MissionManager.start()` 解析单目标、多目标或自然语言入口。
2. `mission_contract.build_contract()` 规范化目标并生成 `schema_version=1`、`budget_policy_version=3` 的契约。
3. 契约写入 `task_contract_json`，同时创建任务工作目录、日志和数据库记录。
4. 默认选择 `continuous`；只有显式指定时才进入 `legacy`。

### 4.2 单元循环

每个测试单元大致经历：

```text
读取契约与最近事件
      ↓
模型观察 / 提出假设
      ↓
选择工具或 HTTP 请求
      ↓
ExecutionGateway 执行并写入工件
      ↓
提交 complete_unit 决策与证据 ID
      ↓
检查是否继续、重定向、停止或进入报告
```

准备、工具 schema 查询、工件读取、工件分析和报告生成不消耗测试单元；目标请求、工具执行和模型调用按各自预算计量。

### 4.3 完成与报告

- `max_rounds=0` 表示自主结束；正数表示单元上限。
- 达到显式预算或范围限制时，任务进入 `stopped`/部分完成，并记录停止原因。
- 报告在测试结束后独立生成，不调用目标工具。
- 无确认漏洞时报告明确写“没有已确认漏洞”，同时列出覆盖限制和停止原因。

## 5. 数据与证据

SQLite 保存任务、契约、消息、动作、事件、假设、发现、资产、报告元数据和配置。任务工件保存到独立工作目录。

事件类型至少包括：

- `observation`：目标响应、文件内容或工具输出的观察。
- `hypothesis` / `hypothesis_update`：假设及其支持、反驳或待验证状态。
- `action`：规划、执行、失败或未知状态。
- `evidence`：与动作关联的响应、工件和摘要。
- `decision`：`complete_unit` 的继续、重定向、停止或报告决定。
- `scope_updated`：用户插话修改范围。

报告只使用结构化快照，不从完整历史自由编造发现。

### 5.1 知识与 Skills

- `rag_store.py` 保存历史任务经验、测试套路和踩坑记录，支持远程 Embedding 语义检索以及本地关键词回退。
- 连续 MAIN 通过 `knowledge_search` 按需检索知识库；该调用计入 `preparation_calls`，不会伪装成目标测试请求。
- 知识条目是参考材料，不是本次任务的证据；引用知识后仍须通过 HTTP、工具或脚本产生可验证事件。
- Skills 管理界面与读取工具继续保留；后续会进一步统一连续主线的 Skills 按需加载入口。

## 6. SHADOW 审查

SHADOW 读取事件游标，按策略决定是否触发审查：

- 只读事件和工件，不执行工具。
- 结果写入独立审查记录，任务页显示排队、运行、完成、失败和过期。
- 建议可作为 MAIN 的后续方向，但没有直接写入 `findings` 的权限。
- 过期审查不能覆盖新假设或新作用域。
- 取消遗留的默认累计 Token 上限；显式配置仍有效。

## 7. 安全边界

| 边界 | 实现 |
| --- | --- |
| 目标范围 | 契约中的 `scope_hosts`、`scope_roots`、`excluded_hosts` |
| 外部调用 | API Key 作用域 + 限流 + IP 白名单 + 审计 |
| 工具执行 | 结构化 argv、超时、沙箱/进程树停止、输出工件 |
| 配置 | SQLite 为权威源；`.env` 仅首次导入 |
| 数据 | `data/`、`logs/`、`reports/`、`task_workspace/` 默认忽略 |

## 8. 扩展点

- **新工具**：在工具目录放置可执行文件或 `.autopt.json` 清单，刷新后由 catalog 建立档案。
- **新适配器**：扩展 `config/tool_adapters.json`，参数必须在帮助中可核对。
- **新事件/报告字段**：先扩展数据库迁移和快照，再更新前端与文档。
- **新外部接口**：复用 `/api/v1` 的 API Key、作用域和审计链；不要绕过 `external_api.py`。

## 9. 已知限制

- 第三方工具的内部控制请求无法精确拆分计量；未计量批量工具默认关闭。
- 离线 fixture 只验证状态与边界，不代表真实模型检出率。
- `legacy` 图保留用于旧任务兼容，但不再接收新功能。
- 人类报告只展示已确认漏洞；候选、诊断和原始响应保留在机器可读结果中。
- GitLab CI 已可通过 REST v1 调用任务；原生 GitLab Issue/MR 读取、评论和状态回写尚未实现。

