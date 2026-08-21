---
name: skill_c0u444
title: 目标技术栈识别
description: 目标技术栈识别流程，覆盖 HTTP 响应分析、Web 指纹识别、服务版本探测、常见组件、WAF 与 CDN 检测。Use when identifying frameworks, services, middleware, CMS, or infrastructure technologies for authorized assessment.
---

# 🖥️ 目标技术栈识别 (Technology Stack Fingerprinting)

## 概述
识别目标网站/系统使用的 Web 服务器、后端语言、前端框架、CMS、CDN、WAF 等技术组件，为后续漏洞利用提供方向。


## 内置工具路径

工具目录：`userData/mopmonk_tools/`
- Windows：`subfinder.exe`、`httpx.exe`、`katana.exe`、`ffuf.exe`、`nuclei.exe`、`curl.exe`
- sqlmap：用捆绑 Python 执行 `userData/mopmonk_python/sqlmap/sqlmap.py`
- 先确认当前应用 userData，再拼接上述相对路径，不要写死盘符

## 核心技能

### 1. 基础信息获取

```bash
# HTTP响应头分析
userData/mopmonk_tools/curl.exe -s -I http://example.com
userData/mopmonk_tools/curl.exe -s -I https://example.com

# 请求示例输出
# HTTP/1.1 200 OK
# Server: nginx/1.24.0
# X-Powered-By: PHP/8.1.0
# Set-Cookie: PHPSESSID=xxx
# X-Generator: WordPress 6.x

# 查看完整响应
userData/mopmonk_tools/curl.exe -s -D - http://example.com -o /dev/null

# 使用OpenSSL查看HTTPS信息
openssl s_client -connect example.com:443 2>/dev/null | openssl x509 -text
```

### 2. httpx 指纹识别

```bash
userData/mopmonk_tools/httpx.exe -u https://example.com -title -status-code -tech-detect
userData/mopmonk_tools/httpx.exe -l urls.txt -title -status-code -tech-detect -o fingerprint.txt
```

### 3. 常见组件识别方法

**CMS识别：**
```bash
# WordPress
userData/mopmonk_tools/curl.exe -s http://example.com/readme.html
userData/mopmonk_tools/curl.exe -s http://example.com/wp-admin/
userData/mopmonk_tools/curl.exe -s http://example.com/wp-json/

# Joomla
userData/mopmonk_tools/curl.exe -s http://example.com/administrator/
userData/mopmonk_tools/curl.exe -s http://example.com/components/

# Drupal
userData/mopmonk_tools/curl.exe -s http://example.com/CHANGELOG.txt
userData/mopmonk_tools/curl.exe -s http://example.com/node/1

# Discuz
userData/mopmonk_tools/curl.exe -s http://example.com/api/
userData/mopmonk_tools/curl.exe -s http://example.com/admin.php

# 织梦CMS
userData/mopmonk_tools/curl.exe -s http://example.com/data/admin/ver.txt
```

**JavaScript框架识别：**
```bash
# 查看HTML是否有特定ID/Class
userData/mopmonk_tools/curl.exe -s http://example.com | grep -i "react\|vue\|angular\|jquery"

# 检测Vue/React特征
# Vue: data-v-xxxxx 属性
# React: __NEXT_DATA__, __NUXT__
# Angular: ng-version 属性
```

### 4. WAF 检测

```bash
# 用异常请求观察拦截特征，不使用 wafw00f
userData/mopmonk_tools/curl.exe -s -A "')" http://example.com -D -
userData/mopmonk_tools/nuclei.exe -u https://example.com -tags waf
```

### 5. CDN 检测

```bash
# DNS / HTTP 头判断 CDN
nslookup example.com
userData/mopmonk_tools/curl.exe -s -I https://example.com
userData/mopmonk_tools/httpx.exe -u https://example.com -title -web-server -cdn
```

## 常见组件特征速查

| 组件 | 典型特征 | 检测方式 |
|:---|:---|:---|
| Nginx | `Server: nginx` | 响应头 |
| Apache | `Server: Apache` | 响应头 |
| IIS | `Server: Microsoft-IIS` | 响应头 |
| PHP | `X-Powered-By: PHP` | 响应头 |
| ASP.NET | `X-AspNet-Version` | 响应头 |
| Java/JSP | `JSESSIONID` Cookie | Cookie |
| WordPress | `/wp-content/`, `/wp-admin/` | URL路径 |
| ThinkPHP | `thinkphp` in header | 响应头 |
| Laravel | `laravel_session` Cookie | Cookie |

## 常用工具

| 工具 | 用途 | 路径 |
|:---|:---|:---|
| httpx | Web 指纹、标题、CDN | `userData/mopmonk_tools/httpx.exe` |
| curl | 响应头和页面特征 | `userData/mopmonk_tools/curl.exe` |
| nuclei | WAF/组件已知指纹模板 | `userData/mopmonk_tools/nuclei.exe` |
| nslookup | CDN/解析辅助 | 系统自带 |


## 参考资源
- [BuiltWith - 技术栈查询](https://builtwith.com/)
- [Netcraft - 网站技术分析](https://sitereport.netcraft.com/)
- [W3Techs - Web技术统计](https://w3techs.com/)