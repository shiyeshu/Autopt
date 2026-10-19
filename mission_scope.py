"""User-authored task entry and scope amendments, separate from target evidence."""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from mission_contract import target_host, validate_target


class ScopeIntent(BaseModel):
    targets: list[str] = Field(default_factory=list, max_length=100)
    excluded_hosts: list[str] = Field(default_factory=list, max_length=100)
    remove_exclusions: list[str] = Field(default_factory=list, max_length=100)
    replace_scope: bool = False
    expansion: Literal['inherit', 'exact', 'domain_family'] = 'inherit'
    changes_scope: bool = False


def parse_targets(values) -> list[str]:
    if isinstance(values, str):
        values = values.splitlines()
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise ValueError('目标须为逐行文本或字符串数组')
    result = []
    for value in values:
        value = value.strip()
        if not value or value in result:
            continue
        validate_target(value)
        result.append(value)
    if len(result) > 100:
        raise ValueError('最多支持 100 个初始目标')
    return result


@lru_cache(maxsize=1)
def _suffix_parser():
    import tldextract
    # Use the bundled public suffix snapshot, including shared hosting suffixes.
    return tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)


def domain_family(host: str) -> str:
    host = validate_target(host)
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        result = _suffix_parser()(host)
        return result.top_domain_under_public_suffix or host


def mentioned_hosts(text: str) -> set[str]:
    patterns = [r'https?://[A-Za-z0-9_~:/?#\[\]@!$&()*+,;=%.-]+',
                r'(?<![A-Za-z0-9_.-])(?:\*\.)?(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z0-9-]+(?::\d+)?',
                r'(?<![A-Za-z0-9_.-])localhost(?::\d+)?']
    hosts = set()
    for match in [match for pattern in patterns for match in re.finditer(pattern, text, re.I)]:
        value = match.group().rstrip('.,;:!?)]}，。；！？”').removeprefix('*.')
        try:
            hosts.add(validate_target(value))
        except ValueError:
            continue
    for literal in re.findall(r'[0-9a-fA-F:]{2,}', text):
        if literal.count(':') >= 2:
            try:
                hosts.add(ipaddress.ip_address(literal).compressed)
            except ValueError:
                pass
    return hosts


def needs_scope_interpretation(text: str) -> bool:
    return bool(mentioned_hosts(text) or re.search(r'https?://|授权|范围|子域|子站|边界|扩展|扩大|收窄|排除|追加|关联.{0,4}(?:站|域|资产)|scope|subdomain', text, re.I))


def scope_connection_error(exc: Exception) -> str:
    """Describe provider failure without exposing request bodies or credentials."""
    from config import config
    try:
        host = urlsplit(config.get_agent_base_url('MAIN') or '').hostname or '模型服务'
    except ValueError:
        host = '模型服务'
    causes, seen = [], set()
    cause = exc
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        causes.append(cause)
        cause = cause.__cause__ or cause.__context__
    status = next((getattr(item, 'status_code', None) for item in causes if getattr(item, 'status_code', None)), None)
    names = {type(item).__name__ for item in causes}
    logging.getLogger('autopt.server.scope').warning('Scope model request failed: host=%s types=%s status=%s', host, ','.join(sorted(names)), status)
    if any(isinstance(item, socket.gaierror) or 'getaddrinfo failed' in str(item).lower() or 'name or service not known' in str(item).lower() for item in causes):
        return f'无法解析模型服务域名 {host}（DNS 解析失败），任务尚未启动。请恢复网络或检查 DNS、代理连接后重试。'
    if status in {401, 403}:
        return f'模型服务 {host} 拒绝访问（HTTP {status}），任务尚未启动。请检查 MAIN 或全局 API Key 及访问权限。'
    if any('Missing API key' in str(item) for item in causes):
        return '尚未配置 MAIN 或全局 API Key，任务尚未启动。请在模型设置中填写并保存后重启服务。'
    if status == 429:
        return f'模型服务 {host} 返回限流或额度限制（HTTP 429），任务尚未启动。请检查服务端额度或稍后重试。'
    if status in {400, 404, 405, 422}:
        return f'模型服务 {host} 拒绝范围解析请求（HTTP {status}），任务尚未启动。请检查模型名称、API 地址及接口参数兼容性。'
    if any('Timeout' in name for name in names) or any(isinstance(item, TimeoutError) for item in causes):
        return f'连接模型服务 {host} 超时，任务尚未启动。请检查网络、代理或服务可用性后重试。'
    if any('SSL' in name or 'certificate' in str(item).lower() for item in causes for name in [type(item).__name__]):
        return f'模型服务 {host} 的 TLS 证书校验失败，任务尚未启动。请检查系统时间及网络代理的证书配置。'
    if names.intersection({'APIConnectionError', 'ConnectError', 'ConnectionError', 'ConnectionRefusedError'}):
        return f'无法连接模型服务 {host}，任务尚未启动。请检查网络、代理和服务地址。'
    if status and status >= 500:
        return f'模型服务 {host} 暂时异常（HTTP {status}），任务尚未启动，请稍后重试。'
    return '任务范围解析请求失败，任务尚未启动。请检查服务器范围解析错误日志。'


