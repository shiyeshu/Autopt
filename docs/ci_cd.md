# AutoPT CI/CD 集成指南（全场景版）

> AutoPT 通常部署在**内网**，而 CI 平台五花八门：GitHub Actions / GitLab CI / Jenkins / Azure DevOps，runner 可能同机、同内网、也可能在公网。
> 本文按 **「CI Runner 的位置」** 分类，覆盖所有组合，每种情况给出可直接复制的配置。
> 调用协议统一为 REST v1（`/api/v1/*`，异步任务模型：提交 → 轮询 → 取结果）。

> **GitLab 现状：** 已支持 GitLab CI 通过 REST v1 提交、轮询和获取 AutoPT 任务；尚未实现原生读取 GitLab Issue / Merge Request、回写评论、标签或流水线状态。

---

## 0. 决策树（先定位你的情况）

```
AutoPT 部署在哪？
│
├── 内网（绝大多数场景）
│   │
│   ├── CI Runner 在哪？
│   │   │
│   │   ├─【情况 1】Runner 与 AutoPT 同机
│   │   │      → 直接用 http://127.0.0.1:8080
│   │   │
│   │   ├─【情况 2】Runner 与 AutoPT 同内网、不同机器
│   │   │      → 内网地址或 nginx 反代 http://autopt:8080
│   │   │
│   │   └─【情况 3】Runner 在公网（GitHub hosted / GitLab cloud / Azure hosted）
│   │          公网 Runner 默认无法访问内网 AutoPT，三种打通方式：
│   │          ├─ ▶ 首选【情况 4】在内网装 self-hosted runner（最干净）
│   │          ├─ 【情况 5】SSH 隧道：Runner 经跳板机 SSH 转发到内网 8080
│   │          │            （零新增依赖，要求内网有可达的 SSH 出口）
│   │          └─ 【情况 6】临时隧道：cloudflared / frp / ngrok 把 8080 暴露出去
│   │                     （无 SSH 时的最后手段，必须配好鉴权与限流）
│   │
│   └── 无法打通网络？→ 仍建议内网部署 runner（情况 4），不要绕过协议
│
└── 云上 / 公网部署 AutoPT
       └─【情况 7】HTTPS 反代 + API Key（配限流/白名单）
```

> 一句话总结：**Runner 越靠近 AutoPT 越好**。公网 hosted runner 需要额外打通手段；如果可能，优先把 runner 也放到内网。

---

## 准备（所有情况共用）

**1. 建 API Key**：Web 界面 → 侧边栏「外部调用」→ API Key → 新建（作用域 `mission`）。明文只显示一次，存入 CI 的 Secrets / Credentials。

**2. 冒烟测试**（先验证连通再上流水线）：

```bash
curl -s "$AUTOPT_URL/api/v1/health"
# {"ok":true,"app":"AutoPT","api":"v1","version":"2.1.5"}
```

**3. 通用流水线脚本**：放到调用方仓库 `scripts/autopt_scan.sh`（所有情况复用，差异只在 `AUTOPT_URL` 怎么填）：

