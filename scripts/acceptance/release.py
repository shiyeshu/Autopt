"""Verify a clean release archive in a new, relocatable directory."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    from build_release import get_version
    archive = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else root / "dist_release" / f"autopt-{get_version()}-win-x64-portable.zip"
    summary = {"archive": archive.name, "passed": False, "checks": {}}
    output = archive.with_name(archive.stem + "-verification.json")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert digest == archive.with_suffix(".zip.sha256").read_text().split()[0], "archive SHA256 mismatch"
    summary["sha256"] = digest
    secrets = []
    local_db = root / "data" / "autopt.db"
    if local_db.is_file():
        with sqlite3.connect(f"file:{local_db}?mode=ro", uri=True) as conn:
            for key, raw in conn.execute("SELECT key,value FROM settings"):
                value = json.loads(raw)
                if any(term in key.upper() for term in ("API_KEY", "PASSWORD", "SECRET")) and isinstance(value, str) and len(value) >= 8:
                    secrets.append(value.encode())
    directory = tempfile.TemporaryDirectory(prefix="AutoPT release relocation ")
    try:
        target = Path(directory.name)
        with zipfile.ZipFile(archive) as bundled:
            assert bundled.testzip() is None, "ZIP integrity failure"
            members = bundled.namelist()
            assert len(members) == len(set(members)), "duplicate ZIP entries"
            for name in members:
                path = (target / name).resolve()
                assert path.is_relative_to(target), "unsafe ZIP entry"
                parts = Path(name).parts[1:]
                assert not any(p in {"data", "reports", "logs", "task_workspace", "venv", "node_modules", ".git"} for p in parts[:1]), "runtime data included"
                assert not any(p.startswith(".env") for p in parts), "environment file included"
                public_ca = name.endswith("/runtime/Lib/site-packages/certifi/cacert.pem")
                assert public_ca or Path(name).suffix.lower() not in {".db", ".log", ".pem", ".key", ".pfx"}, "credential/runtime file included"
                if secrets and Path(name).suffix.lower() in {".py", ".js", ".json", ".yaml", ".md", ".txt", ".html", ".cjs"}:
                    content = bundled.read(name)
                    assert not any(secret in content for secret in secrets), "local credential found in release"
            bundled.extractall(target)
        app = next(target.iterdir())
        manifest = json.loads((app / "release-manifest.json").read_text(encoding="utf-8"))
        actual = {p.relative_to(app).as_posix() for p in app.rglob("*") if p.is_file()} - {"release-manifest.json"}
        assert actual == set(manifest["files"]), "manifest file list mismatch"
        for name, expected in manifest["files"].items():
            assert hashlib.sha256((app / name).read_bytes()).hexdigest() == expected, "manifest checksum mismatch: " + name
        summary["checks"].update({"archive_integrity": True, "manifest_files": len(actual), "no_local_credentials_or_task_data": True})
        if (app / "runtime" / "python.exe").is_file():
            py = app / "runtime" / "python.exe"
            env = {k: v for k, v in os.environ.items() if not any(k.startswith(prefix) for prefix in (
                "OPENAI_", "MAIN_", "SHADOW_", "AUTH_", "AUTOPT_", "STRATEGIST_", "DEPUTY_", "OPERATOR_", "INSPECTOR_"))}
            env.update({"AUTOPT_BUNDLED_RUNTIME": "1", "AUTOPT_SKIP_VENV": "1", "PYTHONIOENCODING": "utf-8"})
            def run(args, label, input_text=None, timeout=90):
                result = subprocess.run([str(py), *args], cwd=app, env=env, input=input_text,
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
                if result.returncode:
                    raise AssertionError(label + " failed:\n" + (result.stdout + result.stderr)[-4000:])
                summary["checks"][label] = True
                return result.stdout + result.stderr
            run(["install.py"], "first_run_without_python_or_pip", "\n")
            run(["-c", "import auth; import database as d; assert d.get_setting('OPENAI_API_KEY') is None or not d.get_setting('OPENAI_API_KEY')"], "unconfigured_server_auth")
            password = (app / "data" / "initial-admin-password.txt").read_text(encoding="utf-8").strip()
            assert len(password) >= 12, "random initial password missing"
            summary["checks"]["random_initial_password"] = True
            smoke = run(["scripts/smoke_app.py"], "relocated_api_auth_spa")
            assert '"ok": true' in smoke, "smoke did not finish"
            regression = run(["-m", "unittest", "discover", "-s", "tests", "-v"], "relocated_regression", timeout=180)
            summary["regression_result"] = "\n".join(line for line in regression.splitlines() if line.startswith("Ran ") or line == "OK")
        summary["passed"] = True
    finally:
        # Only TemporaryDirectory's own checked path is cleaned up; Windows file
        # handles can take a moment to close after child processes finish.
        for attempt in range(30):
            try:
                directory.cleanup()
                break
            except PermissionError:
                if attempt == 29:
                    raise
                time.sleep(0.1)
        output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
