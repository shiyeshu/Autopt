# AutoPT 验证与验收

> 适用版本：2.1.5。当前默认引擎为 `continuous`，`legacy` 仅用于显式兼容。

## 1. 当前基线

2026-10-20 本机结果：

| 项目 | 结果 |
| --- | --- |
| Python 回归 | `117/117` 通过 |
| 前端工具函数测试 | `3/3` 通过 |
| 前端生产构建 | `npm run build` 通过 |
| 浏览器验收 | 任务控制、日志、异步审查、资产图谱、报告中心 |

Python 测试覆盖：

- 任务契约、多目标范围、排除主机与作用域扩展。
- 连续 MAIN 单元、预算停止、续跑与用户插话。
- 工具目录、schema、脚本交接、真实子进程和 HTTP 工件。
- 事件、动作、假设、发现、证据 ID 与多任务隔离。
- SHADOW 调度、过期、失败、Token 统计与建议覆盖。
- 报告状态码分组、折叠、转义、已确认漏洞边界。
- 数据库迁移、外部 API、MCP、认证与 API Key。
- 连续 MAIN 的知识库检索、准备调用计量与“参考知识不等于目标证据”边界。

## 2. 复现命令

```powershell
# Python
.\venv\Scripts\python.exe -m unittest discover -s tests -v

# 前端
Push-Location web
node --test src/utils/*.test.js
npm run build
Pop-Location

# 迁移检查
.\venv\Scripts\python.exe scripts\verify_migrations.py
```

可选离线引擎对照：

```powershell
.\venv\Scripts\python.exe regression_runner.py --offline --output data/engine_comparison.json
```

浏览器验收：

```powershell
node scripts\acceptance\browser.cjs
```

脚本使用隔离 SQLite、本地 HTTP 服务和受控模型，不访问外部目标。截图默认写入 `data/acceptance/browser-*`。

## 3. 验收边界

### 已验证

- 新任务默认进入 `continuous`，显式选择才进入 `legacy`。
- `max_rounds=0` 表示自主结束；正数表示单元上限。
- 准备、schema、工件分析和报告不消耗测试单元。
- `knowledge_search` 只计入准备调用；返回的知识条目不会被当作目标证据。
- 目标请求、工具调用、模型调用、Token 和总时限分别累计。
- 用户插话在下一检查点读取；停止后续跑保留原任务契约与累计用量。
- SHADOW 异步运行，失败/过期可见，不直接创建漏洞。
- 报告只展示已确认漏洞；无发现时明确说明没有确认漏洞。
- 资产节点保留来源证据，不跨主机合并端口。
- 外部 API 与 MCP 共用 API Key、作用域、限流和审计。
- Windows 便携包可解压到新目录启动；归档完整性、清单校验和无本地凭据/任务数据检查通过。

### 未由离线测试证明

- 真实模型在任意目标上的漏洞检出率和误报率。
- 第三方工具内部请求数量的精确计量。
- 公网复杂网络、代理、CDN 和 WAF 下的行为。
- 长期运行的成本、内存和并发上限。

离线 fixture 的通过只证明状态、边界和报告链路，不证明真实攻击效果。

## 4. 发布前检查

```powershell
git status --short
git diff --check
.\venv\Scripts\python.exe -m unittest discover -s tests -v
Push-Location web; node --test src/utils/*.test.js; npm run build; Pop-Location
```

发布前还应：

- 执行 secret scan，并确认 Git 历史中没有真实凭据；公开仓库还需确认历史日志和报告不含不应公开的目标数据。
- 检查 `README.md`、`CHANGELOG.md` 和 `docs/` 的版本号一致。
- 确认 Docker 文档中的登录默认值与代码一致。
- 对发行包执行 SHA256 校验和验收摘要检查。

## 5. 历史修复记录

早期任务暴露过脚本路径丢失、否定完成标志被误判、非零退出显示为成功、报告混入平台诊断等问题。对应回归现由 `tests/test_probe_pipeline.py`、`tests/test_stable_missions.py` 和 `tests/test_mission_completion.py` 覆盖。

## 6. 相关文档

- [架构](architecture.md)
- [任务协议](protocol.md)
- [外部调用 API](external_api.md)
- [MCP](mcp.md)
- [文档索引](README.md)
