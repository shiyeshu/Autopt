# AutoPT Docker 镜像（Linux）
# ============================================================
# - Web 服务 + 任务引擎（FastAPI + LangGraph）+ 前端产物（web/dist）
# - 内置 Linux 版安全工具：nmap / whois / curl / sqlmap / dirsearch /
#   nuclei / httpx / katana / subfinder / ffuf（见 docker/tools-install.sh）
# - Windows 版 aptools（.exe）不随镜像分发：Docker 部署请使用本镜像内置的 Linux 工具
# - 运行时数据（data/logs/reports/task_workspace）通过 volume 持久化
# 用法：见 docs/docker.md；一行启动：docker compose up -d --build
# ============================================================
FROM python:3.10-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    OTEL_SDK_DISABLED=true \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /opt/autopt

# 1) 系统依赖：基础工具 + 安全工具（nmap/whois）+ 下载解压工具
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl ca-certificates unzip \
        nmap whois iputils-ping dnsutils \
    && rm -rf /var/lib/apt/lists/*

# 2) Python 依赖（requirements；pywin32 为 Windows 条件依赖，Linux 自动跳过）
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# 3) Linux 安全工具集（静态二进制 + pip 工具；失败不阻塞构建，见 docker/tools-install.sh）
#    预置方式：自行下载 linux-amd64 二进制放入 ./docker/tools/ 即可被优先使用
COPY docker/tools/ /tmp/autopt-tools/
COPY docker/tools-install.sh /tmp/tools-install.sh
RUN chmod +x /tmp/tools-install.sh && /tmp/tools-install.sh && rm -rf /tmp/tools-install.sh /tmp/autopt-tools

# 4) 项目源码 + 前端构建产物（.dockerignore 排除 venv/aptools/node_modules/运行时数据）
COPY . .

# 5) 入口
COPY docker/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

EXPOSE 8080
ENTRYPOINT ["docker-entrypoint.sh"]