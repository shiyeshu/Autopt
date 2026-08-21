---
name: DNS
title: DNS枚举
description: DNS 枚举与解析分析流程，覆盖基础记录查询、区域传输验证、反向解析、暴力枚举、泛解析与 DNSSEC 检查。Use when working on authorized reconnaissance tasks that require DNS record discovery, domain infrastructure mapping, or DNS configuration assessment.
---

# 🌐 DNS枚举 (DNS Enumeration)

## 概述
通过DNS查询获取目标域名的IP、NS记录、MX记录、TXT记录等信息，发现目标网络拓扑结构。


## 内置工具路径

工具目录：`userData/mopmonk_tools/`
- Windows：`subfinder.exe`、`httpx.exe`、`katana.exe`、`ffuf.exe`、`nuclei.exe`、`curl.exe`
- sqlmap：用捆绑 Python 执行 `userData/mopmonk_python/sqlmap/sqlmap.py`
- 先确认当前应用 userData，再拼接上述相对路径，不要写死盘符

## 核心技能

### 1. 基础DNS查询

```bash
# A记录查询
nslookup -type=A example.com

# MX记录（邮件服务器）
nslookup -type=MX example.com

# NS记录（名称服务器）
nslookup -type=NS example.com

# TXT记录（SPF/DKIM等）
nslookup -type=TXT example.com

# SOA记录
nslookup -type=SOA example.com

# CNAME记录
nslookup -type=CNAME sub.example.com

# AAAA记录（IPv6）
nslookup -type=AAAA example.com

# ANY记录（所有记录）
nslookup -type=ANY example.com
```

### 2. DNS区域传输 (Zone Transfer)

```bash
# 尝试区域传输（很少成功，但值得一试）
nslookup
> server ns1.example.com
> ls example.com
```

### 3. 反向DNS查询

```bash
# PTR记录（IP 反查域名）
nslookup 8.8.8.8
```

### 4. 暴力DNS枚举

```bash
# 先用 subfinder 收集子域名，再用 nslookup 验证解析
userData/mopmonk_tools/subfinder.exe -d example.com -o subdomains.txt
while read host; do
  echo ==== $host
  nslookup -type=A $host
done < subdomains.txt
```

### 5. DNS解析器探测

```bash
# 查找名称服务器后做基础查询，不使用 nmap/dnsrecon
nslookup -type=NS example.com
nslookup example.com 8.8.8.8
```

### 6. 泛解析检测

```bash
# 检查是否存在泛解析
nslookup nonexistent.example.com

# 如果是，需要更精确的子域名枚举策略
```

### 7. DNSSEC检测

```bash
# 检查 DNSSEC 相关记录
nslookup -type=DNSKEY example.com
nslookup -type=DS example.com
```

## 常用工具

| 工具 | 用途 | 路径 |
|:---|:---|:---|
| nslookup | 基础 DNS 查询 | 系统自带 |
| subfinder | 子域名收集后再做解析验证 | `userData/mopmonk_tools/subfinder.exe` |
| httpx | 把解析到的主机做成存活探测 | `userData/mopmonk_tools/httpx.exe` |


## 常见记录类型

| 记录类型 | 说明 | 用途 |
|:---|:---|:---|
| A | IPv4地址 | 解析域名到IP |
| AAAA | IPv6地址 | 解析域名到IPv6 |
| CNAME | 别名记录 | 域名别名映射 |
| MX | 邮件交换 | 邮件服务器 |
| NS | 名称服务器 | DNS服务器 |
| TXT | 文本记录 | SPF/DKIM/验证 |
| SOA | 授权起始 | 区域权威信息 |
| PTR | 反向记录 | IP到域名 |
| SRV | 服务记录 | 特定服务定位 |

## 参考资源
- [DNS枚举技术详解](https://0xpatrik.com/subdomain-enumeration/)
- [DNSDB API](https://www.dnsdb.info/)