```bash
#!/usr/bin/env bash
set -euo pipefail
BASE="${AUTOPT_URL:?需要设置 AUTOPT_URL}"
KEY="${AUTOPT_API_KEY:?需要设置 AUTOPT_API_KEY}"
TARGET="${TARGET:?需要设置 TARGET}"                  # 仅限授权目标
REQUIREMENT="${REQUIREMENT:-常规安全检查}"
MAX_ROUNDS="${MAX_ROUNDS:-30}"
POLL_INTERVAL="${POLL_INTERVAL:-15}"                  # 秒（默认限流 60/min 下安全）
POLL_MAX="${POLL_MAX:-240}"                           # 约 60 分钟上限

echo "== [1/3] 提交任务: $TARGET =="
TASK=$(curl -sf -X POST "$BASE/api/v1/missions" \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d "{\"target\":\"$TARGET\",\"max_rounds\":$MAX_ROUNDS,\"requirement\":\"$REQUIREMENT\",\"engine\":\"continuous\",\"shadow_review\":\"off\",\"project_name\":\"ci\"}" \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['task_id'])")
echo "task_id=$TASK"

echo "== [2/3] 轮询状态 =="
ST="running"
for i in $(seq 1 "$POLL_MAX"); do
  ST=$(curl -sf "$BASE/api/v1/missions/$TASK" -H "Authorization: Bearer $KEY" \
        | python3 -c "import sys,json;print(json.load(sys.stdin)['status'])")
  echo "[$i] $ST"
  case "$ST" in
    completed) break ;;
    failed)   echo "任务失败，详情见下：" >&2
              curl -sf "$BASE/api/v1/missions/$TASK" -H "Authorization: Bearer $KEY" >&2; exit 1 ;;
    stopped)  echo "任务被停止" >&2; exit 1 ;;
  esac
  sleep "$POLL_INTERVAL"
done
[ "$ST" = "completed" ] || { echo "轮询超时" >&2; exit 1; }

echo "== [3/3] 取结果并落盘 =="
curl -sf "$BASE/api/v1/missions/$TASK/result" -H "Authorization: Bearer $KEY" -o autopt_result.json
python3 - <<'EOF'
import json
d = json.load(open('autopt_result.json', encoding='utf-8'))
assert d['status'] == 'completed', d.get('status')
open('autopt_report.md', 'w', encoding='utf-8').write(d.get('report_md', ''))
print('CVE 列表:', d.get('cves'))
print('资产数量:', len(d.get('assets', [])))
EOF
echo "完成：autopt_result.json / autopt_report.md"
```

结果字段：`report_md`（Markdown 全文）、`cves`、`assets`、`messages`、`report_download_urls`（md/html/txt/pdf 原件下载）。

---

## 情况 1：Runner 与 AutoPT 同机 ✅ 零配置

适用：Jenkins master 跑在 AutoPT 那台机器、self-hosted runner 与 AutoPT 同机、本机 cron 脚本。

```bash
export AUTOPT_URL=http://127.0.0.1:8080
# GitHub Actions self-hosted runner 装在同一台机器时同理（地址不变）
```

---

## 情况 2：Runner 与 AutoPT 同内网、不同机器

适用：内网 Jenkins 服务器 / 内网 self-hosted runner 访问内网另一台的 AutoPT。

直接使用 AutoPT 内网地址即可；更稳的做法加一层 nginx 反代（统一入口、可加 TLS）：

```bash
# 直接内网地址（无反代时）
export AUTOPT_URL=http://192.168.1.50:8080

# 或经内网 nginx 反代（推荐，见下方配置，TLS 可选）
export AUTOPT_URL=https://autopt.internal.example.com
```

```nginx
# AutoPT 机上或内网网关的 nginx 反代
server {
    listen 443 ssl;
    server_name autopt.internal.example.com;
    # ssl_certificate ...（内网 CA 或自签）
    location /api/v1/     { proxy_pass http://127.0.0.1:8080; }
    location /mcp/        { proxy_pass http://127.0.0.1:8080; }
    location /api/health  { proxy_pass http://127.0.0.1:8080; }
}
```

---

## 情况 3：公网 hosted Runner + 内网 AutoPT（问题根源）

GitHub **hosted** runner / GitLab **cloud** runner / Azure **hosted** agent 都在公网，**默认连不进你的内网**。三条路按推荐顺序：

| 方案 | 推荐度 | 一句话 |
|---|---|---|
| 【情况 4】内网部署 self-hosted runner | ⭐⭐⭐ 首选 | Runner 进内网，与 AutoPT 同网，无暴露、无隧道 |
| 【情况 5】SSH 隧道 | ⭐⭐ | 内网有可达 SSH 出口时，Runner 建隧道访问 8080 |
| 【情况 6】临时隧道（cloudflared/frp/ngrok） | ⭐ 最后手段 | 无 SSH 时把 8080 短暂暴露，依赖 Key 鉴权防护 |

---

## 情况 4：内网部署 Self-hosted Runner（公网 CI 平台 + 内网 AutoPT 首选）

Runner 装在内网（可以和 AutoPT 同一台，即退化到情况 1），CI 平台还是原来的（GitHub/GitLab/Azure）。