def interpret_instruction(text: str, current: dict | None = None) -> dict:
    from agents import create_llm
    from langchain_core.messages import HumanMessage, SystemMessage
    current = current or {}
    prompt = (
        'AUTOPT_SCOPE_INTERPRETER\n仅从用户本人的任务说明解析目标和范围变更，不执行测试。只返回 JSON：'
        '{"targets":["URL/域名/IP"],"excluded_hosts":["禁止访问的域名/IP"],"remove_exclusions":[],"replace_scope":false,'
        '"expansion":"inherit|exact|domain_family","changes_scope":true}。'
        '初次任务提取全部明确目标，不能猜测未给出的公司域名；运行中只提取本条新增的目标与排除项。'
        '用户要求扩展关联站点/子域时用 domain_family；明确只测列出的主机/禁止扩展时用 exact；否则 inherit。'
        '自然语言新任务默认允许探索所述站点所属的可注册域名及其子域，用户明确收窄时必须服从。'
        '排除项优先，不要把“不要测”的主机放入 targets。用户只是提问或描述工具结果而未要求变更范围时 changes_scope=false。'
        '用户明确“仅限这些目标”时 replace_scope=true 并列出保留的全部 targets；新增目标则 false。'
        '用户解除排除时在 remove_exclusions 填入对应主机。主机字段不用通配符，父域的排除包含其子域。'
        'targets 保留用户的 URL 协议、端口和路径。localhost 和裸 IPv6 可作为目标。'
    )
    try:
        response = create_llm('MAIN', temperature=0).invoke([
            SystemMessage(content=prompt), HumanMessage(content=json.dumps({'instruction': text,
                'current_scope': {key: current.get(key) for key in ('targets', 'scope_hosts', 'scope_roots', 'excluded_hosts', 'scope_expansion')}}, ensure_ascii=False))])
    except Exception as exc:
        message = scope_connection_error(exc)
        if current:
            message = message.replace('任务尚未启动', '本次范围变更未应用，原任务范围保留')
        raise ValueError(message) from exc
    raw = getattr(response, 'content', response)
    if isinstance(raw, list):
        raw = ''.join(block.get('text', '') for block in raw if isinstance(block, dict))
    raw = str(raw).strip()
    if raw.startswith('```'):
        raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw)
    try:
        intent = ScopeIntent.model_validate(json.loads(raw)).model_dump()
        intent['targets'] = parse_targets(intent['targets'])
        intent['excluded_hosts'] = list(dict.fromkeys(validate_target(value) for value in intent['excluded_hosts']))
        intent['remove_exclusions'] = list(dict.fromkeys(validate_target(value) for value in intent['remove_exclusions']))
    except (ValueError, TypeError) as exc:
        raise ValueError('未能解析任务范围，请明确描述域名、IP 或 URL 后重试') from exc
    anchors = mentioned_hosts(text) | set(current.get('scope_hosts', [])) | set(current.get('scope_roots', [])) | set(current.get('excluded_hosts', [])) | {target_host(value) for value in current.get('targets', [])}
    for value in intent['targets'] + intent['excluded_hosts'] + intent['remove_exclusions']:
        host = target_host(value)
        try:
            unicode_host = host.encode('ascii').decode('idna')
            if unicode_host != host and unicode_host.casefold() in text.casefold():
                anchors.add(host)
        except UnicodeError:
            pass
    # The interpreter can select explicit hosts or their PSL-bounded domain family;
    # it cannot grant an unrelated host invented by a model or target response.
    families = {domain_family(host) for host in anchors}
    for value in intent['targets'] + intent['excluded_hosts'] + intent['remove_exclusions']:
        host = target_host(value)
        if host not in anchors and host not in families:
            raise ValueError(f'范围解析包含指令中未指明的目标：{host}')
    return intent


