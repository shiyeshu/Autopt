"""Persisted mission boundaries and budgets. No model-dependent authorization."""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit


def target_host(value: str) -> str:
    value = str(value or "").strip()
    try:
        return ipaddress.ip_address(value).compressed.lower()
    except ValueError:
        pass
    try:
        parsed = urlsplit(value if "://" in value else "//" + value)
        host = (parsed.hostname or "").lower().rstrip(".")
        return host.encode("idna").decode("ascii")
    except (ValueError, UnicodeError):
        return ""


def build_contract(target: str, units: int, overrides: dict | None = None) -> dict:
    if type(units) is not int or not 0 <= units <= 1000:
        raise ValueError("测试单元必须为 0..1000 的整数，0 表示 AI 自主结束")
    host = validate_target(target)
    values = dict(overrides or {})
    extras = values.get("scope_hosts", [])
    if not isinstance(extras, list) or len(extras) > 100 or not all(isinstance(h, str) for h in extras):
        raise ValueError("scope_hosts 必须是最多 100 个主机的数组")
    if type(values.get("allow_unmetered_tools", False)) is not bool:
        raise ValueError("allow_unmetered_tools 必须是布尔值")
    from mission_scope import parse_targets
    targets = parse_targets(values.get('targets', [target]))
    hosts = list(dict.fromkeys([host] + [validate_target(value) for value in targets] + [validate_target(h) for h in extras]))
    roots = [validate_target(value) for value in values.get('scope_roots', [])]
    excluded = [validate_target(value) for value in values.get('excluded_hosts', [])]
    def optional_limit(key, maximum):
        raw = values.get(key)
        if raw is None:
            return None
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ValueError(f"调用限制必须为整数: {key}")
        if not 0 <= raw <= maximum:
            raise ValueError(f"invalid budget: {key}")
        return raw or None
    limits = {key: optional_limit(key, maximum) for key, maximum in {
        "tool_calls": 20000, "target_requests": 20000, "preparation_calls": 200,
        "repair_calls": 20, "model_calls": 10000, "tokens": 16_000_000, "wall_seconds": 86400,
    }.items()}
    return {
        "schema_version": 1, "budget_policy_version": 3,
        "token_budget_mode": "explicit" if limits["tokens"] is not None else "disabled",
        "explicit_budget_keys": [key for key, value in limits.items() if value is not None],
        "target": target, "targets": targets, "scope_hosts": hosts, "scope_roots": roots, "excluded_hosts": excluded,
        "start_mode": values.get('start_mode', 'targets'), "scope_expansion": values.get('scope_expansion', 'exact'),
        "scope_revision": values.get('scope_revision', 0), "allow_subdomains": bool(roots),
        "allow_unmetered_tools": bool(values.get("allow_unmetered_tools", False)),
        "completion_mode": "autonomous" if units == 0 else "bounded",
        "budgets": {"test_units": units or None, **limits},
        "report_policy": "automatic_after_testing", "scope_policy": "domain_family" if roots else "exact_host",
    }


def inherited_budget_overrides(contract: dict) -> dict:
    """Carry explicit choices forward, discarding previous generated limits."""
    limits = dict(contract.get("allowance_budgets", contract.get("budgets", {})))
    if contract.get("budget_policy_version", 0) >= 3:
        return {key: limits[key] for key in contract.get("explicit_budget_keys", []) if key in limits}
    units = limits.get("test_units", 1)
    defaults = {"tool_calls": min(20000, units * 20 + 20), "target_requests": min(20000, units * 20),
                "preparation_calls": 20, "repair_calls": 3, "model_calls": min(10000, units * 16 + 10),
                "wall_seconds": min(7200, max(300, units * 180))}
    carried = {key: value for key, value in limits.items() if key in defaults and value != defaults[key]}
    tokens = limits.get("tokens")
    if contract.get("token_budget_mode") == "explicit" or (not contract.get("token_budget_mode") and
            tokens not in {None, min(16_000_000, units * 128000 + 64000), units * 16000 + 32000}):
        carried["tokens"] = tokens
    return carried


def validate_target(target: str) -> str:
    if not isinstance(target, str):
        raise ValueError("目标必须是字符串")
    host = target_host(target)
    if not host or any(c.isspace() for c in target):
        raise ValueError("目标必须是有效的 HTTP(S) URL、域名或 IP")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if len(host) > 253 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in host.split(".")):
            raise ValueError("无效的目标域名")
    if "://" in target and urlsplit(target).scheme not in {"http", "https"}:
        raise ValueError("仅支持 HTTP(S) 目标")
    try:
        # Bare IPv6 is a host, not a URL with a malformed port.
        ipaddress.ip_address(target)
        return host
    except ValueError:
        pass
    parsed = urlsplit(target if "://" in target else "//" + target)
    try:
        if parsed.username or parsed.password or (parsed.port is not None and not 1 <= parsed.port <= 65535):
            raise ValueError("目标 URL 不能包含凭据，端口必须有效")
    except ValueError as exc:
        raise ValueError("目标 URL 或端口无效") from exc
    return host


def in_scope(value: str, contract: dict) -> bool:
    try:
        host = validate_target(value)
        if any(host == blocked or host.endswith('.' + blocked) for blocked in contract.get('excluded_hosts', [])):
            return False
        return host in contract.get('scope_hosts', []) or any(host == root or host.endswith('.' + root) for root in contract.get('scope_roots', []))
    except ValueError:
        return False
