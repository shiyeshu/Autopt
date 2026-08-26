# AutoPT 外部调用 API（v1）

> 用于 **CI/CD 流程、脚本、其他工具**以服务端方式调用 AutoPT：提交渗透测试任务、轮询状态、获取结构化最终结果、下载报告。
> 设计文档见 [external_api_design.md](./external_api_design.md)。
> MCP 调用（Claude Desktop / Cursor / Agent）见 [mcp.md](./mcp.md)。

## 1. 快速开始

### 1.1 创建 API Key（推荐：Web 设置页）

登录 Web 界面 → **系统设置 → 外部调用 API**：

- 点击 **新建 API Key**，填写名称（如 `jenkins-prod`）并勾选作用域
- 创建成功后**明文 Key 只显示一次**，立即复制保存；关闭后无法再次查看（只能删除重建）
- 支持：启用/禁用（即时生效）、删除、查看调用审计日志
- Key 写入数据库后**立即生效，无需重启进程**

### 1.2 创建 API Key（备用：命令行，明文只显示一次）

```bash
cd D:\project\autopt
venv\Scripts\python.exe api_keys.py create jenkins-prod --scopes mission --user ops
```

输出示例：

```
  ID      : 1
  名称    : jenkins-prod
  作用域  : mission
  前缀    : apt_1a2b3c4d
  Key     : apt_live_<64位hex>   ← 只显示这一次，请立即保存
 调用方式: Authorization: Bearer <Key>
```

其他管理命令：

```bash
venv\Scripts\python.exe api_keys.py list                 # 列出（仅前缀）
venv\Scripts\python.exe api_keys.py disable 1            # 禁用（立即失效）
venv\Scripts\python.exe api_keys.py enable 1             # 启用
venv\Scripts\python.exe api_keys.py delete 1             # 删除
```

> Web 设置页与 CLI 均操作同一个数据库，创建/禁用/启用/删除全部**即时生效**，都不需要重启服务。

### 1.3 作用域（scopes，逗号分隔）

| 作用域 | 可调接口 | 继承 |
|---|---|---|
| `mission` | 提交/停止/输入 + 全部下游 | ⊃ report、consult、cve、read |
| `report` | 结果、报告下载 | ⊃ read |
| `consult` | 任务咨询 | — |
| `cve` | 漏洞情报查询 | — |
| `read` | 任务列表/状态 | — |

默认 `mission`（最常用）。

### 1.3 调用约定

- 所有接口（除 `/health`）需 Header：`Authorization: Bearer <API Key>`
- 请求/响应均为 JSON（UTF-8）
- 任务为**异步执行**：提交 → 轮询状态 → 取结果

---

## 2. 接口清单

### 2.0 健康检查（无需 Key）

```
GET /api/v1/health
```

```json
{"ok": true, "app": "AutoPT", "api": "v1", "version": "2.0"}
```

### 2.1 提交任务（异步）

```
POST /api/v1/missions
```

请求体：

```json
{
  "target": "auth.example.com",
  "max_rounds": 30,
  "requirement": "重点验证登录绕过与越权",
  "scene_id": null,
  "debate_limit": 3,
  "project_name": "sec-automation",
  "task_title": "CI 自动扫描",
  "wait_ms": 0
}
```

| 字段 | 说明 |
|---|---|
| `target` | **必填**，测试目标（仅限授权范围） |
| `max_rounds` | 对话式循环安全上限，默认 50，外部调用硬上限 200 |
| `requirement` | 启动时注入的用户需求/插话 |
| `scene_id` | 场景（企业自测/SRC/攻防/CTF，见 `/api/scenes`） |
| `project_name` | 按名称归属项目，不存在自动创建 |
| `wait_ms` | >0 时接口同步等待至完成/失败/停止（上限 300000ms），0=立即返回 |

响应（`202`）：

```json
{
  "ok": true,
  "task_id": 33,
  "status": "running",
  "target": "auth.example.com",
  "current_round": 0,
  "max_rounds": 30,
  "report_files": [],
  "links": {
    "status": "/api/v1/missions/33",
    "result": "/api/v1/missions/33/result"
  }
}
```

### 2.2 查询状态

```
GET /api/v1/missions/{task_id}
```

响应：`task_id / status(running|completed|stopped|failed) / current_round / max_rounds / report_files / error(失败时) / result_url`。

### 2.3 获取最终结果

```
GET /api/v1/missions/{task_id}/result
```

未完成时返回 `200` + `status=running`（含当前进度），调用方继续轮询。完成时返回结构化结果：

```json
{
  "task_id": 33,
  "status": "completed",
  "target": "auth.example.com",
  "current_round": 12,
  "report_md": "## 渗透测试报告\n...(Markdown 全文内联)",
  "cves": ["CVE-2024-1234"],
  "assets": [{"asset_type": "ip", "value": "1.2.3.4", "detail": ""}],
  "message_count": 40,
  "messages": [{"role": "assistant", "round": 1, "content": "策略..."}],
  "log_tail": "...最后 2000 字符执行证据链...",
  "report_files": [
    {"name": "autopt_20260821_193004_auth.example.com.md", "type": "md", "size": 10240},
    {"name": "autopt_20260821_193004_auth.example.com.html", "type": "html", "size": 51200}
  ],
  "report_download_urls": {
    "md": "/api/v1/missions/33/report?format=md",
    "html": "/api/v1/missions/33/report?format=html",
    "txt": "/api/v1/missions/33/report?format=txt",
    "pdf": "/api/v1/missions/33/report?format=pdf"
  }
}
```

### 2.4 下载报告文件