def merge_scope(contract: dict, intent: dict) -> dict:
    result = dict(contract)
    previous_targets = [] if intent.get('replace_scope') else contract.get('targets', [contract.get('target')])
    targets = list(dict.fromkeys(previous_targets + intent.get('targets', [])))
    targets = parse_targets([value for value in targets if value])
    previous_hosts = [] if intent.get('replace_scope') else contract.get('scope_hosts', [])
    hosts = list(dict.fromkeys(previous_hosts + [target_host(value) for value in targets]))
    expansion = intent.get('expansion', 'inherit')
    if expansion == 'inherit':
        expansion = contract.get('scope_expansion', 'exact')
    roots = []
    if expansion == 'domain_family':
        for host in hosts:
            try:
                ipaddress.ip_address(host)
            except ValueError:
                parts = _suffix_parser()(host)
                if parts.domain or not parts.suffix:
                    roots.append(domain_family(host))
        roots = list(dict.fromkeys(roots))
    excluded = list(dict.fromkeys(contract.get('excluded_hosts', []) + intent.get('excluded_hosts', [])))
    # Explicitly adding a previously excluded host re-authorizes that host.
    added_hosts = {target_host(value) for value in intent.get('targets', [])}
    excluded = [host for host in excluded if (host not in added_hosts or host in intent.get('excluded_hosts', [])) and
                (host not in intent.get('remove_exclusions', []) or host in intent.get('excluded_hosts', []))]
    result.update(targets=targets, scope_hosts=hosts, scope_roots=roots, excluded_hosts=excluded,
                  scope_expansion=expansion, allow_subdomains=bool(roots), scope_policy='domain_family' if roots else 'exact_host',
                  scope_revision=int(contract.get('scope_revision', 0)) + 1)
    return result


def resolve_start_scope(target: str, targets, mode: str, instruction: str, inherited: dict | None = None) -> tuple[str, dict]:
    inherited = inherited or {}
    if mode not in {'language', 'targets'}:
        raise ValueError('无效的任务启动方式')
    seeds = parse_targets(targets if targets is not None else target or inherited.get('targets', []))
    if inherited:
        seeds = list(dict.fromkeys(inherited.get('targets', [inherited.get('target')]) + seeds))
    scope = {**inherited, 'targets': seeds, 'scope_hosts': list(inherited.get('scope_hosts', [])),
             'scope_expansion': inherited.get('scope_expansion', 'domain_family' if mode == 'language' else 'exact'), 'start_mode': mode}
    if mode == 'language' and not inherited:
        if not instruction.strip():
            raise ValueError('请输入自然语言任务描述')
        intent = interpret_instruction(instruction)
        scope = merge_scope(scope, intent)
    elif instruction.strip() and needs_scope_interpretation(instruction):
        intent = interpret_instruction(instruction, scope)
        if intent['changes_scope']:
            scope = merge_scope(scope, intent)
    scope = merge_scope(scope, {})
    if not scope['targets']:
        raise ValueError('任务描述中未找到明确目标，请补充域名、IP 或 URL')
    return inherited.get('target') or scope['targets'][0], scope
