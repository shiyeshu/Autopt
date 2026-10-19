"""Start a real isolated API process and verify the built SPA and auth routes."""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import ExitStack
from urllib.parse import urljoin
from pathlib import Path


def cleanup_temporary_directory(directory):
    # Windows may release file/SQLite handles shortly after the process exits.
    # Retry only cleanup of this known temporary directory, with a fixed limit.
    for attempt in range(20):
        try:
            directory.cleanup()
            return
        except (PermissionError, NotADirectoryError):
            if attempt == 19:
                raise
            time.sleep(0.1)


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with ExitStack() as cleanup:
        directory = tempfile.TemporaryDirectory(prefix="autopt-smoke-")
        cleanup.callback(cleanup_temporary_directory, directory)
        tmp = directory.name
        env = {**os.environ, "AUTOPT_DB_PATH": str(Path(tmp) / "smoke.db"),
               "AUTOPT_INITIAL_ADMIN_PASSWORD": "isolated-smoke-password",
               "OPENAI_API_KEY": "offline-smoke-no-model-calls"}
        log_path = Path(tmp) / "server.log"
        with log_path.open("wb") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "server:app", "--host", "127.0.0.1",
                 "--port", str(port)], cwd=root, env=env, stdout=log, stderr=log)
            try:
                base = f"http://127.0.0.1:{port}"

                def request(path, data=None, token=None, expected=200):
                    headers = {}
                    if data is not None:
                        headers["Content-Type"] = "application/json"
                    if token:
                        headers["Authorization"] = f"Bearer {token}"
                    req = urllib.request.Request(base + path, headers=headers,
                        data=json.dumps(data).encode() if data is not None else None)
                    try:
                        response = urllib.request.urlopen(req, timeout=5)
                    except urllib.error.HTTPError as exc:
                        response = exc
                    with response:
                        body = response.read().decode()
                        if response.status != expected:
                            raise AssertionError(f"{path}: {response.status}, expected {expected}: {body[:200]}")
                        return body

                for _ in range(60):
                    if process.poll() is not None:
                        raise RuntimeError("API process exited during startup")
                    try:
                        health = json.loads(request("/api/health"))
                        assert health["ok"]
                        break
                    except (OSError, AssertionError):
                        time.sleep(0.5)
                else:
                    raise RuntimeError("API did not start within 30 seconds")
                assert json.loads(request("/api/v1/health"))["ok"]
                request("/api/overview", expected=401)
                request("/api/v1/missions", expected=401)
                auth = json.loads(request("/api/auth/login", {"username": "admin", "password": "isolated-smoke-password"}))
                token = auth["token"]
                assert json.loads(request("/api/auth/me", token=token))["username"] == "admin"
                json.loads(request("/api/overview", token=token))
                json.loads(request("/api/mission/status", token=token))
                assets = []
                for page in ["/", "/settings/model"]:
                    html = request(page)
                    assets = re.findall(r'(?:src|href)="((?:\./|/)assets/[^"]+)"', html)
                    if not assets:
                        raise AssertionError("built SPA did not expose any static assets")
                    for asset in assets:
                        resolved = urljoin(page, asset)
                        body = request(resolved)
                        if body.lstrip().startswith("<!DOCTYPE html>"):
                            raise AssertionError(f"{resolved}: SPA fallback returned for static asset")
                request("/api/auth/logout", {}, token)
                request("/api/auth/me", token=token, expected=401)
                print(json.dumps({"ok": True, "health": health, "auth": "passed",
                                  "mission_status": "passed", "spa_assets": len(assets)}))
            except Exception:
                print(log_path.read_text(encoding="utf-8", errors="replace")[-4000:])
                raise
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                # Popen retains its Windows process handle until collection.
                # Explicitly release it before TemporaryDirectory cleanup.
                del process
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
