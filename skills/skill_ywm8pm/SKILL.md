---
name: skill_ywm8pm
title: 漏洞扫描器自动化
description: 漏洞扫描器自动化流程，覆盖 Nuclei 模板化扫描、自定义模板、批量扫描脚本、Python 自动化框架、结果去重分析和分布式扫描。Use when building repeatable authorized vulnerability scanning workflows or CI scanning jobs.
---

# 🤖 漏洞扫描器自动化 (Vulnerability Scanner Automation)

## 概述
使用脚本和自动化工具实现大规模、高效率的漏洞扫描流程，包括批量扫描、结果分析和报告生成。


## 内置工具路径

工具目录：`userData/mopmonk_tools/`
- Windows：`subfinder.exe`、`httpx.exe`、`katana.exe`、`ffuf.exe`、`nuclei.exe`、`curl.exe`
- sqlmap：用捆绑 Python 执行 `userData/mopmonk_python/sqlmap/sqlmap.py`
- 先确认当前应用 userData，再拼接上述相对路径，不要写死盘符

## 核心技能

### 1. Nuclei - 模板化漏洞扫描

```bash
# 基础扫描
userData/mopmonk_tools/nuclei.exe -u https://example.com

# 批量扫描多个目标
userData/mopmonk_tools/nuclei.exe -l targets.txt

# 指定模板目录
userData/mopmonk_tools/nuclei.exe -u https://example.com

# 按严重级别过滤
userData/mopmonk_tools/nuclei.exe -u https://example.com -severity critical,high

# 使用特定类别模板
userData/mopmonk_tools/nuclei.exe -u https://example.com -t cves/ -t exposures/
userData/mopmonk_tools/nuclei.exe -u https://example.com -t vulnerabilities/

# 输出多种格式
userData/mopmonk_tools/nuclei.exe -u https://example.com -o results.txt -json -jsonl -markdown

# 自动更新模板
# 模板目录由运行时提供，不要手动 update-templates

# 限速扫描（避免封IP）
userData/mopmonk_tools/nuclei.exe -u https://example.com -rate-limit 30 -bulk-size 25
```

### 2. 自定义Nuclei模板编写

```yaml
# CVE自定义模板示例: cve-2024-xxx.yaml
id: cve-2024-xxx

info:
  name: Example Vulnerability
  author: security-researcher
  severity: high
  description: Description of the vulnerability
  reference:
    - https://example.com/advisory
  tags: cve,cve2024,rce

requests:
  - method: GET
    path:
      - "{{BaseURL}}/vulnerable-endpoint"
    matchers:
      - type: word
        words:
          - "specific_error_string"
        condition: or

---
# SSRF检测模板示例
id: ssrf-detection

info:
  name: SSRF Detection
  severity: medium

requests:
  - method: GET
    path:
      - "{{BaseURL}}/fetch?url=http://{{interactsh-url}}"
    matchers:
      - type: word
        part: interactsh_protocol
        words:
          - "http"
```

### 3. 自动化扫描脚本

```bash
#!/bin/bash
# auto_vuln_scan.sh - 自动化漏洞扫描脚本

TARGET=$1
OUTPUT_DIR="scan_$(date +%Y%m%d_%H%M%S)"

mkdir -p $OUTPUT_DIR

echo "[*] Starting scan for $TARGET"

# Phase 1: Subdomain enumeration
echo "[1/4] Subdomain enumeration..."
userData/mopmonk_tools/subfinder.exe -d $TARGET -o $OUTPUT_DIR/subdomains.txt
userData/mopmonk_tools/httpx.exe -l $OUTPUT_DIR/subdomains.txt -o $OUTPUT_DIR/alive.txt

# Phase 2: URL crawling
echo "[2/3] URL crawling..."
userData/mopmonk_tools/katana.exe -list $OUTPUT_DIR/alive.txt -o $OUTPUT_DIR/urls.txt

# Phase 4: Vulnerability scanning
echo "[3/3] Vulnerability scanning..."
userData/mopmonk_tools/nuclei.exe -l $OUTPUT_DIR/alive.txt -o $OUTPUT_DIR/nuclei_results.txt \
  -severity critical,high,medium -json -j $OUTPUT_DIR/nuclei_results.json

echo "[+] Scan complete! Results in $OUTPUT_DIR"
```

### 4. Python自动化扫描框架

