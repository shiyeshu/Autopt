# AutoPT - 智能自动化渗透测试平台

> 基于 LangGraph 多 Agent 协作的自动化渗透测试工具。通过指挥官、副官、战术执行专家、执行引擎、验证官等多个专业 AI 代理的协同，实现渗透测试流程的智能化自动化。

[![Python Version](https://img.shields.io/badge/python-3.9+-blue.svg)](https://python.org)
[![Framework](https://img.shields.io/badge/LangGraph-1.0+-green.svg)](https://langchain-ai.github.io/langgraph/)
[![Frontend](https://img.shields.io/badge/前端-Vue3%20%2B%20Element%20Plus-orange.svg)](https://vuejs.org)
[![License](https://img.shields.io/badge/license-MIT-orange.svg)](LICENSE)

> ⚠️ **安全声明**：本工具仅限**授权环境**下使用。未经授权的渗透测试可能违反法律。使用本工具造成的任何后果由使用者自行承担，详见 [LICENSE](LICENSE)。

---

## ✨ 功能特性

- **多 Agent 协作 Loop**：指挥官（策略制定）↔ 副官（独立分析/校验/谏言）→ 战术执行专家（命令细化 + 破坏性命令过滤）→ 执行引擎（安全执行）→ 验证与进度官（防幻觉验证/进度评估）
- **对话式任务控制**：任务运行中随时停止、继续、插入需求（插话 = 继续统一机制）；指挥官每轮感知轮次进度
- **多任务并发**：独立工作目录/日志/资产隔离，实时 WebSocket 日志流
- **场景化任务**：内置企业自测/SRC挖掘/攻防对抗/CTF 模式 + 自定义场景
- **完整报告体系**：MD + HTML 双格式报告、漏洞情报附录（神龙漏洞库 + 阿里云 AVD）、**报告助手**（按场景生成 SRC/企业/攻防等专项报告）
- **任务咨询**：基于任务完整上下文问答（漏洞复现、决策原因等）
- **Skill 技能系统**：Claude 目录格式，zip/文件夹导入，索引 + 按需加载
- **RAG 知识库**：历史任务经验自动收录，后续任务语义检索注入
- **资产图谱**：域名/IP/端口/URL 资产可视化
- **模型合金**：全局 + 每个 Agent 独立模型配置（DeepSeek/OpenAI 兼容）
- **配置 DB 化**：API Key 等配置存数据库（不再明文 .env 文件）

## 🏗️ Agent 架构

```
用户输入（插话 = 继续）──┐
                        ▼
  完整上下文：目标 + 用户需求 + 全量历史 + mission.log
                        │
  指挥官 Strategist ──策略──▶ 副官 Deputy（独立分析 → 对比）
     ▲                        │ 一致
     │ 谏言回炉（≤ 可配置上限）  ▼
     └──────────────◀─────── 战术执行专家 Operator（命令过滤 + 按系统生成）
                              ▼
                             执行引擎 Auditor（纯执行器）
                              ▼
                             验证与进度官 Inspector（真实性验证 / 进度评估）
                              ▼
                         HTML 报告（MD + HTML 双格式）
```

**独立功能角色**（不在任务 loop 中）：会话压缩专家 Compressor / 专项报告助手 Report Assistant / 任务咨询顾问 Consultant

## 🚀 快速开始

### 环境要求

- Python 3.9+
- Node.js 18+（仅开发时需要重新构建前端；发行版已含构建产物）
- Windows / Linux / macOS

### 安装（首次部署）

```bash
python install.py
```

安装向导会：
1. 检测可用 Python 解释器（可手动选择）并创建虚拟环境
2. 安装依赖
3. 初始化数据库（建表 + 内置场景 + Agent 角色 + 默认 admin 用户）
4. 引导配置（API Key / Base URL / 模型 / admin 密码 → 写入数据库）

### 启动

```bash
# Windows
start.bat          # 或 venv\Scripts\python.exe server.py

# Linux / macOS
venv/bin/python server.py
```

访问 `http://127.0.0.1:8000`，默认账号 `admin`（密码安装时设置，默认 admin123）。

### 配置

所有配置在 Web 界面的**系统设置**页完成（存入数据库，无需编辑文件）：
- 全局 + 各 Agent 模型合金（API Key / Base URL / 模型）
- 会话压缩参数（长任务上下文优化）
- RAG Embedding
- 账号（改密码 / 改用户名）

## 🖼️ 界面预览

![任务控制台](./images/1.png)
![报告示例](./images/report1.png)

## 📁 项目结构

```
autopt/
├── server.py            # FastAPI 后端（任务引擎 / API / WS）
├── agents.py            # Agent 节点逻辑（策略/校验/执行/验证/压缩/报告/咨询）
├── graph.py             # LangGraph 图定义
├── config/              # 角色与任务模板配置
├── database.py          # SQLite 数据层（配置/任务/资产/场景）
├── skill_manager.py     # Skill 技能系统
├── rag_store.py         # RAG 知识库
├── install.py           # 首次安装向导
├── web/                 # Vue 3 前端（dist 为构建产物）
└── data/                # 运行时数据库（不入库）
```

## 🤝 贡献

欢迎提交 Issue 与 Pull Request。请确保：
- 不提交任何真实密钥 / 敏感数据
- 新增功能附带对应测试（如 `tests/`）

## 📄 许可证

[MIT](LICENSE) + 安全使用条款。本工具仅用于授权安全测试。
