---
name: Web
title: Web漏洞扫描
description: Web 漏洞扫描流程，覆盖自动化扫描器、目录与文件枚举、参数发现、模糊测试、敏感信息泄露、CORS 与登录页面安全检查。Use when planning or executing authorized web vulnerability scanning and result triage.
---

# 📡 Web漏洞扫描 (Web Vulnerability Scanning)

## 概述
使用自动化扫描器和手动技术发现Web应用程序中的安全漏洞，包括OWASP Top 10中的常见风险。


## 内置工具路径

工具目录：`userData/mopmonk_tools/`
- Windows：`subfinder.exe`、`httpx.exe`、`katana.exe`、`ffuf.exe`、`nuclei.exe`、`curl.exe`
- sqlmap：用捆绑 Python 执行 `userData/mopmonk_python/sqlmap/sqlmap.py`
- 先确认当前应用 userData，再拼接上述相对路径，不要写死盘符

## 核心技能

### 1. 自动化漏洞扫描器

```bash
# 模板化 Web 扫描
userData/mopmonk_tools/nuclei.exe -u https://example.com -severity critical,high,medium
userData/mopmonk_tools/httpx.exe -u https://example.com -title -status-code -tech-detect
```

### 2. 目录/文件枚举

```bash
# 目录/文件枚举
userData/mopmonk_tools/ffuf.exe -u https://example.com/FUZZ -w wordlist.txt -fc 403,404
userData/mopmonk_tools/ffuf.exe -u https://example.com/index.php.FUZZ -w backup_extensions.txt -fc 403,404
```

### 3. 参数发现与模糊测试

```bash
# 参数发现与模糊测试
userData/mopmonk_tools/ffuf.exe -u 'https://example.com/page?FUZZ=test' -w params.txt -fc 400,403,404
userData/mopmonk_tools/ffuf.exe -u 'https://example.com/page?id=FUZZ' -w ids.txt -fc 400,404,500
```

### 4. 敏感信息泄露检测

```bash
# 检测.js文件中的敏感信息
userData/mopmonk_tools/curl.exe -s https://example.com/app.js | grep -iE "apikey|api_key|password|secret|token|aws|s3|bucket"

# 检查常见敏感文件
for file in robots.txt sitemap.xml .env .git/config .svn/entries crossdomain.xml clientaccesspolicy.xml; do
  status=$(userData/mopmonk_tools/curl.exe -o /dev/null -s -w "%{http_code}" https://example.com/$file)
  echo "$file -> $status"
done

# Git泄露检测
userData/mopmonk_tools/curl.exe -s -I https://example.com/.git/config
```

### 5. CORS配置检测

```bash
# 检查CORS配置
userData/mopmonk_tools/curl.exe -s -H "Origin: https://evil.com" -I https://api.example.com | grep -i "access-control-allow-origin"

# 手动测试
userData/mopmonk_tools/curl.exe -s -H "Origin: https://evil.com" -H "Referer: https://evil.com" https://api.example.com/endpoint
```

### 6. 登录页面安全检测

```bash
# 检测登录页面
def find_login_pages():
    paths = ['/login', '/admin', '/wp-admin', '/admin.php', '/login.php', 
             '/signin', '/auth', '/user/login', '/administrator']
    for path in paths:
        r = requests.get(f"https://example.com{path}")
        if r.status_code == 200:
            print(f"Found: {path}")

# 登录入口只做存在性确认，弱口令不使用 hydra
userData/mopmonk_tools/httpx.exe -u https://example.com/login -title -status-code
```

## 常见漏洞检测指标

| 漏洞类型 | 检测方法 | 关键指标 |
|:---|:---|:---|
| SQL注入 | 单引号测试 | 500错误/数据库错误信息 |
| XSS | `<script>alert(1)</script>` | 脚本执行/HTML注入 |
| 目录遍历 | `../../../etc/passwd` | 文件内容泄露 |
| CSRF | 检查Token | 缺少Token/Token可预测 |
| SSRF | 外部服务器监听 | 收到回调请求 |
| 命令注入 | `;id` / `|whoami` | 命令执行结果 |
| 文件上传 | 上传webshell | 文件可访问/执行 |

## 常用工具

| 工具 | 用途 | 路径 |
|:---|:---|:---|
| nuclei | 模板化 Web 扫描 | `userData/mopmonk_tools/nuclei.exe` |
| ffuf | 目录/参数枚举 | `userData/mopmonk_tools/ffuf.exe` |
| httpx | 存活与指纹 | `userData/mopmonk_tools/httpx.exe` |
| curl | 敏感文件和 CORS 检查 | `userData/mopmonk_tools/curl.exe` |


## 参考资源
- [OWASP Web Security Testing Guide](https://owasp.org/www-project-web-security-testing-guide/)
- [Nuclei Templates](https://github.com/projectdiscovery/nuclei-templates)
- [PayloadsAllTheThings](https://github.com/swisskyrepo/PayloadsAllTheThings)