```
GET /api/v1/missions/{task_id}/report?format=md|html|txt|pdf
```

### 2.5 插话 / 继续

```
POST /api/v1/missions/{task_id}/input
```

```json
{"content": "追加一条需求：关注响应头安全配置", "rounds": null}
```

运行中 → 插话；已停止 → 以原任务为基底继续执行。

### 2.6 停止任务

```
POST /api/v1/missions/{task_id}/stop
```

### 2.7 任务列表

```
GET /api/v1/missions?limit=20&status=completed&project_id=1
```

### 2.8 任务咨询（基于任务上下文问答）

```
POST /api/v1/consult/{task_id}
{"question": "第 3 轮为什么选择这条命令？"}
```

### 2.9 漏洞情报查询

```
GET /api/v1/cve/CVE-2024-1234
```

返回 CVSS 向量、CWE、描述、神龙/Aliyun AVD 链接。

---

## 3. CI/CD 示例

### 3.1 Bash（Linux CI）

```bash
#!/usr/bin/env bash
set -euo pipefail
BASE="http://127.0.0.1:8080"
KEY="apt_live_xxx"

# 1) 提交任务
TASK=$(curl -sf -X POST "$BASE/api/v1/missions" \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"target":"auth.example.com","max_rounds":30,"requirement":"登录绕过专项","project_name":"ci-auto"}' \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['task_id'])")
echo "task_id=$TASK"

# 2) 轮询（建议间隔 10s，超时 30 分钟）
for i in $(seq 1 180); do
  ST=$(curl -sf "$BASE/api/v1/missions/$TASK" -H "Authorization: Bearer $KEY" \
        | python3 -c "import sys,json;print(json.load(sys.stdin)['status'])")
  echo "poll $i: $ST"
  [ "$ST" = "completed" ] && break
  [ "$ST" = "failed" ] && { echo "任务失败"; exit 1; }
  sleep 10
done

# 3) 取最终结果并提取报告/资产
curl -sf "$BASE/api/v1/missions/$TASK/result" -H "Authorization: Bearer $KEY" > result.json
python3 -c "
import json
d = json.load(open('result.json'))
print('状态:', d['status'])
print('CVE:', d['cves'])
print('报告长度:', len(d['report_md']))
open(f'report_{d[\"task_id\"]}.md','w').write(d['report_md'])
"
```

### 3.2 PowerShell（Windows CI）

```powershell
$BASE = "http://127.0.0.1:8080"
$KEY  = "apt_live_xxx"
$H = @{ Authorization = "Bearer $KEY" }

$task = Invoke-RestMethod -Method Post -Uri "$BASE/api/v1/missions" -Headers $H `
  -ContentType "application/json" `
  -Body '{"target":"internal.example.com","max_rounds":20,"project_name":"ci-win"}'
$task.task_id

# 轮询
do {
  Start-Sleep -Seconds 10
  $st = Invoke-RestMethod -Uri "$BASE/api/v1/missions/$($task.task_id)" -Headers $H
} while ($st.status -in @("running"))

Invoke-RestMethod -Uri "$BASE/api/v1/missions/$($task.task_id)/result" -Headers $H `
  -OutFile "result_$($task.task_id).json"
```

### 3.3 GitLab CI 片段

```yaml
autopt-scan:
  stage: security
  script:
    - export TASK=$(curl -sf -X POST "$AUTOPT_URL/api/v1/missions" -H "Authorization: Bearer $AUTOPT_KEY" -H "Content-Type: application/json" -d '{"target":"'"$SCAN_TARGET"'","max_rounds":30,"project_name":"gitlab-ci"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['task_id'])")
    - while :; do ST=$(curl -sf "$AUTOPT_URL/api/v1/missions/$TASK" -H "Authorization: Bearer $AUTOPT_KEY" | python3 -c "import sys,json;print(json.load(sys.stdin)['status'])"); echo "status=$ST"; [ "$ST" = "completed" ] && break; [ "$ST" = "failed" ] && exit 1; sleep 15; done
    - curl -sf "$AUTOPT_URL/api/v1/missions/$TASK/result" -H "Authorization: Bearer $AUTOPT_KEY" -o autopt_result.json
    - cat autopt_result.json
  artifacts:
    paths: [autopt_result.json]
```

---

## 4. 错误码

| HTTP | 场景 |
|---|---|
| 400 | 参数错误（如 target 为空、CVE 格式错误） |
| 401 | 未带 Key / Key 无效或已禁用 |
| 403 | Key 缺少所需作用域 |
| 404 | 任务/报告/CVE 不存在 |
| 202 | 任务提交成功（异步执行中） |

错误响应体：`{"detail": "错误说明"}`。

---

## 5. 安全说明

1. **仅限授权目标**：外部调用与 GUI 一样，仅用于授权的安全测试，责任由调用方承担。
2. Key 哈希存储、可启用/禁用/删除；Web 设置页可管理，`api_keys.py list` 只见前缀。
3. 全部调用写入 `call_logs` 审计表（谁、何时、调了什么、任务）。
4. v1 只开放"任务执行/结果/只读查询"，不开放设置、Agent、Skill、RAG 修改等管理接口。
5. **网关策略**（Web「系统设置 → 外部调用 API」可配，DB settings，即时生效）：
   - `EXT_API_RATE_LIMIT`：每分钟每 Key 请求上限（0 = 不限，默认 60；v1 与 MCP 共享预算）
   - `EXT_API_ALLOWED_IPS`：逗号分隔 IP 白名单（空 = 不限制；命中返回 403）
6. 生产环境建议：AutoPT 服务仅内网可达 + 反向代理限制来源 IP。