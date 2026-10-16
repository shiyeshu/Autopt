# 重构验收与授权测试入口

当前完成启动与集成验收，可进入实际授权测试。默认引擎仍为 legacy，shadow 默认关闭；真实模型质量评估后再决定是否切换默认。

## 重复执行验收

在项目根目录 PowerShell 中运行：

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
.\venv\Scripts\python.exe verify_migrations.py
.\venv\Scripts\python.exe regression_runner.py --offline --output data/engine_comparison.json
Push-Location web
npm run build
Pop-Location
.\venv\Scripts\python.exe smoke_app.py
```

2026-10-16 本机结果：

| 验收项 | 结果及覆盖范围 |
| --- | --- |
| Python 回归 | 45/45，包含真实 legacy 图节点、continuous Agent 工具循环，以及真实子进程访问本机 HTTP 服务 |
| 引擎对照 | 两边各 5/5；每边 4 次目标请求、1 次适配请求，均为固定响应替身 |
| 数据库 | 当前工作库无 schema 缺项，SQLite quick_check=ok；新库、旧库数据保留、重复迁移及缺列诊断均有测试，启动调用同一 schema 检查 |
| Shadow | 假设版本失效不创建锁；累计 token、解析失败计费、超额输出拒绝、预算耗尽不再调度均有测试 |
| 启动/API | 真实 Uvicorn 子进程：两种 health、登录、退出、会话失效、UI/API Key 未鉴权拒绝、任务状态均通过 |
| 前端 | Vite 构建通过；首页及嵌套页面返回 SPA，JS/CSS 实际 HTTP 获取通过 |

`smoke_app.py` 使用自动选择的本机端口与临时数据库，结束后停止子进程，不使用当前用户的密码或改动其业务数据。它验证 HTTP 与构建资源，不模拟浏览器交互或向外部目标提交任务。

`verify_migrations.py` 会应用正常幂等迁移再检查 schema/完整性；升级现有部署前应保留数据库备份。支持通过 `AUTOPT_DB_PATH` 指定隔离数据库（默认仍是 `data/autopt.db`）；该环境变量必须在启动 Python 前设置。应用启动会检查 schema，缺列时返回明确错误。

## 启动与引擎选择

```powershell
.\venv\Scripts\python.exe server.py
```

默认入口是 http://127.0.0.1:8080 。使用已有账号登录，在模型设置中确认模型 API 配置，再提交明确授权范围内的目标。

UI 创建任务保持默认 legacy。测试 continuous 时，向已登录的 `POST /api/mission/start` 提交：

```json
{
  "target": "http://127.0.0.1:5000",
  "max_rounds": 3,
  "requirement": "仅测试本地隔离靶场中明确授权的接口",
  "engine": "continuous",
  "shadow_review": "async"
}
```

请求需要登录返回的 Bearer token；外部自动化使用带 API Key 的 `POST /api/v1/missions`，也接受这两个选项。上面的地址是示例，需替换为实际运行的授权目标。关闭 shadow 使用 `"shadow_review":"off"`，回退引擎使用 `"engine":"legacy"`。

## 对照与限制

`--offline` 执行真实生产节点/工具循环，模型输出和执行后端均为替身；报告保留逐 fixture 的角色调用、证据事件、动作与决策计数。它验证集成与状态链路，不测真实模型质量、延迟或真实目标漏洞检出率。阴性 fixture 数是预期用例分类，不能解读为实际已确认漏洞/阴性发现数。

如需接入其他受控回归环境，可运行：

```powershell
.\venv\Scripts\python.exe regression_runner.py --legacy your_module:legacy --continuous your_module:continuous --output data/live_comparison.json
```

适配器签名为 `runner(fixture: RegressionFixture) -> dict`，两边收到同一组 fixture。返回 `passed`、`statuses`、`target_requests`、`adaptation_requests`、`expected_finding_status` 以及必要审计字段。适配器自行负责目标映射与授权边界；命令不会自行选择或扫描外部目标。

Shadow token 统计依据模型提供者返回的 `usage_metadata.total_tokens`。单次响应可能使累计值超过上限，该输出会被拒绝并阻止后续调用；这是调用后累计预算控制。提供者未返回 usage 时无法精确计数，不能当作严格的费用上限。影子模式保持可选。

未进行真实模型/外部目标质量对照，也未完成浏览器自动化交互验收；这些结果不由本机离线与 HTTP smoke 检查推断。

## task_65 网站侦察失败修复

用户实测暴露了先前验收遗漏的脚本分支缺陷：

- 模型工具循环耗尽 4 步时，返回了最后的工具结果而非脚本结果 JSON；脚本虽然写入并通过语法检查，但路径丢失，执行器没有发出目标请求。现在预留一次不带执行工具的最终答复；路径恢复只允许来自本次调用成功写入、且通过路径/文件检查的唯一脚本，不再依赖文件名和时间猜测。显式脚本错误保持失败。
- 指挥官的“尚未达成完成标准，不输出 TASK_DONE”被子串检测误判为完成。现在只识别最终独立一行 TASK_DONE，完成轮次也会先归档并更新 current_round。
- 非零退出的进程不再显示“执行完成”；返回明确退出码、标准输出和标准错误，长标准输出不会淹没错误信息。Python 脚本使用当前虚拟环境解释器执行。

新增回归实际执行 file_write → 语法检查 → 最终 JSON → executor → 本机 HTTP，取得 200 和预期正文，验证没有在准备阶段提前访问目标；另验证无最终 JSON 时的文件交接、否定完成标志下的多轮继续，以及非零退出的错误信息。

对原任务目标首页通过实际执行器发出过一次 GET，返回 HTTP 403。该结果证明本次请求到达 HTTP 服务并遭拒绝，不代表原任务已取得网站侦察结果，也不推断为 WAF/特定访问策略。没有重新运行原任务的扫描脚本。
