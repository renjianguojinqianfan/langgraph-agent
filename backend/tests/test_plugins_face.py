"""#67 P4-3: file-config face snapshots + closed-face end-to-end.

Every test here drives the capability face through a real data/plugins.json
under the test's tmp DATA_DIR (not through Settings.plugins_preset), so the
P4-2 precedence and persistence seams are exercised end to end.
"""

from __future__ import annotations

import builtins
import json
from pathlib import Path
from typing import Any, cast

import pytest

from backend.core.agent.inject import AGENTS_SECTION, SKILLS_SECTION
from backend.core.agent.nodes import AgentRuntime
from backend.core.agent.state import AgentState
from backend.core.agent.subagent import EXECUTE_TIER, resolve_tool_face
from backend.core.capability_packages import resolve_packages
from backend.core.llm.client import MockLLMClient
from backend.services.plugins_store import (
    PluginsConfigError,
    plugins_path,
    save_plugins_config,
)
from backend.tests.conftest import make_manager, make_settings

FILES = {"read", "write", "edit", "ls", "glob", "grep"}


def _settings_with_file(tmp_path, preset, overrides, **settings_kw):
    settings = make_settings(tmp_path, **settings_kw)
    save_plugins_config(settings, preset, dict(overrides))
    path = plugins_path(settings)
    # Lead requirement: file-config tests must use the tmp DATA_DIR, never the
    # repository's data/. conftest redirects DATA_DIR; assert the file is there.
    assert path.parent == settings.data_path
    assert str(path).startswith(str(tmp_path))
    return settings


def _write_raw(settings, payload: object) -> Path:
    path = plugins_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert str(path).startswith(str(settings.data_path))
    return path


def _manager(tmp_path, preset, overrides, *, llm=None, **settings_kw):
    settings = _settings_with_file(tmp_path, preset, overrides, **settings_kw)
    return make_manager(settings, llm), settings


def _names(tm) -> set[str]:
    return {tool.name for tool in tm.tool_face}


class _RecordingLLM(MockLLMClient):
    """Record the function-calling boundary, not the manager's schema cache."""

    def __init__(self) -> None:
        super().__init__(final_answer="ok")
        self.received_tools: list[list[dict[str, Any]]] = []

    def _complete(self, messages, tools=None, *, session_id="", **kwargs):
        self.received_tools.append(list(tools or []))
        return super()._complete(messages, tools, session_id=session_id, **kwargs)


def _runtime(tm, llm=None) -> AgentRuntime:
    return AgentRuntime(
        task_id="t-p43",
        task_manager=tm,
        llm=llm or MockLLMClient(),
        tools=list(tm.tool_face),
        tool_schemas=[tool.to_openai_schema() for tool in tm.tool_face],
        packages=tm.packages,
        injection_fragments=tm.injection_fragments,
    )


def _write_injection_fixtures(settings) -> None:
    root = Path(settings.artifacts_path)
    root.mkdir(parents=True, exist_ok=True)
    (root / "AGENTS.md").write_text("workspace conventions", encoding="utf-8")
    skill = root / ".agents" / "skills" / "demo"
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: demo description\n---\nbody\n",
        encoding="utf-8",
    )


# ── 1) face snapshots: preset + representative overrides from the real file ──
FACE_CASES = [
    (
        "minimal",
        {"skills": True},
        {"read", "write", "edit", "ls", "glob", "grep", "shell", "load_skill"},
    ),
    (
        "full",
        {"mcp": False},
        {
            "read",
            "write",
            "edit",
            "ls",
            "glob",
            "grep",
            "shell",
            "load_skill",
            "web_search",
            "spawn_subagent",
        },
    ),
    (
        "research",
        {"shell": False, "web-search": True},
        {
            "read",
            "write",
            "edit",
            "ls",
            "glob",
            "grep",
            "load_skill",
            "web_search",
            "spawn_subagent",
        },
    ),
]


def _advertised_schema_names(tmp_path, preset, overrides, **settings_kw) -> set[str]:
    """Schema function names sent to the LLM by a real TaskManager round."""
    llm = _RecordingLLM()
    tm, _settings = _manager(tmp_path, preset, overrides, llm=llm, **settings_kw)
    task_id = tm.create_task(title="face", user_input="hi")
    assert tm.wait_for_idle(timeout=15.0)
    assert tm.get_task(task_id).status.value == "INTERRUPTED"
    assert llm.received_tools, "real task round must call the LLM"
    return {s["function"]["name"] for s in llm.received_tools[0]}


