# AutoPT

面向授权安全测试的自动化任务平台。AutoPT 将授权范围、执行预算、测试过程、证据与报告纳入同一套可追踪的任务模型，用于需要持续观察、验证和留痕的本地或内网安全测试。

[![Python](https://img.shields.io/badge/Python-3.10%2B-2f6f9f?logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.141-05998b?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![Vue](https://img.shields.io/badge/Vue-3.5-42b883?logo=vue.js&logoColor=white)](https://vuejs.org)
[![Release](https://img.shields.io/badge/release-2.1.5-10b981)](CHANGELOG.md)
[![License](https://img.shields.io/badge/License-WPRPSL%20v1.2-b5473b)](LICENSE)

> **使用边界：** AutoPT 仅用于已获得明确授权的安全测试环境。目标范围、测试行为和报告使用由使用者负责，详见 [LICENSE](LICENSE) 附录 B。

> **项目状态：** AutoPT 仍在持续演进。当前版本为 **2.1.5**，连续主线、任务协议、知识检索、外部集成和界面仍会调整。升级前请备份 `data/`、任务工作目录和配置；接口行为以 [任务协议](docs/protocol.md) 与 [外部调用 API](docs/external_api.md) 为准。

![AutoPT 运行架构](docs/assets/architecture.svg)

## 项目概述

AutoPT 采用单主线连续执行模型。任务开始前，系统将目标、允许范围、排除项、完成条件和资源预算写入持久化任务契约；执行过程中，同一条主线持续观察结果、维护假设、调用受控工具并提交证据。测试单元结束后，系统根据结构化记录生成报告，异步审查在旁路读取事件并给出建议，不阻塞主线，也不能直接把推测写成漏洞。

这一设计解决三个问题：

- 长任务不再依赖多角色逐轮交接，减少上下文损耗、重复推理和不必要的模型调用。
- 模型不能自行扩大授权范围，目标请求、工具执行和脚本运行都必须经过执行网关。
- 观察、动作、证据、假设和报告之间保留可核验的链路，结论能够回溯到实际记录。

旧五角色流程仍以 `legacy` 引擎保留，用于兼容和对照；新任务默认使用 `continuous` 引擎。

## 架构

AutoPT 由任务入口、任务管理、连续主线、执行通道、证据存储和报告系统组成。Web UI、REST v1、MCP 与命令行验收入口共用同一套任务和权限模型。

```text
Web UI / REST v1 / MCP / CI
              │
              ▼
        FastAPI 入口与鉴权
              │
              ▼
         任务契约与预算
              │
              ▼
  连续主线 MAIN（观察 → 假设 → 行动 → 验证）
       │                         │
       ▼                         ▼
  受控执行网关              SHADOW 异步只读审查
  HTTP / DNS / 工具 / 脚本         │
       │                         ▼
       └──────────────► 证据、工件与事件
                                  │
                                  ▼
                         JSON / Markdown / HTML 报告
```

![任务生命周期](docs/assets/mission-lifecycle.svg)

关键设计包括：

- **授权边界先于模型判断。** 任务契约保存目标主机、作用域根、排除项和预算；执行前再次校验范围。
- **连续主线承担完整任务。** 同一会话可以完成多次工具调用、局部反例验证、方向调整和结构化收尾。
- **执行与推理分离。** 模型只能提交类型化动作；执行网关负责参数校验、范围复核、超时、进程管理和结果标准化。
- **证据优先于叙述。** 请求、响应、工件和决策通过事件 ID 关联；未附证据的内容不能直接成为已确认发现。
- **审查位于旁路。** SHADOW 异步读取事件游标，只提出建议；建议过期或缺少证据时不会影响主线结论。
- **任务可以恢复。** 契约、事件游标、会话和预算状态持久化，服务重启或人工停止后可继续原任务。

## 主要能力

| 能力 | 当前状态 | 说明 |
| --- | --- | --- |
| 连续测试主线 | 已实现，默认启用 | 单会话推进观察、假设、测试、验证和收尾 |
| 任务契约与范围控制 | 已实现 | 支持单目标、多目标、排除主机、作用域扩展和预算策略 |
| 受控工具执行 | 已实现 | 内置 HTTP/DNS、本机工具目录、脚本运行与统一执行网关 |
| 工具能力目录 | 已实现 | 索引版本、帮助、参数档案和适配器，调用前核对 schema |
| 证据与资产图谱 | 已实现 | 请求、响应、工件、主机、端口和来源事件关联 |
| 异步审查 | 已实现 | 排队、运行、完成、失败和过期状态可见，不阻塞主线 |
| 报告中心 | 已实现 | JSON、Markdown、HTML 与导出；人类报告只列已确认漏洞 |
| 知识库 | 已实现 | 手动收录、历史任务归纳、导入导出、语义检索和关键词回退 |
| REST v1 与 MCP | 已实现 | 外部任务提交、状态查询、结果读取、插话、停止和审计 |
| GitLab CI 接入 | 已实现 | 通过 REST v1 在流水线中提交和查询任务 |
| 原生 GitLab Issue/MR 对接 | 计划中 | 尚未实现 Issue/MR 读取、评论、标签或流水线状态回写 |

## 知识库与 Skills

知识库在连续主线架构中继续使用，不是独立于任务系统的展示页面。

- Web 端支持知识条目新增、编辑、删除、批量删除、搜索、导入和导出。
- 知识条目可以按分类、标签和来源任务管理，并可从历史测试经验中归纳。
- 配置远程 Embedding 后使用语义检索；未配置或调用失败时使用本地关键词检索。
- 连续 MAIN 通过 `knowledge_search` 按需检索测试套路、踩坑记录和验证经验。
- 知识检索计入准备调用预算，不消耗测试单元。
- 检索结果是参考材料，不是本次目标的证据；引用知识后仍须通过实际请求或工具运行产生可验证事件。

Skills 管理界面和历史技能内容继续保留。连续主线的 Skills 按需加载入口仍在完善中，当前知识检索与工具能力目录已可用于主线执行。

## GitLab 与 CI/CD

AutoPT 当前已可与 GitLab CI 集成。GitLab Runner 可以调用 AutoPT REST v1，在流水线中提交授权任务、轮询状态、读取结构化结果、下载报告，并根据任务结果决定流水线继续或失败。该方式适用于 GitLab.com、自建 GitLab 和内网自托管 Runner，配置见 [CI/CD 文档](docs/ci_cd.md)。

当前不提供原生 GitLab API 对接。AutoPT 尚未读取 GitLab Issue 或 Merge Request，也不会自动回写评论、标签或流水线状态。REST v1 是 AutoPT 自己的任务接口，不等同于 GitLab API 集成。原生 Issue/MR 读取与状态回写列为后续功能。

## 界面

| 任务控制台 | 异步审查 |
| --- | --- |
| ![任务控制台](images/ui-mission-console.png) | ![异步审查](images/ui-shadow-review.png) |

| 资产图谱 | 报告中心 |
| --- | --- |
| ![资产图谱](images/ui-asset-graph.png) | ![报告中心](images/ui-report-center.png) |

| 工具目录 | 上下文窗口 |
| --- | --- |
| ![工具目录](images/ui-tool-catalog.png) | ![上下文窗口](images/ui-context-window.png) |

Dashboard 内置更新日志模块，展示最近版本摘要和项目持续开发提示；完整版本记录见 [CHANGELOG.md](CHANGELOG.md)。

## 快速开始

环境要求：Python 3.10+；重新构建前端时需要 Node.js 18+。

源码安装：

```bash
python install.py
python start.py
```

也可以直接启动虚拟环境中的服务：

```bash
# Windows
venv\Scripts\python.exe server.py

# Linux / macOS
venv/bin/python server.py
```

默认访问地址为 `http://127.0.0.1:8080`，账号为 `admin`。安装时设置管理员密码；未设置时，首次启动会生成随机密码并写入 `data/initial-admin-password.txt`。

Docker 部署：

```bash
docker compose up -d --build
```

首次启动需要提供 `OPENAI_API_KEY`，或启动后在 Web 设置中配置 OpenAI 兼容模型。详细环境变量、持久化和网络配置见 [Docker 部署](docs/docker.md)。

外部系统通过 REST v1 或 MCP 接入。REST v1 使用管理员签发的 API Key，并支持作用域、限流、IP 白名单和调用审计；MCP 支持 stdio 与 streamable HTTP。字段与示例见 [外部调用 API](docs/external_api.md) 和 [MCP](docs/mcp.md)。

## 项目结构

```text
autopt/
├── server.py                    # FastAPI、任务管理、Web UI API、WebSocket
├── continuous_agent.py          # 连续主线提示与模型单元
├── continuous_runtime.py        # 运行时、预算、动作、证据与恢复
├── mission_contract.py          # 任务契约、范围与完成条件
├── mission_tools.py             # MAIN 可调用的 HTTP、工具、知识检索与收尾工具
├── mission_report.py            # 结构化报告生成
├── shadow_review.py             # 异步只读审查
├── execution_gateway.py         # 受控执行入口与结果标准化
├── tool_catalog.py              # 本机工具发现、能力档案与适配器
├── rag_store.py                 # 知识库存储、检索与导入导出
├── database.py                  # SQLite 数据层、迁移与审计
├── mcp_server.py                # MCP stdio / HTTP 服务
├── skill_manager.py             # Skills 管理
├── config/                      # 工具适配器与任务配置
├── skills/                      # 内置技能内容
├── web/                         # Vue 3 + Element Plus 前端
├── tests/                       # Python 回归与集成测试
├── scripts/
│   ├── smoke_app.py             # 隔离 API、鉴权与 SPA 冒烟
│   ├── verify_migrations.py     # 数据库 schema 与完整性检查
│   └── acceptance/              # 浏览器、真实模型、工具与发行包验收
├── docs/                        # 架构、协议、接口、部署与发布文档
├── images/                      # README 界面图
├── docker/                      # 容器入口与工具安装脚本
├── data/                        # 运行时数据库、报告与任务数据（不入库）
└── aptools/                     # 可选本机安全工具目录（不入库）
```

根目录中的 `gui_app.py` 与 `gui_pages.py` 是早期 NiceGUI 界面，不属于默认 Web 入口；`regression_*.py` 与 `deterministic_model.py` 用于离线引擎对照和测试。运行时目录、虚拟环境、发行包、日志、数据库、报告和本地工具均已在 `.gitignore` 中排除。

## 架构演进与历史快照

AutoPT 不为每一次架构调整维护独立分支，只在主要架构节点提供固定标签。历史快照用于研究和对照，不包含后续安全修复、依赖升级和协议修正，不建议直接用于生产环境。

| 架构节点 | 标签 | 状态 | 说明 |
| --- | --- | --- | --- |
| 五角色分工 | `arch-role-five` | 可检出 | 指挥官 → 副官 → 执行 → 审计 → 检查员，旧版固定交接流程 |
| 双贤者 | 无运行标签 | 仅设计方案 | 双模型并行或逐轮互斥判断，未形成独立可运行版本 |
| 连续主线 + 异步审查 | `arch-continuous-shadow` | 当前主线 | 单主线连续执行、共享证据、SHADOW 异步只读审查 |

检出五角色历史版本：

```bash
git clone https://github.com/shiyeshu/Autopt.git
cd Autopt
git fetch --tags
git checkout arch-role-five
```

当前架构可通过 `arch-continuous-shadow` 固定：

```bash
git checkout arch-continuous-shadow
```

双贤者始终停留在设计阶段，仓库没有对应的可运行实现或标签。其设想的双路推理会重复执行常规验证，成本和时间接近翻倍，模型共识也不能替代目标证据；因此独立复核最终改为异步、只读、按需触发的 SHADOW 审查。五角色分工被连续主线取代，原因相同：当模型能够稳定调用工具并读取结果后，固定角色交接增加了上下文损耗和调用成本，而没有带来足够的独立验证收益。

需要旧流程时，优先使用当前版本中的 `legacy` 引擎；历史快照只适合比较实现和迁移研究。

## 版本与更新日志

当前公开基线为 **2.1.5**。项目仍在持续变化，版本之间可能存在数据库迁移、接口字段和界面调整；升级前请阅读 [CHANGELOG.md](CHANGELOG.md) 与对应发布说明。

- **2.1.5**：结构化收尾、异步审查视图、报告中心搜索与移动端布局。
- **2.1.4**：业务探索、提前收尾检查和按状态码分组的报告。
- **2.1.3**：取消隐藏的累计资源限制，修正预算停止语义。
- **2.1.0**：连续主线、任务契约、工具能力目录、证据模型、REST v1 与 MCP。

未发布变更包括新任务默认使用 `continuous` 引擎、`knowledge_search` 知识检索、GitLab 集成边界说明和文档重构。

## 后续方向

- 原生 GitLab Issue/MR 读取与状态回写。
- 连续主线的 Skills 按需加载与知识、工具能力的统一检索。
- 更多本机工具适配器与可核对的参数档案。
- 真实授权环境下的质量评估、恢复能力和成本观测。

路线图不承诺固定发布日期，计划中的能力在完成实现和测试前不会标记为已可用。

## 文档

| 文档 | 内容 |
| --- | --- |
| [文档索引](docs/README.md) | 当前文档、发布说明与历史设计资料 |
| [架构](docs/architecture.md) | 组件边界、运行流程、数据与扩展点 |
| [任务协议](docs/protocol.md) | 任务契约、预算、测试单元、证据、SHADOW 与报告 |
| [外部调用 API](docs/external_api.md) | REST v1 鉴权、端点、字段与错误 |
| [MCP](docs/mcp.md) | stdio / streamable HTTP 接入与工具清单 |
| [CI/CD](docs/ci_cd.md) | GitLab CI、GitHub Actions、Jenkins 等接入方式 |
| [工具目录](docs/tool_catalog.md) | 工具发现、适配器、执行限制 |
| [Docker](docs/docker.md) | 容器构建、环境变量与持久化 |
| [更新日志](CHANGELOG.md) | 版本摘要与发布说明入口 |

## 贡献

提交 Issue 或 Pull Request 前，请确认变更不包含真实密钥、目标数据、数据库、日志或扫描结果；新增行为具有对应测试；协议或架构变化同步更新相关文档；计划中的能力不会被写成已完成功能。

## 许可证

本项目采用 **劳动人民权益保护源码许可 v1.2**。该许可不是 OSI 批准的开源许可证，而是带有劳动保护条件的源码可用许可。商用、对外托管和生产部署前，请阅读 [LICENSE](LICENSE)、[部署承诺](DEPLOYMENT-COVENANT.md)、[商标政策](TRADEMARK-POLICY.md) 与 [执行说明](ENFORCEMENT.md)。
