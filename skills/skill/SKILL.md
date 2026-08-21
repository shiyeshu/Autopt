---
name: skill
title: 被动信息搜集
description: 被动信息搜集与 OSINT 流程，覆盖搜索语法、WHOIS、邮件与人员信息、历史归档、证书透明度、代码仓库泄露和 DNS 历史。Use when gathering public information without directly interacting with the target.
---

# 🕵️ 被动信息搜集 (Passive Reconnaissance / OSINT)

## 概述
不直接与目标系统交互，通过公开渠道收集目标信息。这种方式不会被目标察觉，是渗透测试的第一步。


## 内置工具路径

工具目录：`userData/mopmonk_tools/`
- Windows：`subfinder.exe`、`httpx.exe`、`katana.exe`、`ffuf.exe`、`nuclei.exe`、`curl.exe`
- sqlmap：用捆绑 Python 执行 `userData/mopmonk_python/sqlmap/sqlmap.py`
- 先确认当前应用 userData，再拼接上述相对路径，不要写死盘符

## 核心技能

### 1. Google Hacking (Google Dork)
利用Google高级搜索语法搜索敏感信息。

**常用Dork语法：**
| 语法 | 用途 | 示例 |
|:---|:---|:---|
| `site:` | 限定域名 | `site:example.com` |
| `filetype:` | 限定文件类型 | `filetype:pdf` |
| `intitle:` | 搜索标题 | `intitle:"index of"` |
| `inurl:` | 搜索URL | `inurl:admin` |
| `intext:` | 搜索正文 | `intext:"password"` |

**常用Dork示例：**
```text
# 管理后台
site:target.com intitle:login | intitle:admin

# 敏感文件
site:target.com filetype:sql | filetype:env | filetype:bak

# 目录遍历
intitle:"index of" site:target.com

# 配置文件泄露
site:target.com inurl:config.php

# 日志文件
site:target.com filetype:log
```

### 2. WHOIS查询
查询域名注册信息。

```bash
# Linux
whois example.com

# 在线查询
# https://who.is/
# https://www.reg.com/whois
```

### 3. 邮件信息收集
```bash
# 公开搜索和页面归档即可，不使用 theHarvester
userData/mopmonk_tools/curl.exe -s "https://web.archive.org/cdx/search/cdx?url=example.com/*&output=text"
userData/mopmonk_tools/subfinder.exe -d example.com -o subdomains.txt
```

### 4. 社交网络信息
```text
# 社交网络改为手工检索，不使用 Sherlock
# LinkedIn / X / GitHub 搜索公司名、员工名、目标域名
```

### 5. 历史数据/存档
```bash
# WayBack Machine - 查看历史页面
# https://web.archive.org/web/*/example.com

# 通过Wayback获取历史URL
userData/mopmonk_tools/curl.exe "https://web.archive.org/cdx/search/cdx?url=example.com/*&output=text"
```

### 6. 证书透明度 (Certificate Transparency)
```bash
# crt.sh - 通过SSL证书查找子域名
userData/mopmonk_tools/curl.exe -s "https://crt.sh/?q=%25.example.com&output=json"

# CertSpotter
# https://certspotter.com/api/v0/certs?domain=example.com
```

### 7. 代码仓库泄露
```text
# 代码仓库泄露改为公开搜索，不使用 GitDorker / truffleHog
# GitHub: "example.com" password
# GitHub: "example.com" api_key
```

### 8. DNS历史记录
```bash
# SecurityTrails
userData/mopmonk_tools/curl.exe -s "https://api.securitytrails.com/v1/domain/example.com" -H "APIKEY: xxx"

# PassiveTotal
# https://community.riskiq.com/
```

## 常用工具

| 工具 | 用途 | 路径 |
|:---|:---|:---|
| curl | WHOIS/CT/历史归档等公开接口 | `userData/mopmonk_tools/curl.exe` |
| subfinder | 被动子域名 | `userData/mopmonk_tools/subfinder.exe` |
| 浏览器 MCP | 打开归档页和公开资料 | 已接入 |


## 参考资源
- [OSINT Framework](https://osintframework.com/)
- [IntelTechniques OSINT Tools](https://inteltechniques.com/tools/)
- [Bellingcat OSINT资源](https://www.bellingcat.com/resources/)