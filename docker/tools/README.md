# ./docker/tools/ — 可选预置工具目录

构建镜像时，本目录内的**静态二进制**会被优先复制到镜像 `/usr/local/bin`（见 `docker/tools-install.sh`）。

适用于：GitHub Releases 下载不到时（网络受限），把需要的工具 linux-amd64 可执行文件直接放进来：

```
docker/tools/
├── nuclei
├── httpx
├── katana
├── subfinder
└── ffuf
```

放置后重新构建：

```bash
docker compose build
docker compose up -d
```

文件名即命令名（如 `nuclei`），构建脚本会 `chmod +x`。

> 本目录为占位文件，保持非空以便 Docker COPY。