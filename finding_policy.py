"""Evidence gates and conservative severity policy, shared by storage/reporting."""
from __future__ import annotations

import re
from pathlib import Path

import database as db

SEVERITIES = {"critical", "high", "medium", "low", "info"}
OBSERVATIONS = {"registration_endpoint", "missing_csp", "missing_xfo", "hsts_options", "server_banner", "cors_headers", "public_endpoint"}
OBSERVATION_TITLES = {"registration_endpoint": "公开注册入口（注册滥用未验证）",
    "missing_csp": "CSP 配置观察", "missing_xfo": "页面嵌入策略观察",
    "hsts_options": "HSTS 配置观察", "server_banner": "服务响应信息观察",
    "cors_headers": "CORS 响应头观察（可利用性未验证）", "public_endpoint": "公开接口与攻击面观察"}


def event_body(task_id: int, event: dict) -> str:
    """Read only an artifact belonging to this task, never a model-supplied path."""
    payload = event.get("payload") or {}
    body = str(payload.get("body", ""))
    relative = payload.get("stdout_artifact")
    if relative:
        work = (db.get_mission_runtime(task_id).get("config") or {}).get("work_dir")
        root = Path(work) if work else Path(__file__).resolve().parent / "task_workspace" / f"task_{task_id}"
        path = (root / relative).resolve()
        if path.is_relative_to(root.resolve()) and path.is_file():
            body = path.read_text(encoding="utf-8", errors="replace")[:2_000_000]
    return body or str(event.get("summary") or "")


def _contains_private_key(body: str) -> bool:
    from cryptography.hazmat.primitives import serialization
    from cryptography.exceptions import UnsupportedAlgorithm
    for match in re.finditer(r"-----BEGIN ((?:RSA |EC |OPENSSH )?PRIVATE KEY)-----[\s\S]+?-----END \1-----", body):
        block = match.group(0).encode()
        try:
            if match.group(1) == "OPENSSH PRIVATE KEY":
                serialization.load_ssh_private_key(block, password=None)
            else:
                serialization.load_pem_private_key(block, password=None)
            return True
        except (ValueError, TypeError, UnsupportedAlgorithm):
            continue
    return False


def evaluate(task_id: int, title: str, status: str, severity: str,
             evidence_ids: list[str], verification: dict) -> tuple[str, str, dict]:
    proof = dict(verification or {})
    kind = str(proof.get("kind", "unknown"))
    events = [db.get_mission_event(task_id, ref) for ref in evidence_ids]
    events = [event for event in events if event and event.get("kind") == "test"
              and (event.get("payload") or {}).get("request_kind") == "target"
              and (event.get("payload") or {}).get("status") == "success"]
    proof["evidence_gate"] = "unverified"
    proof.setdefault("original_claim", title)
    proof["confidence"] = "unverified"
    proof["policy_version"] = 1
    if not events:
        proof["reason"] = "缺少成功执行的目标侧证据；工具/平台诊断不能作为漏洞"
        return "diagnostic", "info", proof
    if kind in OBSERVATIONS:
        proof["reason"] = "仅为攻击面或加固观察，未证明实际安全影响"
        return "informational", "info", proof
    # A deliberately small, deterministic verifier registry. Unsupported proof is
    # retained as a candidate rather than granting the model a confirmation flag.
    if kind == "sensitive_file":
        for event in events:
            payload = event.get("payload") or {}
            url = str(payload.get("url") or "")
            body = event_body(task_id, event)
            if payload.get("http_status") == 200 and payload.get("authenticated") is False and (
                (url.split("?", 1)[0].endswith("/.git/config") and re.search(r"\[core\][\s\S]{0,300}repositoryformatversion\s*=", body))
                or _contains_private_key(body)
            ):
                proof.update({"evidence_gate": "verified", "reason": "目标成功响应匹配敏感文件结构",
                              "verified_event_id": event["event_id"], "impact": "敏感配置或密钥内容可被读取", "confidence": "verified"})
                return "confirmed", "medium", proof
    proof["reason"] = "当前没有满足该类型的确定性验证器；保留待验证，禁止报告为已确认漏洞"
    return ("refuted" if status == "refuted" else "uncertain"), "info", proof
