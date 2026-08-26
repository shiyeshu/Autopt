#!/bin/sh
# AutoPT Linux 工具集安装脚本（镜像构建时执行）
# - 优先使用构建上下文 ./docker/tools/ 预置的静态二进制（GitHub 不可达时用）
# - 其余从 GitHub Releases 下载 linux-amd64 静态二进制到 /usr/local/bin
# - 下载失败仅告警不阻塞构建：Web 服务可正常启动，缺失工具会在任务执行时报 command not found
set -e

GH="https://github.com"
TMPDIR_TOOLS=$(mktemp -d)
trap 'rm -rf "$TMPDIR_TOOLS"' EXIT

# 1) 预置工具（构建上下文 docker/tools/，最高优先）
if [ -d /tmp/autopt-tools ]; then
  echo "[tools] 使用构建上下文预置工具..."
  find /tmp/autopt-tools -maxdepth 1 -type f | while read -r f; do
    cp -f "$f" /usr/local/bin/ && chmod +x "/usr/local/bin/$(basename "$f")"
  done
fi

# 2) Python 工具（apt 无包或版本旧，用 pip 装）
pip install --no-cache-dir -q sqlmap dirsearch || echo "[tools] WARN: sqlmap/dirsearch 安装失败"

# 3) Go 静态二进制（projectdiscovery 系列 + ffuf）
fetch_bin() { # name 下载URL(或留空表示已装)
  name="$1"; url="$2"
  if command -v "$name" >/dev/null 2>&1; then
    echo "[tools] $name 已就绪"; return 0
  fi
  echo "[tools] 下载 $name ..."
  pkg="$TMPDIR_TOOLS/$name.pkg"
  if ! curl -fsSL --connect-timeout 20 "$url" -o "$pkg"; then
    echo "[tools] WARN: $name 下载失败（可手动下载后放入 ./docker/tools/ 重新构建）"
    return 0
  fi
  mkdir -p "$TMPDIR_TOOLS/$name.dir"
  case "$url" in
    *.zip) unzip -oq "$pkg" -d "$TMPDIR_TOOLS/$name.dir" ;;
    *.tar.gz) tar -xzf "$pkg" -C "$TMPDIR_TOOLS/$name.dir" ;;
    *) mv "$pkg" "$TMPDIR_TOOLS/$name.dir/$name" ;;
  esac
  if find "$TMPDIR_TOOLS/$name.dir" -maxdepth 1 -type f -name "$name" | grep -q .; then
    cp "$TMPDIR_TOOLS/$name.dir/$name" /usr/local/bin/ && chmod +x "/usr/local/bin/$name"
    echo "[tools] $name 安装完成"
  else
    echo "[tools] WARN: $name 解压后未找到可执行文件（目录内容见上）"
    ls "$TMPDIR_TOOLS/$name.dir" || true
  fi
  rm -rf "$TMPDIR_TOOLS/$name.dir" "$TMPDIR_TOOLS/$name.pkg"
}

# 版本参数（升级工具时改这里，或换成你自己验证过的版本）
NUCLEI_V=3.3.7
HTTPX_V=1.6.9
KATANA_V=1.1.2
SUBFINDER_V=2.6.7
FFUF_V=2.1.0

fetch_bin nuclei   "$GH/projectdiscovery/nuclei/releases/download/v${NUCLEI_V}/nuclei_${NUCLEI_V}_linux_amd64.zip"
fetch_bin httpx    "$GH/projectdiscovery/httpx/releases/download/v${HTTPX_V}/httpx_${HTTPX_V}_linux_amd64.zip"
fetch_bin katana   "$GH/projectdiscovery/katana/releases/download/v${KATANA_V}/katana_${KATANA_V}_linux_amd64.zip"
fetch_bin subfinder "$GH/projectdiscovery/subfinder/releases/download/v${SUBFINDER_V}/subfinder_${SUBFINDER_V}_linux_amd64.zip"
fetch_bin ffuf     "$GH/ffuf/ffuf/releases/download/v${FFUF_V}/ffuf_${FFUF_V}_linux_amd64.tar.gz"

echo "[tools] 工具集准备完成："
ls /usr/local/bin | grep -E '^(nmap|whois|curl|sqlmap|dirsearch|nuclei|httpx|katana|subfinder|ffuf)$' | sort