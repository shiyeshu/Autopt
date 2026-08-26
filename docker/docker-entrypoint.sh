#!/bin/sh
# AutoPT 容器入口脚本
# 1) 保证数据库就绪
# 2) 把环境变量中的受控配置（OPENAI_API_KEY / *_API_KEY / AUTH_PASSWORD 等）幂等导入 DB settings
# 3) 启动 Web 服务
set -e
echo "[entrypoint] AutoPT container starting..."

python - <<'PY'
import os
import database as db

# 建表（幂等）+ 内置场景种子
db.init_db()

# 把环境变量中白名单内的配置导入 DB（已有值不覆盖，DB 为权威源）
try:
    n = db.seed_settings_from_env(dict(os.environ))
except Exception as e:
    n = 0
    print(f"[entrypoint] seed_settings 异常（忽略）: {e}")
if n:
    print(f"[entrypoint] 已从环境变量导入 {n} 项配置到数据库")
PY

echo "[entrypoint] 启动 Web 服务 (http://0.0.0.0:8080)"
# 容器内默认监听所有网卡（供端口映射/外部访问）；可用 AUTOPT_HOST 覆盖
export AUTOPT_HOST="${AUTOPT_HOST:-0.0.0.0}"
exec python server.py