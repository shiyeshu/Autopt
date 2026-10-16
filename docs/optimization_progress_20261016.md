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
Ran 27 tests ... OK
```

所有回归测试均为离线 fixture，不访问真实目标或网络。

## 下一批工作

1. 为 legacy 与 continuous 各运行同一 fixture 套件，记录请求数、适配次数、终止原因和发现状态。
2. 补齐双任务并发、停止/暂停、未知动作 reconcile 和报告证据追溯测试。
3. 完成 shadow 建议的 covered 判定、假设版本校验和 token 预算统计。
4. 根据对照结果决定默认引擎，保留 legacy 回退后再清理旧链路。
