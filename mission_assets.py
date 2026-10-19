"""Asset observations linked to genuine target response events."""
from __future__ import annotations

import ipaddress
import json
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import database as db
from mission_contract import target_host, in_scope


class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__(); self.links = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in {"href", "src", "action"} and value and len(self.links) < 200:
                self.links.append(value)


def sync_assets(task_id: int, contract: dict):
    task = db.get_task(task_id)
    if not task or not task.get("project_id"):
        return
    for event in db.all_mission_events(task_id, kinds=["test"]):
        payload = event.get("payload") or {}
        url = payload.get("url")
        if not url or payload.get("request_kind") != "target" or not in_scope(url, contract):
            continue
        host = target_host(url)
        try:
            ipaddress.ip_address(host); host_type = "ip"
        except ValueError:
            host_type = "domain"
        detail = {"host": host, "scope": "in_scope", "state": "observed",
                  "evidence_ids": [event["event_id"]], "http_status": payload.get("http_status")}
        def add(kind, value, data):
            db.add_asset(task["project_id"], kind, value, json.dumps(data, ensure_ascii=False),
                         source=event["event_id"], task_id=task_id)
        add(host_type, host, detail)
        add("url", url, detail)
        if payload.get("http_status"):
            parsed = urlsplit(url)
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            add("port", f"{host}:{port}/tcp", {**detail, "protocol": parsed.scheme, "port": port})
        for service in payload.get("services", []):
            ip = str(service.get("host") or host)
            add("ip", ip, {**detail, "state": "observed", "related_domain": host})
            add("port", f"{ip}:{service['port']}/{service.get('protocol', 'tcp')}",
                {**detail, "host": ip, "service": service.get("service", ""), "port": service["port"]})
        parser = LinkParser()
        try:
            parser.feed(str(payload.get("body") or ""))
        except Exception:
            continue
        for link in parser.links:
            candidate = urljoin(url, link)
            if urlsplit(candidate).scheme not in {"http", "https"}:
                continue
            add("url", candidate, {"host": target_host(candidate), "scope": "in_scope" if in_scope(candidate, contract) else "passive_candidate",
                                   "state": "inferred", "evidence_ids": [event["event_id"]]})
