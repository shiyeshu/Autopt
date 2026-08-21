---
name: skill_0wkl3m
title: 子域名探测
description: 子域名发现与验证流程，覆盖被动收集、主动枚举、证书透明度日志、DNS 聚合 API、解析验证和接管风险检查。Use when mapping an authorized domain’s subdomain attack surface.
---

# 🔗 子域名探测 (Subdomain Discovery)

## 概述
发现目标域名的所有子域名，扩大攻击面。子域名可能包含测试环境、管理后台、API端点等敏感资源。


## 内置工具路径

工具目录：`userData/mopmonk_tools/`
- Windows：`subfinder.exe`、`httpx.exe`、`katana.exe`、`ffuf.exe`、`nuclei.exe`、`curl.exe`
- sqlmap：用捆绑 Python 执行 `userData/mopmonk_python/sqlmap/sqlmap.py`
- 先确认当前应用 userData，再拼接上述相对路径，不要写死盘符

## 核心技能

### 1. 被动子域名收集（不接触目标）

```bash
# 被动子域名收集
userData/mopmonk_tools/subfinder.exe -d example.com -o subdomains.txt
```

### 2. 主动子域名收集

```bash
# 主动入口发现改走爬虫和目录枚举，不做 DNS 暴力破解
userData/mopmonk_tools/katana.exe -u https://example.com -o urls.txt
userData/mopmonk_tools/ffuf.exe -u https://FUZZ.example.com -w subdomains.txt -mc 200,301,302
```

### 3. 证书透明度日志

```bash
# crt.sh
curl -s "https://crt.sh/?q=%25.example.com&output=json"

# CertSpotter
curl -s "https://api.certspotter.com/v1/issuances?domain=example.com&include_subdomains=true&expand=dns_names"

# Google CT
curl -s "https://transparencyreport.google.com/transparencyreport/api/v3/httpsreport/ct/certsearch?domain=example.com&include_subdomains=true"
```

### 4. DNS数据聚合API

```bash
# 公开聚合接口（无 Key 时跳过）
userData/mopmonk_tools/curl.exe -s "https://crt.sh/?q=%25.example.com&output=json"
userData/mopmonk_tools/curl.exe -s "https://otx.alienvault.com/api/v1/indicators/domain/example.com/passive_dns"
```

### 5. DNS解析验证

```bash
# 解析验证 + 存活探测
while read host; do nslookup $host; done < subdomains.txt
userData/mopmonk_tools/httpx.exe -l subdomains.txt -title -status-code -tech-detect -o alive.txt
```

### 6. 子域名接管检查

```bash
# 子域名接管检查
userData/mopmonk_tools/nuclei.exe -l subdomains.txt -tags takeover
```

### 7. JavaScript/页面解析

```bash
# 从页面和 JS 提取端点
userData/mopmonk_tools/katana.exe -u https://example.com -jc -o urls.txt
```

## 子域名发现技术对比

| 技术 | 类型 | 速度 | 效果 |
|:---|:---:|:---:|:---:|
| 字典暴力 | 主动 | 中 | 依赖字典质量 |
| 证书透明度 | 被动 | 快 | 非常好 |
| DNS聚合API | 被动 | 快 | 好 |
| 搜索引擎 | 被动 | 中 | 一般 |
| 域名传送 | 主动 | 快 | 很少成功 |
| Permutation | 主动 | 慢 | 发现更多 |

## 常用工具

| 工具 | 用途 | 路径 |
|:---|:---|:---|
| subfinder | 被动子域名收集 | `userData/mopmonk_tools/subfinder.exe` |
| httpx | 存活与指纹 | `userData/mopmonk_tools/httpx.exe` |
| katana | 页面/JS 端点发现 | `userData/mopmonk_tools/katana.exe` |
| ffuf | 名称或路径枚举 | `userData/mopmonk_tools/ffuf.exe` |
| nuclei | 接管和已知漏洞初检 | `userData/mopmonk_tools/nuclei.exe` |
| curl | 证书透明度和公开接口 | `userData/mopmonk_tools/curl.exe` |


## 参考资源
- [Subdomain Enumeration: 2025 Methodology](https://0xpatrik.com/subdomain-enumeration-2025/)
- [ProjectDiscovery Blog](https://blog.projectdiscovery.io/)
- [Amass用户指南](https://github.com/OWASP/Amass/blob/master/doc/user_guide.md)