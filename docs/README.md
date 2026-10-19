# AutoPT 文档索引

> 版本：2.1.5。当前实现以 `continuous` 引擎为准，`legacy` 只作兼容。

## 核心文档

| 文档 | 说明 |
| --- | --- |
| [架构](architecture.md) | 组件边界、任务执行、证据、安全边界与扩展点 |
| [任务协议](protocol.md) | 契约、预算、测试单元、证据、SHADOW 与报告规则 |
| [外部调用 API](external_api.md) | REST v1 鉴权、端点、字段、错误与示例 |
| [MCP](mcp.md) | stdio / streamable HTTP 接入与工具清单 |
| [工具目录](tool_catalog.md) | 本机工具发现、适配器、状态与限制 |
| [Docker](docker.md) | 容器构建、环境变量、持久化与平台差异 |
| [验证](refactor_acceptance.md) | 当前测试基线、执行命令与限制 |
| [CI/CD](ci_cd.md) | 常见流水线接入方式 |
| [更新日志](../CHANGELOG.md) | 版本摘要与发布说明入口 |

## 发布说明

- [2.1.5](release_2.1.5.md)：主线输出、异步审查与报告体验
- [2.1.4](release_2.1.4.md)：业务探索与提前收尾检查
- [2.1.3](release_2.1.3.md)：取消默认累计资源限制
- [2.1.2](release_2.1.2.md)：上下文按需归档
- [2.1.1](release_2.1.1.md)：累计 Token 预算与上下文修复
- [2.1.0](release_2.1.0.md)：连续主线、工具适配与发布基线

## 历史设计资料

以下文档保留用于追溯设计过程，不代表当前实现：

- [重构差距分析与实施计划](refactor_gap_analysis_and_plan_20261016.md)
- [设计缺陷分析](design_review_20260827.md)
- [Agent 提示词评审](agent_prompts_review.md)
- [Token 优化方案](token_optimization_plan.md)
- [优化进度](optimization_progress_20261016.md)
- [优化策略](optimization_strategy_20261010.md)
- [外部调用设计](external_api_design.md)

## 维护约定

- 协议字段变化：更新 `protocol.md`、`external_api.md` 和 `mcp.md`。
- 组件边界变化：更新 `architecture.md`。
- 发布前：更新 `CHANGELOG.md` 与对应 `release_*.md`。
- 不提交真实目标数据、凭据、数据库、日志或扫描结果。

