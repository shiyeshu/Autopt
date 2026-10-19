"""Persistent local capability catalog; discovery never contacts a target."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
from pathlib import Path

import database as db
from tool_capabilities import inspect_tool, _fingerprint

_lock = threading.Lock()
_job = {}
KNOWN = {
    "curl": ("HTTP 请求与响应采集", "--help", "--version"),
    "httpx": ("HTTP 状态、指纹与证书侦察", "-h", "-version"),
    "nmap": ("端口与服务识别", "-h", "--version"),
    "ffuf": ("路径与参数枚举", "-h", "-V"),
    "dirsearch": ("Web 路径枚举", "--help", "--version"),
    "sqlmap": ("SQL 注入验证", "-hh", "--version"),
    "subfinder": ("被动子域发现", "-h", "-version"),
    "nuclei": ("模板化安全检测", "-h", "-version"),
}
ADAPTERS = {"curl", "httpx", "nmap"}
REQUIRED_FLAGS = {
    "curl": {"--disable", "--silent", "--show-error", "-i", "--max-time", "--max-redirs", "--url"},
    "httpx": {"-u", "-silent", "-json", "-timeout", "-retries", "-threads", "-no-fallback"},
    "nmap": {"-sT", "-Pn", "-n", "-p", "--host-timeout", "-oX"},
}


def adapter_spec(tool_id: str, entrypoint: str) -> dict | None:
    bundled = Path(__file__).resolve().parent / "config" / "tool_adapters.json"
    specs = json.loads(bundled.read_text(encoding="utf-8")) if bundled.is_file() else {}
    manifest = Path(entrypoint).with_suffix(".autopt.json")
    if manifest.is_file() and manifest.stat().st_size < 100000:
        # A local manifest is administrator-authored configuration, never model output.
        spec = json.loads(manifest.read_text(encoding="utf-8"))
    else:
        spec = specs.get(tool_id)
    if spec is None:
        return None
    if not isinstance(spec, dict) or not isinstance(spec.get("fixed_args", []), list) or not all(isinstance(a, str) for a in spec.get("fixed_args", [])):
        raise ValueError("清单 fixed_args 必须是字符串数组")
    if not isinstance(spec.get("parameters", {}), dict):
        raise ValueError("清单 parameters 必须是对象")
    if spec.get("target_flag") is not None and not isinstance(spec["target_flag"], str):
        raise ValueError("清单 target_flag 必须是字符串")
    for definition in spec.get("parameters", {}).values():
        if not isinstance(definition, dict) or not isinstance(definition.get("flag"), str):
            raise ValueError("清单参数必须包含 flag")
        if definition.get("pattern"):
            re.compile(definition["pattern"])
    return spec


def tools_root() -> Path:
    from config import config
    root = Path(db.get_setting("TOOLS_ROOT_DIR") or config.TOOLS_ROOT_DIR).expanduser()
    root = (root if root.is_absolute() else config.PROJECT_ROOT / root).resolve()
    if root == (config.PROJECT_ROOT / "aptools").resolve():
        root.mkdir(parents=True, exist_ok=True)
    return root


def catalog_index() -> list[dict]:
    latest = {}
    for row in db.list_tool_capabilities():
        if row["tool_id"] in latest:
            continue
        p = row.get("profile", {})
        if p.get("retired"):
            latest[row["tool_id"]] = None
            continue
        status = row["status"]
        if p.get("catalog_root") and Path(p["catalog_root"]).resolve() != tools_root():
            status = "stale"
        if not Path(row["entrypoint"]).is_file() or _fingerprint(row["entrypoint"]) != row["fingerprint"]:
            status = "stale"
        latest[row["tool_id"]] = {"tool_id": row["tool_id"], "entrypoint": row["entrypoint"],
            "status": status, "version": p.get("version", ""), "description": p.get("description", ""),
            "executable": status == "ready" and bool(p.get("adapter")),
            "capability_ref": f"{row['tool_id']}@{row['fingerprint']}"}
    return [item for item in latest.values() if item is not None]


def get_profile(tool_id: str) -> dict:
    candidates = db.list_tool_capabilities(tool_id)
    if not candidates:
        raise ValueError("tool_not_indexed: 请在设置页刷新工具目录")
    row = candidates[0]
    if row["profile"].get("catalog_root") and Path(row["profile"]["catalog_root"]).resolve() != tools_root():
        raise ValueError("tool_stale: 工具目录配置已变化，请刷新目录")
    if not Path(row["entrypoint"]).is_file() or _fingerprint(row["entrypoint"]) != row["fingerprint"]:
        raise ValueError("tool_stale: 工具版本或入口已变化，请刷新目录")
    return row


def discover(root: str | Path | None = None, refresh: bool = False) -> dict:
    from process_runner import run_argv
    base = Path(root).resolve() if root else tools_root()
    if not base.is_dir():
        raise ValueError("工具目录不存在")
    results = []
    # Scan once, no model and no guessing per task. Unknown executables stay unexecuted.
    files = []
    for directory, dirs, names in os.walk(base):
        dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "__pycache__", "venv", ".venv"}]
        for name in names:
            path = Path(directory) / name
            suffix, stem = path.suffix.lower(), path.stem.lower()
            if suffix not in {".exe", ".py", ".sh", ".bat", ".cmd"} or stem in {"uninstall", "setup", "__init__"}:
                continue
            # Source dependencies are not tool entrypoints. A manifest can opt in
            # any script; known tools and standalone binaries remain discoverable.
            if (stem in KNOWN or suffix == ".exe" or path.with_suffix(".autopt.json").is_file()
                    or path.parent == base or (path.parent.parent == base and stem == path.parent.name.lower())):
                files.append(path)
        if len(files) > 5000:
            break
    candidates = {}
    for path in sorted(files, key=lambda x: (len(x.parts), str(x))):
        stem = path.stem.lower()
        candidates.setdefault(stem, path)
    # curl is the only PATH fallback; name alone is not enough to run arbitrary programs.
    if "curl" not in candidates and shutil.which("curl.exe" if os.name == "nt" else "curl"):
        candidates["curl"] = Path(shutil.which("curl.exe" if os.name == "nt" else "curl"))
    for name, entry in sorted(candidates.items(), key=lambda item: (item[0] not in KNOWN, item[0]))[:200]:
        cap = inspect_tool(name, str(entry.resolve()))
        if cap["status"] == "ready" and not refresh and cap["profile"].get("catalog_root") == str(base):
            results.append({"tool_id": name, "status": "ready", "cached": True})
            continue
        profile = cap["profile"]
        profile.pop("retired", None)
        profile["catalog_root"] = str(base)
        try:
            spec = adapter_spec(name, str(entry))
        except (ValueError, TypeError, OSError, re.error) as exc:
            profile.update({"adapter": None, "description": "工具清单无效", "manifest_error": str(exc)[:500]})
            db.upsert_tool_capability(name, cap["fingerprint"], str(entry), profile, "failed")
            results.append({"tool_id": name, "status": "failed", "reason": "invalid_manifest"})
            continue
        if (name not in KNOWN and not spec) or entry.suffix.lower() not in {".exe", ".py", ""}:
            profile["description"] = "未识别入口；只读索引，尚未探查"
            db.upsert_tool_capability(name, cap["fingerprint"], str(entry), profile, "discovered")
            results.append({"tool_id": name, "status": "discovered"})
            continue
        description, help_flag, version_flag = KNOWN[name] if name in KNOWN else (spec.get("description", "本机工具"), "--help", "--version")
        prefix = [sys.executable, str(entry)] if entry.suffix.lower() == ".py" else [str(entry)]
        help_result = run_argv(prefix + [help_flag] + (["all"] if name == "curl" else []), str(entry.parent), timeout=8, output_limit=200000)
        version_result = run_argv(prefix + [version_flag], str(entry.parent), timeout=5, output_limit=12000)
        help_text = (help_result.stdout + "\n" + help_result.stderr).strip()
        flags = sorted(set(re.findall(r"(?<![\w])--?[a-zA-Z][\w-]*", help_text)))
        for group in re.findall(r"(?<!\w)-[A-Za-z][\w]*(?:/[A-Za-z][\w]*)+", help_text):
            flags = sorted(set(flags) | {"-" + part.lstrip("-") for part in group.split("/")})
        ready = help_result.status == "success" and bool(flags)
        if spec:
            manifest_flags = [arg for arg in spec.get("fixed_args", []) if str(arg).startswith("-")]
            manifest_flags.append(spec.get("target_flag"))
            manifest_flags += [v.get("flag") for v in spec.get("parameters", {}).values()]
            executable_spec = ready and all(flag in flags for flag in manifest_flags if flag)
        else:
            executable_spec = False
        profile.update({"description": description, "prefix": prefix,
            "version": (version_result.stdout + version_result.stderr).strip()[:500],
            "help": help_text[:200000], "options": flags,
            "probe_exit_code": help_result.exit_code, "probe_required": not ready,
            "adapter": name if name in ADAPTERS and REQUIRED_FLAGS[name].issubset(flags) else ("manifest" if executable_spec else None),
            "adapter_spec": spec if executable_spec else None,
            "verification": "local_help" if ready else "probe_failed",
            "arguments_schema": spec if executable_spec else argument_schema(name),
            "verified_examples": [{"tool_id": name, "target": "https://example.invalid/", "options": {}}] if ready and name in ADAPTERS else [],
        })
        # Older httpx releases initialize DIT on every run, even without page
        # classification flags. Its implicit model download must not consume a
        # mission timeout. New releases make classification opt-in (-kb).
        if (name == "httpx" and "-filter-page-type" in flags and "-knowledge-base" not in flags
                and not (Path.home() / ".dit" / "model.json").is_file()):
            profile["adapter"] = None
            profile["execution_note"] = "此 httpx 版本依赖未就绪的 DIT 模型；请升级至分类按需加载的版本，或按工具官方说明准备模型后刷新。当前使用内置 HTTP/curl。"
            profile["description"] += "（运行依赖未就绪，请使用内置 HTTP/curl）"
        status = "ready" if ready else "failed"
        db.upsert_tool_capability(name, cap["fingerprint"], str(entry), profile, status)
        results.append({"tool_id": name, "status": status, "cached": False})
    active = {item["tool_id"] for item in results}
    for row in db.list_tool_capabilities():
        if row["tool_id"] not in active and row["profile"].get("catalog_root") == str(base):
            profile = {**row["profile"], "adapter": None, "retired": True}
            db.upsert_tool_capability(row["tool_id"], row["fingerprint"], row["entrypoint"], profile, "retired")
    return {"root": str(base), "tools": results}


def argument_schema(tool_id: str) -> dict:
    schemas = {
        "curl": {"method": "GET|HEAD", "headers": "object, optional", "timeout": "1..60 seconds"},
        "httpx": {"timeout": "1..30 seconds"},
        "nmap": {"ports": "comma-separated 1..65535 (max 32)", "timeout": "1..60 seconds"},
    }
    return schemas.get(tool_id, {"note": "帮助已索引；当前没有受控执行适配器"})


def build_manifest_argv(cap: dict, target: str, options: dict) -> tuple[dict, list[str], int]:
    from task_logging import get_work_dir
    from mission_contract import target_host
    spec = cap["profile"]["adapter_spec"]
    parameters = spec.get("parameters", {})
    if set(options) - set(parameters):
        raise ValueError("unsupported manifest parameters")
    argv = list(cap["profile"]["prefix"]) + list(spec.get("fixed_args", []))
    target_value = target_host(target) if spec.get("target_format") == "host" else target
    if cap["tool_id"] == "ffuf":
        if "FUZZ" not in target:
            raise ValueError("ffuf target URL 必须包含 FUZZ 占位符")
    argv += [spec["target_flag"], target_value] if spec.get("target_flag") else [target_value]
    for key, definition in parameters.items():
        value = options.get(key)
        if value is None:
            if definition.get("required"):
                raise ValueError("missing option: " + key)
            continue
        kind = definition.get("type", "string")
        if kind == "input_path":
            path = Path(str(value)).resolve()
            roots = [tools_root(), Path(get_work_dir() or ".").resolve()]
            if not path.is_file() or not any(path.is_relative_to(root) for root in roots):
                raise ValueError("input path must be inside tools root or task workspace")
            value = str(path)
        elif kind == "integer":
            value = int(value)
            if not int(definition.get("min", 0)) <= value <= int(definition.get("max", 1000)):
                raise ValueError("option out of range: " + key)
        elif definition.get("choices") and value not in definition["choices"]:
            raise ValueError("unsupported option value: " + key)
        if definition.get("pattern") and not re.fullmatch(definition["pattern"], str(value)):
            raise ValueError("invalid option: " + key)
        if any(c in str(value) for c in "\x00\r\n") or str(value).startswith("-"):
            raise ValueError("invalid option value")
        argv += [definition["flag"], str(value)]
    return cap, argv, min(max(int(spec.get("timeout", 35)), 1), 120)


def build_argv(tool_id: str, target: str, options: dict | None = None) -> tuple[dict, list[str], int]:
    cap = get_profile(tool_id)
    p = cap["profile"]
    if cap["status"] != "ready" or not p.get("adapter"):
        raise ValueError("unsupported: " + p.get("execution_note", "此工具尚未具备可执行适配器，请使用已就绪工具"))
    opts = dict(options or {})
    if p.get("adapter") == "manifest":
        return build_manifest_argv(cap, target, opts)
    allowed = set(argument_schema(tool_id))
    if set(opts) - allowed:
        raise ValueError("unsupported_options: " + ",".join(sorted(set(opts) - allowed)))
    timeout = max(1, min(int(opts.get("timeout", 20)), 60 if tool_id != "httpx" else 30))
    argv = list(p.get("prefix") or [cap["entrypoint"]])
    if tool_id == "curl":
        method = str(opts.get("method", "GET")).upper()
        if method not in {"GET", "HEAD"}:
            raise ValueError("此适配器仅支持 GET/HEAD")
        argv += ["--disable", "--silent", "--show-error", "-i", "--max-time", str(timeout), "--max-redirs", "0"]
        if method == "HEAD":
            argv += ["--head"]
        headers = opts.get("headers") or {}
        if not isinstance(headers, dict) or len(headers) > 30:
            raise ValueError("invalid headers")
        for key, value in headers.items():
            if any(c in str(key) + str(value) for c in "\r\n\x00") or not re.fullmatch(r"[\w-]+", str(key)):
                raise ValueError("invalid header")
            if str(key).lower() in {"host", "proxy-authorization"}:
                raise ValueError("unsupported header")
            argv += ["--header", f"{key}: {value}"]
        argv += ["--url", target]
    elif tool_id == "httpx":
        argv += ["-u", target, "-silent", "-json", "-timeout", str(timeout), "-retries", "0", "-threads", "1", "-no-fallback"]
        argv += [flag for flag in ("-status-code", "-title", "-web-server", "-ip", "-cname", "-disable-update-check") if flag in p["options"]]
    elif tool_id == "nmap":
        from mission_contract import target_host
        ports = str(opts.get("ports", "80,443"))
        if not re.fullmatch(r"\d{1,5}(,\d{1,5}){0,31}", ports) or any(not 1 <= int(v) <= 65535 for v in ports.split(",")):
            raise ValueError("invalid ports: 仅支持最多 32 个明确端口")
        argv += ["-sT", "-Pn", "-n", "-p", ports, "--host-timeout", f"{timeout}s", "-oX", "-", target_host(target)]
    # Every emitted flag must exist in help, including fixed adapter flags.
    emitted = [a for a in argv[len(p.get("prefix") or [cap["entrypoint"]]):] if a.startswith("-") and re.match(r"^--?[A-Za-z]", a)]
    missing = set(emitted) - set(p.get("options", []))
    if missing:
        raise ValueError("capability_mismatch: 本机帮助未确认参数 " + ",".join(sorted(missing)))
    return cap, argv, timeout


def discovery_status() -> dict:
    with _lock:
        if _job:
            return dict(_job)
    try:
        return json.loads(db.get_setting("TOOL_DISCOVERY_STATUS") or "{}")
    except ValueError:
        return {}


def start_discovery(root: str | None = None, refresh: bool = False) -> dict:
    with _lock:
        if _job.get("status") == "running":
            return dict(_job)
        _job.clear(); _job.update({"status": "running", "root": str(root or tools_root())})
    def work():
        try:
            result = {"status": "completed", **discover(root, refresh)}
        except Exception as exc:
            result = {"status": "failed", "error": str(exc)[:500]}
        with _lock:
            _job.clear(); _job.update(result)
        db.set_setting("TOOL_DISCOVERY_STATUS", json.dumps(result, ensure_ascii=False))
    threading.Thread(target=work, daemon=True, name="tool-discovery").start()
    return discovery_status()
