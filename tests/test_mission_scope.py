"""User scope resolution and amendment rules; no provider or target traffic."""
import json
import socket
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from mission_contract import build_contract, in_scope
from mission_scope import domain_family, interpret_instruction, merge_scope, mentioned_hosts, parse_targets, resolve_start_scope, scope_connection_error


class MissionScopeTests(unittest.TestCase):
    def interpreter(self, output):
        return patch('agents.create_llm', return_value=SimpleNamespace(invoke=lambda messages: SimpleNamespace(content=json.dumps(output))))

    def test_multiline_targets_validate_every_line_and_keep_ports_and_paths(self):
        values = parse_targets('https://one.example.com/a\n\n192.0.2.1\nhttps://one.example.com:8443/b\n192.0.2.1')
        self.assertEqual(3, len(values))
        with self.assertRaises(ValueError):
            parse_targets('https://one.example.com\nfile://localhost/secret')
        with patch('mission_scope.interpret_instruction') as parser:
            primary, scope = resolve_start_scope('', values, 'targets', '')
        parser.assert_not_called()
        contract = build_contract(primary, 1, scope)
        self.assertTrue(in_scope('http://192.0.2.1:8000/', contract))
        self.assertTrue(in_scope('https://one.example.com/new', contract))
        self.assertFalse(in_scope('https://api.one.example.com/', contract))

    def test_language_mode_accepts_multiple_seeds_and_explores_domain_families(self):
        intent = {'targets': ['https://www.example.co.uk/', 'https://api.other.com/'],
                  'excluded_hosts': ['pay.example.co.uk'], 'expansion': 'domain_family', 'changes_scope': True}
        with self.interpreter(intent):
            primary, scope = resolve_start_scope('', None, 'language',
                '测试https://www.example.co.uk/和https://api.other.com/，探索关联子域；排除pay.example.co.uk')
        contract = build_contract(primary, 0, scope)
        self.assertEqual(2, len(contract['targets']))
        self.assertTrue(in_scope('https://shop.example.co.uk/', contract))
        self.assertTrue(in_scope('https://orders.other.com/', contract))
        self.assertFalse(in_scope('https://pay.example.co.uk/', contract))
        self.assertFalse(in_scope('https://x.pay.example.co.uk/', contract))
        self.assertFalse(in_scope('https://example.co.uk.attacker.com/', contract))
        self.assertFalse(in_scope('https://outside.co.uk/', contract))

    def test_shared_hosting_and_ip_addresses_do_not_expand_to_other_tenants(self):
        self.assertEqual('tenant.github.io', domain_family('www.tenant.github.io'))
        scope = merge_scope({'targets': ['https://tenant.github.io/', 'http://127.0.0.1/'], 'scope_expansion': 'domain_family'}, {})
        contract = build_contract(scope['targets'][0], 1, scope)
        self.assertTrue(in_scope('https://api.tenant.github.io/', contract))
        self.assertFalse(in_scope('https://other.github.io/', contract))
        self.assertFalse(in_scope('https://sub.127.0.0.1/', contract))
        public = merge_scope({'targets': ['co.uk'], 'scope_expansion': 'domain_family'}, {})
        self.assertEqual([], public['scope_roots'])

    def test_language_can_choose_exact_scope_and_model_cannot_invent_a_target(self):
        with self.interpreter({'targets': ['https://www.example.com/'], 'expansion': 'exact'}):
            primary, scope = resolve_start_scope('', None, 'language', '仅测试 https://www.example.com/，不扩展范围')
        self.assertFalse(in_scope('https://api.example.com/', build_contract(primary, 1, scope)))
        with self.interpreter({'targets': ['https://invented.com/']}), self.assertRaises(ValueError):
            interpret_instruction('测试 https://example.com/')
        with patch('agents.create_llm', return_value=SimpleNamespace(invoke=lambda messages: SimpleNamespace(content='bad output'))), self.assertRaises(ValueError):
            interpret_instruction('测试 https://example.com/')

    def test_user_can_extend_replace_exclude_and_reauthorize_scope(self):
        contract = build_contract('https://one.example.com/', 10)
        extended = merge_scope(contract, {'targets': ['https://two.example.net/'], 'expansion': 'domain_family'})
        self.assertTrue(in_scope('https://api.example.net/', extended))
        self.assertEqual(contract['budgets'], extended['budgets'])
        excluded = merge_scope(extended, {'excluded_hosts': ['example.net']})
        self.assertFalse(in_scope('https://api.example.net/', excluded))
        restored = merge_scope(excluded, {'remove_exclusions': ['example.net']})
        self.assertTrue(in_scope('https://api.example.net/', restored))
        narrowed = merge_scope(restored, {'targets': ['https://two.example.net/'], 'replace_scope': True, 'expansion': 'exact'})
        self.assertFalse(in_scope('https://one.example.com/', narrowed))
        self.assertFalse(in_scope('https://api.example.net/', narrowed))
        self.assertTrue(in_scope('https://two.example.net/', narrowed))

    def test_chinese_prose_does_not_hide_additional_domain_mentions(self):
        self.assertEqual({'www.example.com', 'api.example.net'}, mentioned_hosts('测试https://www.example.com/和api.example.net'))
        self.assertEqual({'::1'}, mentioned_hosts('追加本机 IPv6 目标 [::1]'))

    def test_provider_failure_reports_dns_instead_of_blame_model_configuration(self):
        connection = ConnectionError('secret-provider-payload')
        connection.__cause__ = socket.gaierror(11001, 'getaddrinfo failed')
        model = SimpleNamespace(invoke=lambda messages: (_ for _ in ()).throw(connection))
        with patch('agents.create_llm', return_value=model), self.assertRaises(ValueError) as error:
            resolve_start_scope('', None, 'language', '测试 https://example.com/')
        self.assertIn('DNS', str(error.exception))
        self.assertIn('任务尚未启动', str(error.exception))
        self.assertNotIn('secret-provider-payload', str(error.exception))

    def test_provider_error_categories_are_actionable_and_redact_payloads(self):
        for status, expected in ((401, 'API Key'), (403, 'API Key'), (429, '额度'), (404, '模型名称'), (503, '暂时异常')):
            error = RuntimeError('secret-key-and-instruction')
            error.status_code = status
            message = scope_connection_error(error)
            self.assertIn(expected, message)
            self.assertNotIn('secret-key-and-instruction', message)
        self.assertIn('超时', scope_connection_error(TimeoutError('secret')))
