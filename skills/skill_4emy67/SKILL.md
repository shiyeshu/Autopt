---
name: skill_4emy67
title: 主动信息搜集
description: 主动信息搜集与目标探测流程，覆盖 HTTP 存活探测、页面指纹、入口发现和扫描结果整理。Use when conducting authorized active reconnaissance with bundled httpx, katana, ffuf, nuclei, and curl.
---

# 🎯 主动信息搜集 (Active Reconnaissance)

## 概述
直接与目标 Web 入口交互，确认存活、指纹、链接和敏感路径。**注意：主动探测会留下源IP记录。**


## 内置工具路径

工具目录：`userData/mopmonk_tools/`
- Windows：`subfinder.exe`、`httpx.exe`、`katana.exe`、`ffuf.exe`、`nuclei.exe`、`curl.exe`
- sqlmap：用捆绑 Python 执行 `userData/mopmonk_python/sqlmap/sqlmap.py`
- 先确认当前应用 userData，再拼接上述相对路径，不要写死盘符

## 核心技能

### 1. HTTP 存活与指纹

```bash
# 单目标存活 + 标题 + 状态码 + 技术栈
userData/mopmonk_tools/httpx.exe -u https://target.com -title -status-code -tech-detect

# 批量探测
userData/mopmonk_tools/httpx.exe -l targets.txt -title -status-code -tech-detect -o alive.txt
```

### 2. 入口发现与模板扫描

```bash
# 爬取链接和端点
userData/mopmonk_tools/katana.exe -u https://target.com -o urls.txt

# 目录/文件枚举
userData/mopmonk_tools/ffuf.exe -u https://target.com/FUZZ -w wordlist.txt -fc 404

# 模板化漏洞初检
userData/mopmonk_tools/nuclei.exe -u https://target.com -severity critical,high,medium
```

### 3. 服务指纹识别

```bash
# HTTP 服务指纹
userData/mopmonk_tools/curl.exe -I http://target.com
userData/mopmonk_tools/curl.exe -s http://target.com | head -20

# HTTPS 证书信息
openssl s_client -connect target.com:443 </dev/null
```

### 4. 主机可达性

```bash
# Ping 扫描
ping -n 3 target.com
```

## 常用探测项

| 探测项 | 工具 | 用途 |
|:---|:---|:---|
| 存活/标题/技术栈 | httpx | 确认 Web 入口是否可达 |
| 链接与端点 | katana | 发现隐藏页面和接口 |
| 目录枚举 | ffuf | 找后台、备份、敏感路径 |
| 模板扫描 | nuclei | 做已知漏洞初检 |
| HTTP 头 | curl | 核对 Server / 跳转 / Cookie |


## 参考资源