```python
#!/usr/bin/env python3
# vuln_pipeline.py - 漏洞扫描流水线

import subprocess
import json
import datetime
import os

class VulnPipeline:
    def __init__(self, target, output_dir=None):
        self.target = target
        self.output_dir = output_dir or f"scan_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        os.makedirs(self.output_dir, exist_ok=True)
        self.results = {}

    def run_command(self, cmd, name):
        """执行命令并记录结果"""
        print(f"[*] Running {name}...")
        outfile = os.path.join(self.output_dir, f"{name}.txt")
        with open(outfile, 'w') as f:
            subprocess.run(cmd, stdout=f, stderr=subprocess.PIPE, text=True)
        print(f"[+] {name} complete -> {outfile}")
        return outfile

    def recon(self):
        """信息收集阶段"""
        self.run_command(
            [r"userData/mopmonk_tools/subfinder.exe", "-d", self.target, "-silent"],
            "subdomains"
        )
        self.run_command(
            [r"userData/mopmonk_tools/httpx.exe", "-l", os.path.join(self.output_dir, "subdomains.txt"), "-silent", "-o"],
            "alive"  # 这里使用httpx时在-c后传递文件名
        )

    def scan(self):
        """漏洞扫描阶段"""
        alive_file = os.path.join(self.output_dir, "alive.txt")
        if os.path.exists(alive_file):
            self.run_command(
                [r"userData/mopmonk_tools/nuclei.exe", "-l", alive_file, "-severity", "critical,high,medium",
                 "-json", "-o", os.path.join(self.output_dir, "vulns.json")],
                "vulnerabilities"
            )

    def report(self):
        """生成报告"""
        vulns_file = os.path.join(self.output_dir, "vulns.json")
        if os.path.exists(vulns_file):
            vulns = []
            with open(vulns_file) as f:
                for line in f:
                    if line.strip():
                        vulns.append(json.loads(line))

            # 按严重级别统计
            severity_count = {}
            for v in vulns:
                sev = v.get("info", {}).get("severity", "unknown")
                severity_count[sev] = severity_count.get(sev, 0) + 1

            print(f"\n=== Scan Summary ===")
            print(f"Target: {self.target}")
            print(f"Total vulnerabilities found: {len(vulns)}")
            for sev, count in sorted(severity_count.items()):
                print(f"  {sev}: {count}")

    def run(self):
        """执行完整流水线"""
        print(f"=== Starting scan pipeline for {self.target} ===")
        self.recon()
        self.scan()
        self.report()
        print(f"=== Scan complete! Output: {self.output_dir} ===")

if __name__ == "__main__":
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else input("Enter target: ")
    pipeline = VulnPipeline(target)
    pipeline.run()
```

### 5. 结果分析与去重

```bash
# Nuclei结果分析
cat nuclei_results.json | jq -r 'select(.info.severity == "critical") | .info.name' | sort -u

# 按IP统计漏洞数量
cat nuclei_results.json | jq -r '.host' | sort | uniq -c | sort -rn

# 按模板统计
cat nuclei_results.json | jq -r '.["template-id"]' | sort | uniq -c | sort -rn

# 生成HTML报告
cat nuclei_results.json | jq -r '
  "<tr><td>\(.host)</td><td>\(.info.name)</td><td>\(.info.severity)</td></tr>"
' | sed '1i\<table><tr><th>Host</th><th>Vulnerability</th><th>Severity</th></tr>' | sed '$a\</table>' > report.html
```

### 6. 分布式扫描

```bash
# 多目标仍用内置 nuclei/httpx，不使用 Interlace/masscan
userData/mopmonk_tools/nuclei.exe -l targets.txt -severity critical,high,medium -o nuclei_results.txt
```

## 自动化工具链

| 阶段 | 工具 | 功能 |
|:---|:---|:---|
| 信息收集 | subfinder | 子域名发现 |
| 存活检测 | httpx | HTTP 服务存活 |
| URL 收集 | katana | 端点发现 |
| 目录枚举 | ffuf | 隐藏路径 |
| 漏洞扫描 | nuclei | 模板化扫描 |


## 常用工具

| 工具 | 用途 | 路径 |
|:---|:---|:---|
| subfinder | 子域名 | `userData/mopmonk_tools/subfinder.exe` |
| httpx | 存活探测 | `userData/mopmonk_tools/httpx.exe` |
| katana | 爬虫 | `userData/mopmonk_tools/katana.exe` |
| nuclei | 模板扫描 | `userData/mopmonk_tools/nuclei.exe` |
| ffuf | 路径枚举 | `userData/mopmonk_tools/ffuf.exe` |


## 参考资源
- [Nuclei Templates文档](https://nuclei.projectdiscovery.io/)
- [ProjectDiscovery工具链](https://github.com/projectdiscovery)
- [Awesome-Nuclei](https://github.com/nicolOmart/Awesome-Nuclei)