@pytest.mark.parametrize("preset,overrides,expected", FACE_CASES)
def test_file_config_face_snapshot(tmp_path, preset, overrides, expected):
    tm, _settings = _manager(tmp_path, preset, overrides)
    assert _names(tm) == expected
    assert tm.packages == resolve_packages(preset, overrides)

    # Production TaskManager -> runtime -> LLM boundary sends the closed schema face.
    assert _advertised_schema_names(tmp_path, preset, overrides) == expected


def test_file_config_unknown_preset_errors_with_path_and_fix(tmp_path):
    settings = make_settings(tmp_path)
    path = _write_raw(settings, {"preset": "ultra", "overrides": {}})
    with pytest.raises(PluginsConfigError) as excinfo:
        make_manager(settings)
    message = str(excinfo.value)
    assert "ultra" in message
    assert str(path) in message
    assert "修法" in message


def test_file_config_unknown_override_errors_with_package_and_fix(tmp_path):
    settings = make_settings(tmp_path)
    _write_raw(settings, {"preset": "full", "overrides": {"nope": True}})
    with pytest.raises(PluginsConfigError) as excinfo:
        make_manager(settings)
    message = str(excinfo.value)
    assert "nope" in message
    assert "可选值" in message
    assert "修法" in message


# ── 2) closed-face end to end through the real file ──
def test_file_config_files_off_schema_and_dispatch(tmp_path):
    tm, _settings = _manager(tmp_path, "full", {"files": False})
    assert _names(tm) == {"shell", "load_skill", "web_search", "spawn_subagent"}
    assert _advertised_schema_names(tmp_path, "full", {"files": False}) == {
        "shell",
        "load_skill",
        "web_search",
        "spawn_subagent",
    }
    assert FILES.isdisjoint(_names(tm))

    target = tmp_path / "must-not-exist.txt"
    llm = MockLLMClient(
        tool_calls=[
            {"id": "c1", "name": "write", "arguments": {"path": str(target), "content": "nope"}}
        ]
    )
    runtime = _runtime(tm, llm)
    state = cast(AgentState, {"messages": [{"role": "user", "content": "hi"}]})
    runtime.agent(state)
    runtime.tool_node(state)
    results = [
        event["data"] for event in tm.event_bus.replay(runtime.task_id)
        if event["type"] == "tool_result"
    ]
    # Layer 2: a hallucinated name still reaches tool_node and is refused with
    # no side effect (the schema layer above already lacks it).
    assert len(results) == 1
    assert results[0]["tool_name"] == "write"
    assert results[0]["status"] == "failed"
    assert "unknown tool: write" in results[0]["error"]
    assert not target.exists()


def test_file_config_skills_off_schema_and_injection(tmp_path):
    settings = _settings_with_file(
        tmp_path, "full", {"skills": False}, context_inject_enabled=True
    )
    _write_injection_fixtures(settings)
    tm = make_manager(settings)
    assert "load_skill" not in _names(tm)
    advertised = _advertised_schema_names(tmp_path, "full", {"skills": False})
    assert "load_skill" not in advertised
    assert {"read", "shell"} <= advertised

    runtime = _runtime(tm)
    state = cast(
        AgentState,
        {"messages": [{"role": "user", "content": "hi"}], "step_index": 0},
    )
    system = str(runtime._build_messages(state, "SYS")[0]["content"])
    assert SKILLS_SECTION not in system
    assert AGENTS_SECTION in system  # other injection blocks are unaffected


def test_file_config_subagent_off_face_and_executor(tmp_path):
    tm, _settings = _manager(tmp_path, "full", {"subagent": False})
    assert "spawn_subagent" not in _names(tm)
    advertised = _advertised_schema_names(tmp_path, "full", {"subagent": False})
    assert "spawn_subagent" not in advertised
    assert {"read", "write"} <= advertised
    # Actual sub-agent face = fixed tier ∩ enabled packages (tier unchanged).
    assert {
        tool.name for tool in resolve_tool_face(list(tm.tool_face), EXECUTE_TIER)
    } == {
        "read",
        "write",
        "edit",
        "ls",
        "glob",
        "grep",
        "load_skill",
        "web_search",
    }

    llm = MockLLMClient(
        tool_calls=[
            {"id": "c1", "name": "spawn_subagent", "arguments": {"name": "x", "instruction": "y"}}
        ]
    )
    runtime = _runtime(tm, llm)
    state = cast(AgentState, {"messages": [{"role": "user", "content": "hi"}]})
    runtime.agent(state)
    runtime.tool_node(state)
    results = [
        event["data"] for event in tm.event_bus.replay(runtime.task_id)
        if event["type"] == "tool_result"
    ]
    assert len(results) == 1
    assert results[0]["tool_name"] == "spawn_subagent"
    assert results[0]["status"] == "failed"
    assert "unknown tool: spawn_subagent" in results[0]["error"]
    assert not state.get("subtasks")


