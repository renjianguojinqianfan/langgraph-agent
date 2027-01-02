"""C1 (#156) deletion regression: the removed capability faces stay removed.

One assertion per seam the slice moved, so a leftover import, config key,
route or tier member fails mechanically instead of surviving as a ghost:

* the built-in tool face (knowledge base, Git, plugins, OpenAPI);
* the read-only / sub-agent tiers (no Git, no knowledge base);
* settings (`kb_*`, `git_*`, `openapi_*`, `aux_llm_*`; #67 reintroduces
  exactly one explicit `plugins_preset` field — see the contract note below);
* REST routes (`/kb*`, `/tasks/{id}/replan`) and the runtime knobs behind them
  (re-plan round, auxiliary model);
* plugin auto-discovery and OpenAPI generation helpers.
"""

from __future__ import annotations

import importlib.util
import inspect

from backend.api.routes import router
from backend.config import Settings
from backend.core.agent.nodes import AgentRuntime
from backend.core.agent.subagent import EXECUTE_TIER, EXPLORE_TIER, TOOL_TIERS
from backend.core.llm.client import MockLLMClient
from backend.core.tools import registry
from backend.tests.conftest import make_manager, make_settings

REMOVED_TOOL_NAMES = {"kb_query", "memory_search", "example_echo"}


def test_builtin_tool_face_has_no_removed_features(tmp_path):
    # The manager, not ``build_tools``: Git / plugin / OpenAPI tools used to be
    # appended there, so only this face can prove they no longer appear.
    tm = make_manager(make_settings(tmp_path), MockLLMClient(final_answer="ok"))
    names = {t.name for t in tm.tool_face}

    assert not names & REMOVED_TOOL_NAMES
    assert not [n for n in names if n.startswith("git_")]
    # The survivors of C1, still mounted; C3 replaced code_exec/http_request
    # with shell.
    assert {
        "read",
        "write",
        "edit",
        "ls",
        "glob",
        "grep",
        "load_skill",
        "web_search",
        "spawn_subagent",
        "shell",
    } <= names
    assert not {"code_exec", "http_request"} & names


def test_plugin_and_openapi_discovery_helpers_are_gone():
    assert not hasattr(registry, "discover_plugins")
    assert not hasattr(registry, "make_openapi_tool")
    assert importlib.util.find_spec("backend.plugins") is None


def test_settings_have_no_removed_prefixes():
    # #67 P4-1 / ADR 0012 deliberately reintroduces exactly ONE global
    # capability-preset field. The retired plugin-system prefixes stay gone;
    # the exact-set assertion below keeps this from silently widening into a
    # new plugins_* namespace (contract old->new->why in the P4-1 PR body).
    removed_prefixes = ("kb_", "git_", "openapi_", "aux_llm_")
    leftovers = [
        name for name in Settings.model_fields if name.startswith(removed_prefixes)
    ]
    assert leftovers == []
    assert {name for name in Settings.model_fields if name.startswith("plugins_")} == {
        "plugins_preset"
    }
    for derived in ("plugins_path", "kb_path", "git_repo_path"):
        assert not hasattr(Settings, derived)


def test_routes_have_no_kb_or_replan_endpoints():
    paths = {getattr(route, "path", "") for route in router.routes}
    assert not [p for p in paths if "/kb" in p]
    assert not [p for p in paths if p.endswith("/replan")]


def test_task_manager_has_no_removed_wiring(tmp_path):
    from backend.services.task_manager import TaskManager

    assert not hasattr(TaskManager, "_load_git_tools")
    assert not hasattr(TaskManager, "_load_openapi_tools")
    assert not hasattr(TaskManager, "replan")

    tm = make_manager(make_settings(tmp_path), MockLLMClient(final_answer="ok"))
    assert not hasattr(tm, "_kb")
    assert not hasattr(tm, "_aux_llm")


def test_tiers_are_the_narrowed_name_sets():
    explore = set(TOOL_TIERS[EXPLORE_TIER])
    assert explore == {"read", "ls", "glob", "grep", "load_skill", "web_search"}
    assert set(TOOL_TIERS[EXECUTE_TIER]) == explore | {"write", "edit"}


def test_runtime_has_no_aux_or_replan_knobs():
    params = inspect.signature(AgentRuntime.__init__).parameters
    assert "aux_llm" not in params
    assert "replan" not in params


def test_replan_prompt_anchors_are_gone():
    from backend.core.agent import prompts

    for name in ("REPLAN_ANCHOR", "REPLAN_RETRY", "REPLAN_USER_ANCHOR"):
        assert not hasattr(prompts, name)