### GitHub Actions（self-hosted）

```bash
# 内网机器上
mkdir runner && cd runner
curl -o actions-runner-linux-x64.tar.gz -L \
  https://github.com/actions/runner/releases/download/v2.319.1/actions-runner-linux-x64-2.319.1.tar.gz
tar xzf ./actions-runner-linux-x64.tar.gz
# token 在仓库 Settings → Actions → Runners → New self-hosted runner 获取
./config.sh --url https://github.com/your-org/your-repo --token XXX
./run.sh
```

```yaml
# workflow：runner 换标签即可，其余不变
jobs:
  scan:
    runs-on: [self-hosted, linux]        # ← 原 ubuntu-latest 换成 self-hosted
    env:
      AUTOPT_URL: http://127.0.0.1:8080  # 内网 runner 直连，甚至同机
      ...
```

### GitLab CI（runner 内网注册）

```bash
# 内网机器上
curl -L "https://packages.gitlab.com/install/repositories/runner/gitlab-runner/script.deb.sh" | sudo bash
sudo apt-get install gitlab-runner
sudo gitlab-runner register \
  --url https://gitlab.com --token <PROJECT_RUNNER_TOKEN> \
  --executor shell --tag-list "autopt" --description "autopt-ci-runner"
sudo gitlab-runner run
```

```yaml
# .gitlab-ci.yml
autopt-scan:
  stage: security
  tags: [autopt]                        # ← 指定内网 runner
  variables:
    TARGET: "example.com"
  script:
    - bash scripts/autopt_scan.sh
  artifacts:
    paths: [autopt_result.json, autopt_report.md]
```

### Azure DevOps（self-hosted agent）

`Project Settings → Agent pools → Default → New agent` 按引导下载 agent 包，内网机器执行 `./config.sh --unattended --url https://dev.azure.com/org --auth PAT --token XXX`，流水线里 `pool: Default` 即用内网 agent。

> 推荐原因：Runner 进内网后，AutoPT 完全不需要暴露；CI 平台侧只是"换了个 runner"，业务无变化。

---

## 情况 5：SSH 隧道（有内网 SSH 出口时的零额外依赖方案）

前提：内网有 **CI 可 SSH 登录**的主机（通常是 AutoPT 本身，或内网跳板机）。
做法：Runner 在 job 中先建一条本地 SSH 隧道，把内网 8080 映射到 runner 本机端口，然后 `AUTOPT_URL` 指向本机映射端口。

```bash
# GitHub Actions / GitLab cloud / Azure hosted：job 第一步建立隧道
#   把 CI 放的 SSH 私钥写进 ~/.ssh/，然后：
ssh -o StrictHostKeyChecking=no -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 \
    -N -L 18080:127.0.0.1:8080 user@autopt-host-or-jump &
sleep 2
export AUTOPT_URL=http://127.0.0.1:18080     # 之后的请求都走隧道
export AUTOPT_API_KEY="$AUTOPT_API_KEY"
bash scripts/autopt_scan.sh
```

要点：
- `user@host` 是内网跳板机（如果 AutoPT 那台机器开了 SSH，直接用它的地址，转发目标就是 `127.0.0.1:8080`）
- SSH 私钥放入 CI Secrets（如 GitHub Actions 的 `SSH_PRIVATE_KEY`），不要在仓库明文
- `-f` 可后台化；job 结束隧道进程自动随容器销毁
- 隧道只建在 job 生命周期内，**不改变 AutoPT 的网络暴露面**

---

## 情况 6：临时隧道（最后手段：cloudflared / frp / ngrok）

无 SSH、又必须用公网 hosted runner 时的办法：把内网 8080 短暂暴露一个公网地址。
**安全前提**：AutoPT 本身已有 API Key 鉴权（所有接口必须带 `Bearer`），公网地址仅做端口转发；
同时建议在「外部调用 → 网关策略」开启**限流**（如 30/min），并尽快吊销不再用的地址。

### 6a. cloudflared quick tunnel（最简单，地址随机、会话级）