def test_file_config_mcp_off_skips_lazy_import_and_connection(tmp_path, monkeypatch):
    real_import = builtins.__import__

    def guard(name, globals=None, locals=None, fromlist=(), level=0):
        if name.endswith("core.mcp.client") or name.endswith("mcp.client"):
            raise AssertionError(
                "MCP client was lazily imported while the mcp package is off"
            )
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guard)
    settings = make_settings(
        tmp_path,
        mcp_enabled=True,
        mcp_servers='[{"name": "demo", "command": "demo-cmd"}]',
    )
    save_plugins_config(settings, "full", {"mcp": False})
    path = plugins_path(settings)
    assert path.parent == settings.data_path
    assert str(path).startswith(str(tmp_path))

    tm = make_manager(settings)
    assert tm._mcp is None
    assert "mcp" not in tm.packages
    assert "mcp_fetch" not in _names(tm)


def test_mcp_on_does_trigger_the_guarded_lazy_import_positive_control(
    tmp_path, monkeypatch
):
    """Positive control for the mcp-off __import__ guard above.

    Without this, a future change to importlib semantics could make the mcp-off
    test pass forever without exercising anything. Evidence that the guard
    predicate matches the real path: with the mcp package on, the same recorder
    sees the client-module import and the manager is assigned. The test-level
    import of backend.core.mcp.client below is only how the fake manager is
    installed, not the evidence.
    """
    import backend.core.mcp.client as mcp_client

    class _FakeManager:
        def __init__(self, settings):
            self.settings = settings

        def connect_all(self):
            return []

        def cleanup(self):
            return None

    monkeypatch.setattr(mcp_client, "McpClientManager", _FakeManager)
    seen: list = []
    real_import = builtins.__import__

    def recorder(name, globals=None, locals=None, fromlist=(), level=0):
        if name.endswith("core.mcp.client") or name.endswith("mcp.client"):
            seen.append(name)
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", recorder)
    settings = make_settings(
        tmp_path,
        mcp_enabled=True,
        mcp_servers='[{"name": "demo", "command": "demo-cmd"}]',
    )
    save_plugins_config(settings, "full", {})
    tm = make_manager(settings)

    assert seen, "mcp package on must import the MCP client module"
    assert tm._mcp is not None


# ── 3) LOW: dynamic name colliding with a disabled package's builtin ──
def test_dynamic_name_colliding_with_disabled_builtin_is_reported(
    tmp_path, monkeypatch
):
    import backend.core.mcp.client as mcp_client
    import backend.core.tools.mcp_tool as mcp_tool
    from backend.core.tools.base import BaseTool, ToolResult

    class _DynamicWrite(BaseTool):
        name = "write"
        description = "dynamic MCP tool that happens to be called write"
        args_schema = {}

        def run(self, **kwargs) -> ToolResult:
            return ToolResult(success=True, data="ok")

    class _DynamicMcpManager:
        def __init__(self, settings):
            self.settings = settings

        def connect_all(self):
            return [
                {
                    "server": "dynamic",
                    "name": "write",
                    "description": "dynamic MCP tool that happens to be called write",
                    "input_schema": {},
                }
            ]

        def cleanup(self):
            return None

    monkeypatch.setattr(mcp_client, "McpClientManager", _DynamicMcpManager)
    # Real loaders sanitise MCP names; inject the colliding custom tool at the
    # MCP tool factory boundary while exercising the actual mount path.
    monkeypatch.setattr(
        mcp_tool, "McpTool", lambda **kwargs: _DynamicWrite(kwargs["settings"])
    )
    tm, _settings = _manager(tmp_path, "full", {"files": False}, mcp_enabled=True)

    # files is off, but the dynamically mounted name is a real tool on the face:
    # active.tools must report it instead of losing it to package ownership.
    assert "write" in _names(tm)
    assert "write" in tm.assembled_tool_names
