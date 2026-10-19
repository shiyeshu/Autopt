# AutoPT 任务协议

> 适用版本：2.1.5。本文定义任务契约、测试单元、预算、证据、用户输入和报告边界。REST 字段与 MCP 参数见 [外部调用 API](external_api.md) 和 [MCP](mcp.md)。

![任务生命周期](assets/mission-lifecycle.svg)

## 1. 协议不变量

1. **授权先于执行**：任务启动时生成并持久化契约；没有契约，不派发目标动作。
2. **证据先于结论**：`finding` 必须引用已存在的证据事件；模型不能自行提高状态或严重性。
3. **测试单元独立于准备**：工具 schema、帮助查询、工件读取和分析不计测试单元。
4. **报告独立于测试**：测试结束后由系统生成报告，报告阶段不调用目标工具。
5. **审查不阻塞**：SHADOW 建议不改变 MAIN 的当前动作，也不能直接创建漏洞。
6. **恢复不改变范围**：续跑继承原任务契约；用户显式修改范围时才增加 `scope_revision`。

## 2. 任务契约

契约位于任务的 `task_contract_json`，由 `mission_contract.build_contract()` 生成。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `schema_version` | int | 当前为 `1` |
| `budget_policy_version` | int | 当前为 `3` |
| `target` | string | 主目标 |
| `targets` | string[] | 规范化后的全部初始目标 |
| `scope_hosts` | string[] | 主目标、额外目标和显式授权主机 |
| `scope_roots` | string[] | 允许子域扩展的根域 |
| `excluded_hosts` | string[] | 明确排除的主机及其子域 |
| `start_mode` | `targets` / `language` | 目标列表或自然语言入口 |
| `scope_expansion` | string | 当前为 `exact` 或 `domain_family` |
| `scope_revision` | int | 每次显式修改范围递增 |
| `allow_subdomains` | bool | 是否存在根域扩展 |
| `allow_unmetered_tools` | bool | 是否允许无法精确计量的批量工具 |
| `completion_mode` | `bounded` / `autonomous` | 正数上限或自主结束 |
| `budgets` | object | 见下一节 |
| `report_policy` | string | 固定为 `automatic_after_testing` |
| `scope_policy` | `exact_host` / `domain_family` | 范围匹配策略 |

目标只接受 HTTP(S) URL、域名或 IP。URL 不允许内嵌用户名/密码；端口必须在 `1..65535`。

## 3. 预算

`budgets` 中的 `0` 表示关闭该限制；`max_rounds=0` 是自主结束，不是“零次测试”。

| 键 | 默认 | 上限 | 计量对象 |
| --- | --- | --- | --- |
| `test_units` | 由 `max_rounds` 决定 | `1000`（UI）/ `200`（REST v1） | 完成一个测试单元 |
| `tool_calls` | 不限 | `20000` | 工具调用次数 |
| `target_requests` | 不限 | `20000` | 直接目标 HTTP 请求 |
| `preparation_calls` | 不限 | `200` | schema、帮助、工件分析、知识检索 |
| `repair_calls` | 不限 | `20` | 脚本/命令修复 |
| `model_calls` | 不限 | `10000` | 模型调用 |
| `tokens` | 不限 | `16000000` | MAIN 累计 Token |
| `wall_seconds` | 不限 | `86400` | 任务总耗时 |

显式配置的预算会写入 `explicit_budget_keys`；续跑保留这些显式选择，但丢弃旧版本自动生成的隐藏限制。

## 4. 测试单元状态机

```text
unit_start
   │
   ├─ observe / hypothesize
   │
   ├─ tool_schema / knowledge_search（准备，不产生目标证据）
   ├─ plan_action → run_tool
   │                         │
   │                         └─ evidence event
   │
   └─ complete_unit
        ├─ continue
        ├─ redirect
        ├─ stop
        └─ report
```

`complete_unit` 接受：

| 字段 | 说明 |
| --- | --- |
| `decision` | `continue` / `redirect` / `stop` / `report` |
| `summary` | 本轮实际观察与结论 |
| `next_intent` | 下一轮意图；不能替代真实行动 |
| `hypothesis_updates` | 假设 ID、状态、证据 ID |
| `findings` | 候选或已确认发现；必须有证据关联 |
| `termination` | 提前结束原因，如覆盖限制、范围限制或目标不可用 |

一个单元可以有多次模型调用和多个目标动作；预算按实际动作分别累计。

## 5. 证据模型

证据来自执行结果，不由模型自由生成：

- HTTP 请求保存方法、URL、状态码、响应头和响应工件。
- 工具调用保存 tool ID、目标、选项摘要、退出码、stdout/stderr 工件。
- 脚本保存语法检查结果、执行输出和路径。
- 文件分析保存查询、匹配摘要和来源工件。

模型只能引用已有 `event_id`。观察、候选和诊断不会自动升级为已确认漏洞；验证器需要可解析的真实响应或可复现工件。

## 6. 范围更新与用户输入

用户输入统一走同一入口：

```text
POST /api/tasks/{task_id}/input   （UI）
POST /api/v1/missions/{id}/input  （外部 API）
```

行为：

- 任务运行中：作为插话写入当前任务，在下一个模型调用检查点读取。
- 任务已停止：用原任务作为基底续跑，并追加需求。
- 显式范围修改：生成新的 `scope_revision`，记录 `scope_updated` 事件，后续动作使用新范围。
- 报告阶段：拒绝插话，避免报告快照变化。

## 7. SHADOW 协议

SHADOW 是可选异步审查：

1. MAIN 产生事件并更新游标。
2. 调度器按时间、事件数量或风险规则决定是否创建审查。
3. 审查读取事件和工件，输出建议、已覆盖标记或失败原因。
4. 建议记录在独立表中，任务页可查看；不会自动成为 `finding`。
5. 假设版本或作用域变化后，旧审查过期，不能覆盖新状态。

## 8. 报告协议

报告输入是结构化快照，而不是原始对话全文：

- 任务信息：目标、引擎、测试单元、预算用量。
- 已确认漏洞：标题、等级、依据、影响、证据 ID。
- 证据：按状态码分组的 HTTP 请求，折叠展示。
- 覆盖与限制：停止原因、未完成单元、范围限制。
- 机器可读：同目录 JSON 快照。

人类报告只展示已确认漏洞。候选、待验证主张、平台诊断和完整请求保留在 JSON/事件中，避免把工具失败或响应头缺失误报为漏洞。

## 9. 兼容与迁移

- 新任务默认 `engine=continuous`。
- 旧任务没有 `engine` 字段时按 `legacy` 读取。
- 旧契约的自动预算在续跑时丢弃，只保留用户显式选择。
- `legacy` 图不再接收新功能；协议扩展应优先实现于 `continuous`。

## 10. 相关文档

- [架构](architecture.md)
- [外部调用 API](external_api.md)
- [MCP](mcp.md)
- [工具目录](tool_catalog.md)
- [验证](refactor_acceptance.md)

