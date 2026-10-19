# 本机工具目录

工具目录是本机能力档案。它保存安装位置、版本、帮助、参数与运行条件，不扩大任务目标范围。

## 发现与调用

在系统设置保存目录或点击刷新后，后台扫描一次。已识别入口读取本机 `--help`/版本；未知程序不执行。普通源码依赖文件不会被当成独立工具。目录结果保存在 `data/autopt.db` 的 `tool_capabilities` 中，目录发现状态也持久化。

任务拿到可执行工具的短索引，包括 `tool_id`、入口、描述与能力引用。需要参数时调用 `tool_schema(tool_id)`，再使用 `run_catalog_tool(tool_id, target, options)`。模型不传任意 CLI 参数，不需要读取完整 README。HTTP 首次探测可直接调用 `http_request`。

界面区分帮助已就绪和可执行：

| 状态 | 含义 |
| --- | --- |
| discovered | 仅建立未知入口索引，未执行帮助探查 |
| ready / executable=false | 帮助和参数已读取，但没有适配器、必要参数或运行依赖未满足 |
| ready / executable=true | 有受控适配器，必要 CLI 参数已在本机帮助核对 |
| stale | 文件、版本、Python/适配配置或根目录变化，需要刷新 |
| failed | 帮助探查或清单解析失败；单个清单损坏不阻断其他工具 |

`ready` 只说明本机参数能力，不保证目标可达或漏洞存在。首次用外部 CLI 前应确认其官方运行依赖已安装。目录缓存通过入口路径、文件信息、平台、Python、清单和预置适配配置生成指纹；改变清单后刷新即可。

## 语义适配器

- curl：`method=GET|HEAD`、`headers={}`、`timeout=1..60`。
- httpx：`timeout=1..30`，单目标、串行、无重试与协议 fallback；不自动启用技术识别或更新检查。部分旧版本缺 DIT 模型会被拦截，见版本说明。
- nmap：`ports="80,443"`，最多 32 个明确端口；`timeout=1..60`。connect 扫描和 XML 结果，未计量为 HTTP 请求。
- `config/tool_adapters.json`：ffuf、dirsearch、sqlmap 的限速/超时预置模板。只有本机帮助确认所有参数才启用。

内置 HTTP 和 curl 的单请求通道计入目标请求；其他网络工具动作单独显示。第三方工具内部可能产生多个连接/请求，本版不能保证对其内部请求精确限额；未计量批量工具默认关闭。

## 自定义清单

在入口旁放置同名 `.autopt.json`。例如 `custom.py` 对应 `custom.autopt.json`：

```json
{
  "description": "管理员安装的单目标只读检查工具",
  "target_flag": "--url",
  "target_format": "url",
  "fixed_args": ["--quiet"],
  "timeout": 20,
  "parameters": {
    "depth": {"flag": "--depth", "type": "integer", "min": 1, "max": 3},
    "mode": {"flag": "--mode", "type": "string", "choices": ["headers", "links"]},
    "wordlist": {"flag": "--wordlist", "type": "input_path"}
  }
}
```

清单是管理员信任的执行配置。参数名及固定参数应出现在该入口的帮助中；Python 入口使用当前解释器。`input_path` 只能指向本机工具根目录或当前任务目录中的现有文件。整数、枚举及可选 `pattern` 在执行前检查；参数经过 argv 传递，不经过 shell。

`target_format=host` 将授权目标提取为精确主机；默认保留 URL。不要在固定参数中放入其他目标、任意输出路径、命令执行或跨范围行为；运行时只校验清单声明的目标，无法审计受信工具的全部内部行为。

未知工具安装清单后会读取帮助建立适配；缺依赖或帮助校验失败时不会为执行资格猜参数。准备/schema/工件分析使用独立准备预算，未派发目标动作不扣测试单元。任何调用仍受总工具/模型预算和时间上限约束。
