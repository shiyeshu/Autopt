"""Actual LangGraph routing with deterministic nodes; no model or network calls."""
import importlib
import sys
import types
import unittest
from unittest.mock import patch


class EngineRouteTests(unittest.TestCase):
    def test_legacy_graph_routes_real_nodes_without_network(self):
        from langchain_core.messages import AIMessage
        fake = types.ModuleType("agents")
        calls = []
        for role in ("strategist", "deputy", "operator", "script_engine", "executor", "inspector", "html_reporter"):
            def node(state, name=role):
                calls.append(name)
                if name == "deputy":
                    return {"deputy_verdict": "agree"}
                if name == "operator":
                    return {"operator_command": '{"action":"cmd","cmd":"fixture"}'}
                return {"progress_summary": name}
            setattr(fake, role + "_node", node)
        with patch.dict(sys.modules, {"agents": fake}):
            spec = importlib.util.spec_from_file_location("fixture_graph", "graph.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.create_assault_graph().invoke({"target": "fixture://target"})
            self.assertEqual(["strategist", "deputy", "operator", "executor", "inspector"], calls)
            calls.clear()
            report = module.create_reporting_graph().invoke({"target": "fixture://target", "findings": [{"finding_id": "f"}], "evidence_events": [{"event_id": "e"}]})
            self.assertEqual([{"finding_id": "f"}], report["findings"])
            self.assertEqual([{"event_id": "e"}], report["evidence_events"])