```bash
# 内网 AutoPT 机器或内网任意一台可达 8080 的机器
cloudflared tunnel --url http://127.0.0.1:8080
# 输出类似: https://random-name.trycloudflare.com
# 在使用期间保持该进程运行（service/systemd 方式见 frp）
```

CI 里：
```bash
export AUTOPT_URL=https://random-name.trycloudflare.com
export AUTOPT_API_KEY=apt_live_xxx
bash scripts/autopt_scan.sh
```

缺点：地址随机且进程退出即失效，适合临时演示；长期使用建议 frp 固定子域名。

### 6b. frp（固定域名、适合长期）

```ini
# 公网 VPS 上 frps.toml
bindPort = 7000
subDomainHost = frp.example.com
```

```ini
# 内网 AutoPT 机器 frpc.toml
serverAddr = "vps.example.com"
serverPort = 7000
[[proxies]]
name = "autopt"
type = "https"
customDomains = ["autopt.frp.example.com"]
[proxies.plugin]
type = "https2http"
localAddr = "127.0.0.1:8080"
```

```bash
export AUTOPT_URL=https://autopt.frp.example.com
```

### 6c. ngrok

```bash
ngrok http 8080 --basic-auth=<user>:<pass>   # 可选再加一层 HTTP Basic
# 得到 https://xxx.ngrok-free.app
```

---

## 情况 7：AutoPT 已在公网 / 云上部署

直接 HTTPS 反代后暴露给任意 CI：

```nginx
server {
    listen 443 ssl;
    server_name autopt.example.com;
    ssl_certificate     /etc/nginx/ssl/autopt.crt;
    ssl_certificate_key /etc/nginx/ssl/autopt.key;
    location /api/v1/    { proxy_pass http://127.0.0.1:8080; }
    location /mcp/       { proxy_pass http://127.0.0.1:8080; }
}
```

```bash
export AUTOPT_URL=https://autopt.example.com
export AUTOPT_API_KEY=apt_live_xxx
bash scripts/autopt_scan.sh
```

安全：开启限流（建议 30-60/min）；公网 CI 出口 IP 不固定，**不要配 IP 白名单**，只靠 Key 鉴权；Key 按 CI 用途单独建、可独立吊销。

---

## 各 CI 平台完整示例

### GitHub Actions（hosted runner + 隧道，或换 self-hosted 见情况 4）

仓库 `Settings → Secrets and variables → Actions` 新建 secret：`AUTOPT_URL`、`AUTOPT_API_KEY`（隧道方案再加 `SSH_PRIVATE_KEY`）。

```yaml
name: autopt-scan
on:
  workflow_dispatch:
    inputs:
      target:
        description: 测试目标（仅授权范围）
        required: true
      requirement:
        description: 测试需求
        required: false
        default: 常规安全检查
jobs:
  scan:
    runs-on: ubuntu-latest          # hosted runner；内网 runner 时改 [self-hosted, linux]
    steps:
      - uses: actions/checkout@v4
      # 情况 5（SSH 隧道）时启用；hosted runner 连内网必选其一（隧道/穿透/自托管）
      - name: 建立 SSH 隧道到内网 AutoPT
        if: env.TUNNEL_ENABLED == 'true'
        env:
          SSH_KEY: ${{ secrets.SSH_PRIVATE_KEY }}
        run: |
          mkdir -p ~/.ssh && echo "$SSH_KEY" > ~/.ssh/id_ed25519 && chmod 600 ~/.ssh/id_ed25519
          ssh -o StrictHostKeyChecking=no -o ExitOnForwardFailure=yes -N -L 18080:127.0.0.1:8080 user@jump.internal &
          sleep 3
          curl -sf http://127.0.0.1:18080/api/v1/health >/dev/null && echo "隧道 OK"
          echo "AUTOPT_URL=http://127.0.0.1:18080" >> "$GITHUB_ENV"
      - name: 跑 AutoPT 扫描
        env:
          AUTOPT_URL: ${{ secrets.AUTOPT_URL }}
          AUTOPT_API_KEY: ${{ secrets.AUTOPT_API_KEY }}
          TARGET: ${{ github.event.inputs.target }}
          REQUIREMENT: ${{ github.event.inputs.requirement }}
        run: bash scripts/autopt_scan.sh
      - name: 上传结果
        uses: actions/upload-artifact@v4
        with:
          name: autopt-result
          path: |
            autopt_result.json
            autopt_report.md
```

