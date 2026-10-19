# 重构进度（2026-10-16）

## 已完成

- Phase 0：离线 `ExecutionGateway`、确定性模型替身、5 个安全 fixture、统一回归指标 runner。
- Phase 1：追加式事件、工件摘要、假设/发现、动作生命周期和 action-to-evidence 关联。
- Phase 3 基础：异步影子审查游标、冷却、过期、终态保护，以及高影响动作局部锁。
- 运行状态：`main_state`、`active_action`、`budget_usage`、事件游标和影子游标已暴露。
- 契约：ActionRecord、ToolRunResult、ShadowReviewSuggestion 的 TypedDict/校验入口已建立。
- Continuous runtime：已提供并接入 `plan_action`、`run_tool`、`commit_decision` 协议，执行结果必须经 gateway，决策只能引用已存在证据。
- 预算与恢复：runtime 预算持久化、checkpoint、停止检查、unknown action reconcile、双任务隔离已覆盖。
- 报告追溯：结果 API 返回 evidence events、actions、findings、hypotheses；影子仅能为高影响 planned action 创建局部锁。

## 当前验证

```text
python -m unittest discover -s tests -v
Ran 45 tests ... OK
```

单元/集成回归包含离线 fixture 与真实子进程对本机 HTTP 服务的请求。另用真实 Uvicorn 子进程和临时数据库验证应用启动、鉴权、任务状态及 SPA 资源。task_65 修复记录见验收文档。

## 下一批工作

1. 在授权目标或隔离环境中，通过 `regression_runner.py --legacy module:function --continuous module:function` 执行真实 legacy/continuous 对照。
2. 根据真实对照结果决定默认引擎，保留 legacy 回退后再清理旧链路。

## 本批补充

- Shadow review 输出带有 `hypothesis_id` / `hypothesis_version`；版本不匹配会标记为过期，禁止创建动作锁。
- Shadow review 累计任务全部调用的 `usage_metadata.total_tokens`，包含解析失败/超额调用；达到任务上限后停止后续审查，超额输出不能创建锁。预算通过任务状态的 `budget_usage.shadow_tokens` 暴露。
- Server 在发起影子审查时注入任务当前假设，确保版本校验使用最新状态。
- `scripts/verify_migrations.py` 检查现有 SQLite 文件的完整 schema，并覆盖旧版 `tasks/assets` 缺列迁移。
- `regression_runner.py --offline` 使用真实 legacy 图节点和 continuous 工具循环/runtime，替换模型与执行后端；另提供显式 `module:function` 适配器入口。缺少运行模式时拒绝执行，失败结果返回非零退出码。
- 两种引擎各通过 5/5 fixture，包含成功、阴性响应、超时、范围阻断、工具适配。报告保存于 `docs/validation/engine_comparison_20261016.json`，这证明编排集成，不代表真实模型漏洞检出率。
- 旧库迁移先补齐索引所需列，再建索引；已有任务/资产和时间戳保留，重复迁移幂等。当前工作数据库 schema 与 SQLite quick_check 均通过。
- Vite 资源 base 改为 `/`，真实 HTTP 验证 `/settings/model` 刷新时脚本/CSS 能正常加载。前端构建通过，仍有第三方 PURE 注释警告。
- 操作命令、结果与使用边界见 `docs/refactor_acceptance.md`。
