# AutoPT Docker 部署

> 将 AutoPT 打包为 **Linux 容器**：Web 界面 + REST/MCP 外部调用 + 多 Agent 任务引擎 + 内置 Linux 版安全工具集。
> 适合部署到 Linux 服务器 / 内网 / 云主机。Windows 本机开发仍推荐原生启动（`start.bat`，工具集为 Windows .exe，功能最完整）。

## 1. 前置条件

- Docker Engine 20.10+（含 Docker Desktop）
- Docker Compose v2（`docker compose` 命令）
- 可访问 PyPI（构建时安装 Python 依赖）；GitHub 可达性影响工具下载（见第 5 节）

## 2. 一分钟快速开始

```bash
# 在项目根目录
# 1) 准备环境变量（本仓库不提交 .env.example，按第 3 节手动创建 .env）

# 2) 构建并启动
docker compose up -d --build

# 3) 查看状态
docker compose ps
curl http://127.0.0.1:8080/api/v1/health
# {"ok":true,"app":"AutoPT","api":"v1","version":"2.1.5"}
```

访问 `http://127.0.0.1:8080`，账号为 `admin`。密码取自 `AUTH_PASSWORD`；未设置时首次启动随机生成，并写入 `data/initial-admin-password.txt`。

**常用命令**：

```bash
docker compose logs -f autopt     # 看日志
docker compose restart autopt     # 重启
docker compose down               # 停止（保留数据卷）
docker compose down -v            # 停止并删除数据（慎用，会清库）
```

## 3. 配置（环境变量）

`.env` 文件（与 `docker-compose.yml` 同目录，`${VAR:-default}` 自动读取）：

```bash
# ===== 必填 =====
OPENAI_API_KEY=sk-xxxx            # LLM 全局 Key（首次启动导入数据库，之后以数据库为准）

# ===== 可选 =====
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4o
# 各 Agent 独立 Key/BaseURL/模型（留空继承全局）：
STRATEGIST_MODEL=deepseek-chat
DEPUTY_MODEL=deepseek-chat
OPERATOR_MODEL=deepseek-chat
AUDITOR_MODEL=deepseek-chat
INSPECTOR_MODEL=deepseek-chat
HTML_REPORTER_MODEL=deepseek-chat
# 或仅设全局 OPENAI_API_KEY 即可

AUTH_PASSWORD=your-admin-password  # Web 登录密码；留空时首次启动随机生成
EMBEDDING_BASE_URL=https://api.siliconflow.cn/v1   # RAG 远程 embedding（可选）
EMBEDDING_API_KEY=sk-xxx
EMBEDDING_MODEL=BAAI/bge-m3
TZ=Asia/Shanghai
```

> 所有配置通过容器入口脚本**幂等导入**数据库（DB 为唯一权威源，之后可在 Web「模型配置」页修改，无需重建容器）。

## 4. 数据持久化

`docker-compose.yml` 将以下目录挂载到宿主机（对应容器内 `/opt/autopt/`）：

| 宿主机目录 | 内容 |
|---|---|
| `./data` | SQLite 数据库（任务/配置/Key/审计） |
| `./logs` | 任务日志（`logs/mission_*.log`） |
| `./reports` | 生成的报告（md/html） |
| `./task_workspace` | 各任务工作目录 |

重建/升级容器（`docker compose up -d --build`）不会丢数据。
任务根级文件（`mission.log` 等）在容器内，属于运行时杂项，不挂载。

## 5. 安全工具集（镜像内置）

镜像会安装 **Linux 版**工具到 `PATH`（AI 生成的命令可直接调用）：

- apt：`nmap`、`whois`、`curl`、`ping/dig`（dnsutils）
- pip：`sqlmap`、`dirsearch`
- GitHub Releases 静态二进制：`nuclei`、`httpx`、`katana`、`subfinder`、`ffuf`（linux-amd64，版本见 `docker/tools-install.sh` 顶部）

**GitHub 不可达/下载失败时**：构建不中断（仅告警），Web 服务可启动；把对应工具的 linux-amd64 二进制手动放进 `./docker/tools/` 目录（构建时优先复制到 `/usr/local/bin`），重新 `docker compose build` 即可补齐。

> 注意：项目自带 `aptools/` 是 **Windows .exe**，不会进入 Linux 镜像（见 `.dockerignore`）。

## 6. 平台差异说明

| 能力 | Windows 原生 | Docker(Linux) |
|---|---|---|
| 命令沙箱 | Job Object（内存/进程数限制） | 降级为无限制（依赖容器隔离） |
| 任务停止 | Job Object 树杀 | 进程组 SIGTERM（已适配） |
| 工具集 | aptools 内置 .exe，开箱即用 | 镜像内置 Linux 版（见第 5 节） |
| WHOIS | 系统 whois | 镜像内 whois |

## 7. 与 CI/CD / 外部调用集成

容器部署后即提供完整 `/api/v1/*` 与 `/mcp` 接口，**部署方式不影响配置方法**：

- 同机 CI runner（容器所在宿主机或同内网）：`AUTOPT_URL=http://127.0.0.1:8080`（宿主机直接访问映射端口）
- 公网 CI 集成：见 `docs/ci_cd.md` 决策树（内网部署一般直接对应情况 1/2）
- MCP 客户端接入：见 `docs/mcp.md`（`http://<host>:8080/mcp`）

## 8. 常见问题

| 现象 | 处理 |
|---|---|
| `docker compose build` 卡在 GitHub 下载 | 工具下载有 20s 连接超时；失败会告警继续。按第 5 节预置 `./docker/tools/` |
| 容器起来了但打不开页面 | `docker compose logs autopt`；确认端口映射 `-p 8080:8080` 未被占用；确认 OPENAI_API_KEY 已设置（否则 config 初始化报错退出） |
| 任务执行报 `command not found` | 对应工具未装成功：看构建日志的 `[tools] WARN`；按第 5 节补充 |
| 修改模型配置后要重启容器吗 | 不用：Web「模型配置」保存到数据库，运行期读取 |
| 如何更新版本 | 拉取新代码后 `docker compose up -d --build`（数据卷保留） |
| 日志中文乱码 | 容器内为 UTF-8，无需 `chcp`；宿主机查看用 UTF-8 编码打开 |

## 9. 文件清单

```
Dockerfile                 # 镜像构建
docker-compose.yml         # 一键编排（端口/环境变量/卷/健康检查）
docker/docker-entrypoint.sh# 入口：环境变量导入 DB + 启动
docker/tools-install.sh    # Linux 工具集安装（可预置 ./docker/tools/）
docker/tools/             # 可选：预置 linux-amd64 二进制
.dockerignore             # 排除 venv/aptools/运行时数据/.env
```