### GitLab CI

- 公网 gitlab.com cloud runner 连内网 → 必须内网自托管 runner（情况 4）或隧道（情况 5/6）
- 项目 `Settings → CI/CD → Variables`：`AUTOPT_URL`、`AUTOPT_API_KEY`（勾 **Masked**）

```yaml
autopt-scan:
  stage: security
  tags: [autopt]                    # 内网自托管 runner 标签；cloud runner 别加
  variables:
    TARGET: "example.com"
    REQUIREMENT: "常规安全检查"
  script:
    - bash scripts/autopt_scan.sh
  artifacts:
    paths: [autopt_result.json, autopt_report.md]
    expire_in: 7 days
```

### Jenkins

Jenkins master 通常就在内网（情况 1/2），无需隧道。若用云端 agent，则 agent 需能连内网（SSH agent 或隧道）。

`Manage Jenkins → Credentials` 添加 **Secret text** `autopt-api-key`：

```groovy
pipeline {
  agent any
  environment {
    AUTOPT_URL = 'http://127.0.0.1:8080'           // 内网地址；非同机改内网 IP
    AUTOPT_API_KEY = credentials('autopt-api-key')
  }
  stages {
    stage('AutoPT 扫描') {
      steps { sh 'TARGET="example.com" REQUIREMENT="常规安全检查" bash scripts/autopt_scan.sh' }
    }
  }
  post {
    success { archiveArtifacts artifacts: 'autopt_result.json, autopt_report.md' }
  }
}
```

### Azure DevOps

- hosted agent 连内网 → 自托管 agent（情况 4）或隧道
- `Library → Variable group` 放 `AUTOPT_URL` / `AUTOPT_API_KEY`（Key 勾 Secret）

```yaml
trigger: none

pool: Default                 # 内网自托管 agent 池
variables:
  - group: autopt-conn        # VARIABLE_GROUP 里含 AUTOPT_URL / AUTOPT_API_KEY
  - name: TARGET
    value: example.com

steps:
  - script: bash scripts/autopt_scan.sh
  - publish: autopt_result.json
    artifact: autopt-result
  - publish: autopt_report.md
    artifact: autopt-report
```

---

## 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| `connection refused` | 网络没打通：先 curl health；按决策树核对 runner 位置对应的方案 |
| `401 无效或已禁用的 API Key` | Key 抄错 / 被禁用 / 已删除；在「外部调用」页检查 |
| `403 来源 IP 不在白名单` | 配了 IP 白名单但 runner IP 不在；公网 CI 不要配白名单 |
| `429 请求过于频繁，已限流` | 默认 60/min/Key；轮询间隔 ≥1s 即可，建议 15s；可在「网关策略」调大 |
| 隧道地址随机、job 间不稳定 | 情况 5/6 的隧道随 job 生命周期；长期固定用 frp 定域名或 self-hosted runner |
| 任务耗时超过流水线超时 | 调小 `max_rounds`，或拆分成多次调用 |
| 想拿 md/html/pdf 原件 | `result.report_download_urls`（如 `?format=pdf`） |
| 网络实在无法打通 | 不接受裸奔方案：内网部署 runner（情况 4）始终可行 |

## 安全清单（所有情况）

- 只对**授权目标**发起扫描
- **Key 只进 CI Secrets**，绝不进代码仓库；每个用途单独建 Key，可独立吊销
- 公网 exposure（情况 6/7）三件套：**HTTPS + API Key 鉴权 + 限流**；白名单只适合固定出口 IP
- SSH 隧道/Self-hosted runner 把密钥存在 CI Secrets 与 runner 本地，注意内网机器本身的安全
- 隧道进程只存活于 job 生命周期；frp 等长期隧道务必用固定域名 + 定期复查审计日志（「外部调用 → 调用审计」）
