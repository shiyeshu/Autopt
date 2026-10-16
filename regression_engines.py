"""Offline integration adapters using production graphs, nodes and tool loops.

Only model responses and the execution backend are substituted. No shell or
target network request is executed. These adapters are for a standalone
regression process: they temporarily replace module globals and are not safe
to run inside the live application.
"""
from __future__ import annotations

import json
import tempfile
import threading
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from regression_fixtures import RegressionFixture


def _run(fixture: RegressionFixture, engine: str) -> dict:
    import agents
    import database as db
    import task_logging
    import tools.custom_tools as custom
    from agent_manager import agent_manager
    from langchain_core.messages import AIMessageChunk, ToolMessage
    from langchain_core.tools import tool
    from continuous_agent import run_main_unit
    from continuous_runtime import ContinuousRuntime
    from execution_gateway import LiveExecutionGateway
    from graph import create_assault_graph
    from tool_cache import tool_cache

    gateway = fixture.gateway()
    # Commands are opaque fixture keys, never executable shell text.
    commands = {f"fixture-probe-{i}": inv for i, inv in enumerate(fixture.allowed_invocations)}
    observed = []
    model_calls = []

    @tool
    def execute(cmd: str) -> str:
        """Execute an exact-match offline fixture command."""
        if cmd not in commands:
            raise ValueError("unknown offline fixture command")
        result = gateway.run(commands[cmd])
        observed.append(result)
        task_logging.record_execution_result(
            cmd, result.status, result.exit_code, result.stdout, result.stderr,
            timed_out=result.timed_out, cancelled=result.cancelled,
        )
        return json.dumps({"status": result.status, "stdout": result.stdout, "stderr": result.stderr})

    execute.name = "execution_tool"

    class Model:
        def __init__(self, role):
            self.role = role

        def bind_tools(self, tools):
            return self

        def stream(self, messages):
            model_calls.append(self.role)
            role = self.role
            if role == "MAIN":
                outputs = [m for m in messages if isinstance(m, ToolMessage)]
                if len(outputs) < len(commands):
                    yield AIMessageChunk(content="", tool_calls=[{
                        "id": f"call_{len(outputs)}", "name": "execution_tool",
                        "args": {"cmd": list(commands)[len(outputs)]},
                    }])
                    return
                evidence = [json.loads(m.content)["event_id"] for m in outputs]
                yield AIMessageChunk(content=json.dumps({
                    "decision": "report", "reason": "offline observations collected",
                    "findings": [], "hypothesis_updates": [{
                        "id": "fixture", "claim": "fixture outcome", "status": "uncertain",
                        "evidence_ids": evidence, "reason": "deterministic integration check",
                    }],
                }))
                return
            if role == "STRATEGIST":
                text = "Collect the configured offline observation."
            elif role == "DEPUTY":
                text = "VERDICT: AGREE"
            elif role == "OPERATOR":
                text = json.dumps({"action": "cmd", "command": list(commands)[len(observed)]})
            elif role == "INSPECTOR":
                text = json.dumps({"statuses": [r.status for r in observed]})
            else:
                raise ValueError(f"unexpected model role: {role}")
            yield AIMessageChunk(content=text)

    with tempfile.TemporaryDirectory(prefix="autopt-comparison-") as tmp, ExitStack() as stack:
        stack.enter_context(patch.object(db, "DB_PATH", Path(tmp) / "test.db"))
        db.init_db()
        task_id = db.create_task(None, fixture.name, fixture.target)
        task_logging.set_task_context(task_id=task_id, work_dir=tmp,
                                      ui_path=str(Path(tmp) / "ui.log"), core_path=str(Path(tmp) / "core.log"))
        stack.callback(task_logging.set_task_context)
        stack.enter_context(patch.object(agents, "create_llm", lambda role, **kw: Model(role)))
        stack.enter_context(patch.object(agents, "build_context_injections", return_value=""))
        stack.enter_context(patch.object(agents, "read_mission_log", return_value=""))
        stack.enter_context(patch.object(agents, "write_ui_log"))
        stack.enter_context(patch.object(agents, "write_core_log"))
        stack.enter_context(patch.object(agents, "CURRENT_TARGET", fixture.target))
        stack.enter_context(patch.object(agents, "CURRENT_HISTORY", ""))
        stack.enter_context(patch.object(agents, "execution_tool", execute))
        stack.enter_context(patch.object(custom, "execution_tool", execute))
        stack.enter_context(patch.object(agent_manager, "get_tools_for", return_value=[]))
        stack.enter_context(patch.object(tool_cache, "record_call"))
        stack.enter_context(patch.object(tool_cache, "increment_usage"))
        stack.enter_context(patch.object(tool_cache, "build_tool_hint", return_value=""))
        stack.enter_context(patch.object(agents, "mission_control", type("Control", (), {"stopped": False})()))
        if engine == "legacy":
            graph = create_assault_graph()
            for index in range(len(commands)):
                graph.invoke({"target": fixture.target, "user_requirements": "offline fixture only",
                              "current_round": index + 1, "total_rounds": len(commands)})
        else:
            runtime = ContinuousRuntime(task_id, LiveExecutionGateway(
                lambda cmd: execute.invoke({"cmd": cmd})), stop_event=threading.Event())
            state = run_main_unit(fixture.target, "offline fixture only", "", 1, 1, runtime=runtime)
            if state["main_decision"].get("decision") != "report":
                raise AssertionError("continuous agent did not commit its decision")
        events = db.list_mission_events(task_id)
        actions = db.list_actions(task_id)
        report = {
            "fixture": fixture.name, "target": fixture.target,
            "statuses": [r.status for r in observed],
            "target_requests": gateway.target_requests,
            "adaptation_requests": gateway.adaptation_requests,
            "expected_finding_status": fixture.expected_finding_status,
            "passed": len(observed) == len(commands) and all(
                r.status == fixture.expected_status for r in observed),
            "model_calls": len(model_calls), "roles": model_calls,
            "evidence_events": len(events), "actions": len(actions),
            "decision_events": sum(e["kind"] == "decision" for e in events),
        }
    return report


def legacy(fixture: RegressionFixture) -> dict:
    return _run(fixture, "legacy")


def continuous(fixture: RegressionFixture) -> dict:
    return _run(fixture, "continuous")
