"""S5 (#139 / ADR 0008): one loop, plan/build modes, parking and continuation.

Pins the acceptance criteria at the seams the slice actually moved:

* switching the mode switches the tool face (plan = the declared ``explore``
  tier, build = everything mounted) — and the dispatch guard, not just the
  advertised schemas;
* a round with no tool call parks the task (there is no COMPLETED);
* a parked task continues from the same conversation, checkpoints included;
* the step budget is per round, so a long conversation cannot brick itself;
* the plan is editable while parked, and the edit lands in the next round.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, cast

import pytest
from fastapi.testclient import TestClient

from backend.api.schemas import ChatTurn, Task, TaskMode, TaskStatus
from backend.core.agent.nodes import AgentRuntime
from backend.core.agent.state import AgentState, initial_agent_state
from backend.core.agent.subagent import EXPLORE_TIER, tier_face_names
from backend.core.llm.client import LLMResponse, MockLLMClient
from backend.core.runtime_context import normalize_workspace
from backend.core.tools.registry import build_tools
from backend.main import app
from backend.services.event_bus import EventBus
from backend.services.persistence import Persistence, UnsupportedTasksFileError
from backend.tests.conftest import make_agent_host, make_manager, make_settings


# ── helpers ──────────────────────────────────────────────────────────────────
class _RecordingLLM(MockLLMClient):
    """Scripted mock that records the tool face offered on every call."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.offered: List[List[str]] = []
        self.systems: List[str] = []

    def complete(self, messages, tools=None, **kwargs):
        self.offered.append(sorted(t["function"]["name"] for t in (tools or [])))
        self.systems.append(str((messages or [{}])[0].get("content") or ""))
        return super().complete(messages, tools, **kwargs)


def _runtime(settings, llm, tools) -> AgentRuntime:
    return AgentRuntime(
        "t1",
        make_agent_host(settings),
        llm=llm,
        tools=tools,
        tool_schemas=[t.to_openai_schema() for t in tools],
    )


def _state(**kw: Any) -> AgentState:
    base: Dict[str, Any] = {
        "task_id": "t1",
        "mode": "build",
        "messages": [{"role": "user", "content": "do the thing"}],
        "plan_text": "",
        "plan_version": 0,
        "plan_hash": "",
        "steps": [],
        "status": "RUNNING",
        "stop_requested": False,
        "round_no": 1,
        "step_index": 0,
        "round_steps": 0,
        "final_answer": "",
        "skill_injections": [],
        "error": "",
        "_last_action": "",
        "_current_tool_calls": [],
        "subtasks": [],
    }
    base.update(kw)
    # Partial/extra keys by design: these tests drive one or two nodes.
    return cast(AgentState, base)


def _wait_parked(tm, task_id: str, timeout: float = 15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        task = tm.get_task(task_id)
        if task and task.status in (TaskStatus.INTERRUPTED, TaskStatus.FAILED):
            return task
        time.sleep(0.05)
    return tm.get_task(task_id)


class _LoopingLLM(MockLLMClient):
    """Always asks for another write; only the step budget can stop it."""

    def __init__(self) -> None:
        super().__init__(plan=["p"], final_answer="never reached")
        self.calls = 0

    def complete(self, messages, tools=None, **kwargs):
        self.calls += 1
        return LLMResponse(
            content="",
            tool_calls=[
                {
                    "id": f"c{self.calls}",
                    "name": "write",
                    "arguments": {"path": f"loop_{self.calls}.txt", "content": "x"},
                }
            ],
        )


# ── mode -> tool face ───────────────────────────────────────────────────────
def test_initial_agent_state_pins_the_round_contract() -> None:
    """Both admission paths start from the same 18 channels and defaults."""
    state = initial_agent_state(task_id="t1", user_input="do the thing")

    assert set(state) == {
        "task_id",
        "mode",
        "messages",
        "plan_text",
        "plan_version",
        "plan_hash",
        "steps",
        "status",
        "stop_requested",
        "round_no",
        "step_index",
        "round_steps",
        "final_answer",
        "skill_injections",
        "error",
        "_last_action",
        "_current_tool_calls",
        "subtasks",
    }
    assert state == _state()

    overridden = initial_agent_state(
        task_id="t2",
        user_input="plan it",
        mode="plan",
        round_no=3,
        plan_text="# Plan",
        plan_version=2,
        plan_hash="abc",
    )
    assert overridden["mode"] == "plan"
    assert overridden["round_no"] == 3
    assert overridden["plan_text"] == "# Plan"
    assert overridden["plan_version"] == 2
    assert overridden["plan_hash"] == "abc"


def test_an_empty_face_follows_the_mode_not_the_tool_count(tmp_path: Path) -> None:
    """#330: an empty face is legal in both modes and must not flip the mode.

    The mock used to read "no tools" as "planner", so a build round with a
    disabled face returned a plan block. The mode is what decides.
    """
    settings = make_settings(tmp_path)
    plan_rt = _runtime(settings, MockLLMClient(plan=["step"]), [])
    plan_state = _state(mode="plan")
    plan_rt.agent(plan_state)
    assert "step" in plan_state["plan_text"]

    build_rt = _runtime(
        settings, MockLLMClient(plan=["step"], final_answer="built"), []
    )
    build_state = _state(mode="build")
    build_rt.agent(build_state)
    assert build_state["final_answer"] == "built"


def test_plan_mode_advertises_only_the_explore_tier(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    tools = build_tools(settings)
    mock = _RecordingLLM(final_answer="done")
    rt = _runtime(settings, mock, tools)

    rt.agent(_state(mode="plan"))
    expected = tier_face_names([t.name for t in tools], EXPLORE_TIER)
    assert mock.offered[-1] == sorted(expected)
    assert "write" not in mock.offered[-1]
    assert "shell" not in mock.offered[-1]  # C3: shell access stays out of plan mode
    assert "spawn_subagent" not in mock.offered[-1]

    rt.agent(_state(mode="build"))
    assert "write" in mock.offered[-1]
    assert set(mock.offered[-1]) == {t.name for t in tools}


def test_plan_mode_refuses_to_dispatch_a_tool_outside_its_face(tmp_path: Path) -> None:
    """The face is enforced at dispatch, not only advertised in the schema list."""
    settings = make_settings(tmp_path)
    tools = build_tools(settings)
    rt = _runtime(settings, MockLLMClient(final_answer="done"), tools)
    state = _state(
        mode="plan",
        steps=[{"index": 1, "thought": "", "status": "running", "tool_calls": []}],
        _current_tool_calls=[
            {
                "id": "c1",
                "tool_name": "write",
                "input": {"path": "should_not_exist.txt", "content": "x"},
                "output": None,
                "status": "pending",
                "error": "",
            }
        ],
    )

    rt.tool_node(state)

    rec = state["_current_tool_calls"][0]
    assert rec["status"] == "failed"
    assert "not available in plan mode" in rec["error"]
    assert not (Path(settings.artifacts_path) / "should_not_exist.txt").exists()


def test_plan_mode_refuses_the_shell_tool(tmp_path: Path) -> None:
    """ADR 0013: the command tool cannot be used to bypass the read-only face."""
    settings = make_settings(tmp_path)
    tools = build_tools(settings)
    rt = _runtime(settings, MockLLMClient(final_answer="done"), tools)
    state = _state(
        mode="plan",
        steps=[{"index": 1, "thought": "", "status": "running", "tool_calls": []}],
        _current_tool_calls=[
            {
                "id": "c1",
                "tool_name": "shell",
                "input": {"command": "echo x > escaped.txt"},
                "output": None,
                "status": "pending",
                "error": "",
            }
        ],
    )

    rt.tool_node(state)

    rec = state["_current_tool_calls"][0]
    assert rec["status"] == "failed"
    assert "not available in plan mode" in rec["error"]
    assert "shell" in rec["error"]
    assert not (Path(settings.artifacts_path) / "escaped.txt").exists()


# ── a round ends = no tool call; the task can continue ──────────────────────
def test_a_new_task_is_persisted_with_the_full_current_contract(
    tmp_path: Path,
) -> None:
    """ADR 0013 decision 1: a new record writes every current field at once —
    no later backfill fills in the workspace or the conversation ledger."""
    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient(final_answer="answer one"))

    task_id = tm.create_task(title="chat", user_input="hello")
    created = tm.get_task(task_id)
    assert created is not None
    assert created.workspace == normalize_workspace(settings.artifacts_path)
    assert created.model
    assert created.mode == TaskMode.BUILD
    assert created.conversation == [ChatTurn(role="user", content="hello")]

    parked = _wait_parked(tm, task_id)
    assert [s.round for s in parked.steps] == [1]
    raw = json.loads((settings.data_path / "tasks.json").read_text(encoding="utf-8"))[0]
    assert raw["workspace"] == created.workspace
    assert raw["conversation"] == [
        {"role": "user", "content": "hello", "stop_reason": "round_end", "skills": []},
        {"role": "assistant", "content": "answer one", "stop_reason": "round_end", "skills": []},
    ]
    assert all(step["round"] == 1 for step in raw["steps"])


def test_a_round_without_tool_calls_parks_and_the_next_message_continues(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient(final_answer="answer one"))

    task_id = tm.create_task(title="chat", user_input="hello")
    first = _wait_parked(tm, task_id)
    assert first.status == TaskStatus.INTERRUPTED
    assert [t.role for t in first.conversation] == ["user", "assistant"]
    assert first.final_answer == "answer one"

    claimed = tm.send_message(task_id, "and one more thing")
    assert claimed["status"] == "RUNNING"
    # The user's turn is visible immediately, before the round finishes.
    assert claimed["task"]["conversation"][-1] == {
        "role": "user",
        "content": "and one more thing",
        "stop_reason": "",
        "skills": [],
    }

    second = _wait_parked(tm, task_id)
    assert second.status == TaskStatus.INTERRUPTED
    assert [t.role for t in second.conversation] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    # Two rounds: cumulative step indices, not a reset record.
    assert [s.index for s in second.steps] == [1, 2]
    # #265: each step records the round it belongs to, so the UI never has to
    # guess that the last round owns the whole task's steps.
    assert [s.round for s in second.steps] == [1, 2]
    step_starts = [
        e["data"] for e in tm.event_bus.replay(task_id) if e["type"] == "step_start"
    ]
    assert [data["round"] for data in step_starts] == [1, 2]
    events = [e["type"] for e in tm.event_bus.replay(task_id)]
    assert events.count("task_resumed") == 1
    assert events.count("task_interrupted") == 2  # one per parked round


def test_compression_does_not_shrink_the_round_ledger(tmp_path: Path) -> None:
    """#265: early rounds survive compression, so round numbers stay unique.

    ``final["messages"]`` is the compressed list once the budget is exceeded;
    rebuilding ``Task.conversation`` from it dropped the first round, and the
    next round number (counted from user turns) then collided with the old one.
    """
    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient())
    task = Task(
        id="t-compressed",
        title="compressed",
        user_input="first question",
        workspace=str(tmp_path),
        status=TaskStatus.RUNNING,
        conversation=[
            ChatTurn(role="user", content="first question"),
            ChatTurn(role="assistant", content="answer one"),
            ChatTurn(role="user", content="second question"),
        ],
    )

    tm._finalize_terminal(
        task,
        {
            "status": "INTERRUPTED",
            "steps": [],
            # What compression leaves behind: the first round is gone.
            "messages": [
                {"role": "user", "content": "second question"},
                {"role": "assistant", "content": "answer two"},
            ],
            "final_answer": "answer two",
        },
    )

    assert [t.content for t in task.conversation] == [
        "first question",
        "answer one",
        "second question",
        "answer two",
    ]
    task.conversation.append(ChatTurn(role="user", content="third question"))
    assert tm._round_number(task) == 3


def test_a_record_without_a_user_turn_still_starts_at_round_one(
    tmp_path: Path,
) -> None:
    """A hand-edited current-format record must not stamp round 0.

    ``Task`` requires a non-empty ledger but not a user-first one. Step rows
    demand a 1-based round on load, so returning 0 here would write records
    this process itself could not read back.
    """
    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient())
    task = Task(
        id="orphan",
        workspace=str(settings.artifacts_path),
        conversation=[ChatTurn(role="assistant", content="only a stray answer")],
    )

    assert tm._round_number(task) == 1


def test_plan_rounds_append_their_notes_instead_of_overwriting(
    tmp_path: Path,
) -> None:
    """#265 review: a new plan note is round N's answer, not a replacement.

    ``_drop_plan_notes`` keeps one note on the message face, so rebuilding the
    ledger from ``final["messages"]`` moved round 2's answer under round 1's
    question. The ledger must read [u1, note1, u2, note2].
    """
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient(plan=["first step"]))
    task_id = tm.create_task(
        "plan", "make a plan", mode="plan", workspace=str(settings.artifacts_path)
    )
    first = _wait_parked(tm, task_id)
    assert [t.content for t in first.conversation] == [
        "make a plan",
        "计划已更新到第 1 版。",
    ]

    tm.send_message(task_id, "refine it")
    second = _wait_parked(tm, task_id)
    assert [t.content for t in second.conversation] == [
        "make a plan",
        "计划已更新到第 1 版。",
        "refine it",
        "计划已更新到第 2 版。",
    ]
    assert [s.round for s in second.steps] == [1, 2]
    assert tm._round_number(second) == 2


def test_a_round_without_a_new_note_keeps_earlier_notes(tmp_path: Path) -> None:
    """#265 review: only adopt what this round added; never drop settled answers.

    Plan mode may answer with a clarifying question (no plan written), so the
    rebuilt messages carry no note at all. Earlier notes are still their
    rounds' answers and must survive.
    """
    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient())
    task = Task(
        id="t-note",
        title="note",
        user_input="plan it",
        workspace=str(tmp_path),
        status=TaskStatus.RUNNING,
        conversation=[
            ChatTurn(role="user", content="plan it"),
            ChatTurn(role="assistant", content="计划已更新到第 1 版。"),
            ChatTurn(role="user", content="why?"),
        ],
    )

    tm._finalize_terminal(
        task,
        {
            "status": "INTERRUPTED",
            "steps": [],
            "messages": [
                {"role": "user", "content": "why?"},
                {"role": "assistant", "content": "Which folder should I use?"},
            ],
            "final_answer": "Which folder should I use?",
        },
    )

    assert [t.content for t in task.conversation] == [
        "plan it",
        "计划已更新到第 1 版。",
        "why?",
        "Which folder should I use?",
    ]


def test_a_round_that_ended_without_an_answer_appends_nothing(
    tmp_path: Path,
) -> None:
    """The rebuilt list's last assistant may be an older round's answer.

    A provider error settles ``final_answer`` without appending an assistant
    message; the ledger must not repeat the previous answer as this round's.
    """
    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient())
    task = Task(
        id="t-error",
        title="error",
        user_input="first",
        workspace=str(tmp_path),
        status=TaskStatus.RUNNING,
        conversation=[
            ChatTurn(role="user", content="first"),
            ChatTurn(role="assistant", content="answer one"),
            ChatTurn(role="user", content="second"),
        ],
    )

    tm._finalize_terminal(
        task,
        {
            "status": "FAILED",
            "steps": [],
            "messages": [
                {"role": "user", "content": "first"},
                {"role": "assistant", "content": "answer one"},
                {"role": "user", "content": "second"},
            ],
            "final_answer": "[error] provider down",
            "error": "provider down",
        },
    )

    assert [t.content for t in task.conversation] == [
        "first",
        "answer one",
        "second",
    ]


def test_a_trailing_newline_answer_still_lands_in_the_ledger(tmp_path: Path) -> None:
    """Build mode strips before the ledger comparison (#265 review).

    ``_conversation_from`` strips the persisted message; an unstripped
    ``final_answer`` therefore never matched it, and the round's answer was
    silently missing from the conversation.
    """

    class _NewlineLLM(MockLLMClient):
        def complete(self, messages, tools=None, **kwargs):
            return LLMResponse(content="Done\n")

    settings = make_settings(tmp_path)
    tm = make_manager(settings, _NewlineLLM())
    task_id = tm.create_task(title="newline", user_input="hello")
    task = _wait_parked(tm, task_id)

    assert task.final_answer == "Done"
    assert [t.content for t in task.conversation] == ["hello", "Done"]


def _merged(
    tm,
    settled: List[tuple[str, str]],
    rebuilt: List[tuple[str, str]],
    final_answer: str,
) -> List[str]:
    turns = tm._merge_round_turns(
        [ChatTurn(role=role, content=content) for role, content in settled],
        [ChatTurn(role=role, content=content) for role, content in rebuilt],
        final_answer,
    )
    return [turn.content for turn in turns]


def test_merge_round_turns_dedupes_notes_and_answers_already_in_the_ledger(
    tmp_path: Path,
) -> None:
    tm = make_manager(make_settings(tmp_path), MockLLMClient())
    assert _merged(
        tm,
        [("user", "u1"), ("assistant", "计划已更新到第 1 版。"), ("user", "u2")],
        [
            ("user", "u2"),
            ("assistant", "计划已更新到第 1 版。"),
            ("assistant", "a2"),
        ],
        "a2",
    ) == ["u1", "计划已更新到第 1 版。", "u2", "a2"]


def test_merge_round_turns_carries_a_build_rounds_injected_note(
    tmp_path: Path,
) -> None:
    """An external plan edit injects a note mid-round; it precedes the answer."""
    tm = make_manager(make_settings(tmp_path), MockLLMClient())
    assert _merged(
        tm,
        [("user", "u1"), ("assistant", "a1"), ("user", "u2")],
        [
            ("user", "u2"),
            ("assistant", "计划已更新到第 1 版。"),
            ("assistant", "a2"),
        ],
        "a2",
    ) == ["u1", "a1", "u2", "计划已更新到第 1 版。", "a2"]


def test_merge_round_turns_does_not_repeat_a_resumed_answer(tmp_path: Path) -> None:
    """A resume finalize sees the settled answer again; it must not duplicate."""
    tm = make_manager(make_settings(tmp_path), MockLLMClient())
    assert _merged(
        tm,
        [("user", "u1"), ("assistant", "a1")],
        [("user", "u1"), ("assistant", "a1")],
        "a1",
    ) == ["u1", "a1"]


def test_merge_round_turns_with_an_empty_rebuild_keeps_the_ledger(
    tmp_path: Path,
) -> None:
    tm = make_manager(make_settings(tmp_path), MockLLMClient())
    assert _merged(tm, [("user", "u1"), ("assistant", "a1")], [], "") == [
        "u1",
        "a1",
    ]


def test_stop_on_a_parked_task_does_not_poison_the_next_round(tmp_path: Path) -> None:
    """A second 停止 click (or a stop against a parked task) must be a no-op.

    The stop flag is authoritative and only popped by a run's teardown; setting
    it on a parked task would make the next round abort at its first node entry,
    losing the user's message.
    """
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    task_id = tm.create_task(title="stop", user_input="hi")
    parked = _wait_parked(tm, task_id)
    assert parked is not None
    before = len(parked.steps)

    tm.stop(task_id)
    tm.stop(task_id)  # double click

    tm.send_message(task_id, "continue")
    after = _wait_parked(tm, task_id)
    assert after is not None
    assert len(after.steps) == before + 1
    assert after.conversation[-1].role == "assistant"
    assert after.conversation[-1].content == "ok"


def test_resume_uses_the_edited_plan(tmp_path: Path) -> None:
    """The no-new-message `resume` path must seed the persisted plan too.

    Otherwise a plan saved while parked is overwritten by the checkpoint's old
    copy at finalize, i.e. the API said 200 and the edit disappeared.
    """
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    task_id = tm.create_task(title="resume-plan", user_input="hi")
    _wait_parked(tm, task_id)
    tm.set_plan(task_id, "# Plan\n\n1. edited step")

    tm.resume(task_id)
    after = _wait_parked(tm, task_id)
    assert after is not None
    assert tm.get_plan(task_id)["text"] == "# Plan\n\n1. edited step"


class _ProsePlanLLM:
    """Plan mode replies with a question instead of a JSON plan."""

    def complete(self, messages, tools=None, **kwargs):
        return LLMResponse(
            content="Which folder should the report go in?",
            reasoning_content="我需要先确认路径",
        )


def test_plan_mode_keeps_the_plan_when_the_model_asks_back(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    from backend.services import plan_file

    plan_file.write_plan(settings.artifacts_path, "t1", "previous plan")
    rt = _runtime(settings, _ProsePlanLLM(), [])
    state = _state(mode="plan", plan_text="previous plan")

    rt.agent(state)

    # The question reaches the user; the file (and the plan text) is untouched.
    assert state["plan_text"] == "previous plan"
    assert state["final_answer"] == "Which folder should the report go in?"
    assert state["messages"][-1]["reasoning_content"] == "我需要先确认路径"


def test_plan_mode_parses_the_agreed_markers(tmp_path: Path) -> None:
    class _MarkedLLM:
        def complete(self, messages, tools=None, **kwargs):
            return LLMResponse(
                content="<qianfan-plan>\n# Plan\n\n1. one\n2. two\n</qianfan-plan>"
            )

    settings = make_settings(tmp_path)
    rt = _runtime(settings, _MarkedLLM(), [])
    state = _state(mode="plan")

    rt.agent(state)

    assert "1. one" in state["plan_text"]
    assert state["plan_version"] == 1
    plan_file = settings.artifacts_path / ".qianfan" / "plans" / "t1.md"
    assert "2. two" in plan_file.read_text(encoding="utf-8")


def test_plan_edit_lands_in_the_next_round(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(
        settings, MockLLMClient(plan=["old step"], final_answer="built")
    )

    task_id = tm.create_task(title="p", user_input="plan then build", mode="plan")
    parked = _wait_parked(tm, task_id)
    assert parked is not None
    assert "old step" in tm.get_plan(task_id)["text"]

    tm.set_plan(task_id, "# Plan\n\n1. edited step")
    tm.set_mode(task_id, "build")
    tm.send_message(task_id, "go")

    after = _wait_parked(tm, task_id)
    assert after is not None
    # The file is the source of truth across the round.
    assert tm.get_plan(task_id)["text"] == "# Plan\n\n1. edited step"


def test_step_budget_is_per_round_not_per_task(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, checkpoint_enabled=True, max_steps=2)
    tm = make_manager(settings, _LoopingLLM())

    task_id = tm.create_task(title="budget", user_input="loop")
    first = _wait_parked(tm, task_id)
    assert first.status == TaskStatus.INTERRUPTED
    assert len(first.steps) == 2  # the budget stopped the round

    tm.send_message(task_id, "keep going")
    second = _wait_parked(tm, task_id)
    assert len(second.steps) == 4  # a fresh round gets a fresh budget
    assert second.status == TaskStatus.INTERRUPTED


def test_step_budget_parks_with_reason_closing_and_event(tmp_path: Path) -> None:
    """#364a: a spent budget gets a cause, a system closing and a continue-able park."""
    settings = make_settings(tmp_path, checkpoint_enabled=True, max_steps=2)
    bus = EventBus()
    tm = make_manager(settings, _LoopingLLM(), event_bus=bus)

    task_id = tm.create_task(title="budget", user_input="loop")
    parked = _wait_parked(tm, task_id)

    assert parked is not None
    assert parked.status == TaskStatus.INTERRUPTED
    assert parked.stop_reason == "step_budget"
    assert parked.final_answer.startswith("未完成：")
    assert "2 步" in parked.final_answer
    assert parked.conversation[-1].role == "assistant"
    assert parked.conversation[-1].content == parked.final_answer

    interrupts = [
        event
        for event in bus.replay(task_id)
        if event["type"] == "task_interrupted"
    ]
    assert interrupts
    assert interrupts[-1]["data"]["stop_reason"] == "step_budget"
    assert interrupts[-1]["data"]["limit"] == 2


def test_finish_step_budget_is_idempotent(tmp_path: Path) -> None:
    """Re-entering finish must not append a second synthetic assistant turn."""
    settings = make_settings(tmp_path, max_steps=2)
    runtime = AgentRuntime(
        "t1",
        make_agent_host(settings),
        llm=MockLLMClient(),
        tools=[],
        tool_schemas=[],
        max_steps=2,
    )
    state = _state(round_steps=2, final_answer="")

    runtime.finish(state)
    first_messages = list(state["messages"])
    first_answer = state["final_answer"]
    runtime.finish(state)

    assert state["stop_reason"] == "step_budget"
    assert state["final_answer"] == first_answer
    assert state["messages"] == first_messages
    assert sum(
        1
        for message in state["messages"]
        if message.get("role") == "assistant"
        and message.get("content") == first_answer
    ) == 1


def test_error_wins_over_stop_requested(tmp_path: Path) -> None:
    """Spec §3.1: an error is FAILED even when a stop flag is also set."""
    settings = make_settings(tmp_path)
    runtime = AgentRuntime(
        "t1",
        make_agent_host(settings),
        llm=MockLLMClient(),
        tools=[],
        tool_schemas=[],
        max_steps=5,
    )
    state = _state(stop_requested=True, error="boom")

    runtime.finish(state)

    assert state["status"] == "FAILED"
    assert state["stop_reason"] == ""
    assert state["final_answer"] == ""
    assert not any(
        message.get("role") == "assistant" for message in state["messages"]
    )


def test_step_budget_second_round_does_not_duplicate_closing_and_trace_matches(
    tmp_path: Path,
) -> None:
    """Spec §8.1: one closing per round; trace payload equals the event payload."""
    settings = make_settings(tmp_path, checkpoint_enabled=True, max_steps=2)
    bus = EventBus()
    tm = make_manager(settings, _LoopingLLM(), event_bus=bus)

    task_id = tm.create_task(title="budget", user_input="loop")
    first = _wait_parked(tm, task_id)
    assert first is not None
    first_closing = first.final_answer

    tm.send_message(task_id, "keep going")
    second = _wait_parked(tm, task_id)
    assert second is not None
    assert second.status == TaskStatus.INTERRUPTED
    assert second.stop_reason == "step_budget"
    assert [turn.role for turn in second.conversation] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert [
        turn.content
        for turn in second.conversation
        if turn.role == "assistant"
    ] == [first_closing, second.final_answer]
    assert first_closing == second.final_answer

    trace_path = settings.trace_path / f"{task_id}.jsonl"
    trace_events = [
        json.loads(line)
        for line in trace_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    trace_interrupts = [
        event for event in trace_events if event["type"] == "task_interrupted"
    ]
    bus_interrupts = [
        event
        for event in bus.replay(task_id)
        if event["type"] == "task_interrupted"
    ]
    assert len(trace_interrupts) == len(bus_interrupts) == 2
    for trace_event, bus_event in zip(trace_interrupts, bus_interrupts):
        assert trace_event["data"] == bus_event["data"]
        assert trace_event["data"]["stop_reason"] == "step_budget"
        assert trace_event["data"]["limit"] == 2


def test_task_without_stop_reason_defaults_empty(tmp_path: Path) -> None:
    """Old tasks.json records have no stop_reason; the model default is empty."""
    task = Task(
        id="old",
        workspace=str(tmp_path),
        conversation=[ChatTurn(role="user", content="hi")],
    )
    assert task.stop_reason == ""
    assert task.conversation[0].stop_reason == ""


def test_chat_turn_stop_reason_round_end_and_next_round_starts_clean(
    tmp_path: Path,
) -> None:
    """#395: the round opener and closing answer carry round_end; the next
    user turn starts without a cause and the settled round keeps its own."""
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient(final_answer="answer one"))

    task_id = tm.create_task(title="chat", user_input="hello")
    first = _wait_parked(tm, task_id)
    assert [turn.stop_reason for turn in first.conversation] == [
        "round_end",
        "round_end",
    ]

    claimed = tm.send_message(task_id, "again")
    assert claimed["task"]["conversation"][-1]["stop_reason"] == ""
    second = _wait_parked(tm, task_id)
    assert [turn.stop_reason for turn in second.conversation] == [
        "round_end",
        "round_end",
        "round_end",
        "round_end",
    ]

    restored = Persistence(settings).load_task(task_id)
    assert restored is not None
    assert [turn.stop_reason for turn in restored.conversation] == [
        "round_end",
        "round_end",
        "round_end",
        "round_end",
    ]


def test_chat_turn_stop_reason_step_budget_persists_per_round(tmp_path: Path) -> None:
    """#395: step_budget stamps the synthetic closing and survives a later round."""
    settings = make_settings(tmp_path, checkpoint_enabled=True, max_steps=2)
    tm = make_manager(settings, _LoopingLLM())

    task_id = tm.create_task(title="budget", user_input="loop")
    first = _wait_parked(tm, task_id)
    assert [turn.stop_reason for turn in first.conversation] == [
        "step_budget",
        "step_budget",
    ]
    assert first.conversation[-1].content == first.final_answer

    tm.send_message(task_id, "keep going")
    second = _wait_parked(tm, task_id)
    assert [turn.stop_reason for turn in second.conversation] == [
        "step_budget",
        "step_budget",
        "step_budget",
        "step_budget",
    ]

    raw = json.loads((settings.data_path / "tasks.json").read_text(encoding="utf-8"))[0]
    assert [turn["stop_reason"] for turn in raw["conversation"]] == [
        "step_budget",
        "step_budget",
        "step_budget",
        "step_budget",
    ]


def test_chat_turn_stop_reason_failed_round_clears_stale_cause(tmp_path: Path) -> None:
    """#395: FAILED does not stamp a cause and clears a resumed round's old one."""
    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient())
    task = Task(
        id="t-failed",
        title="failed",
        user_input="first",
        workspace=str(tmp_path),
        status=TaskStatus.RUNNING,
        conversation=[
            ChatTurn(role="user", content="first", stop_reason="step_budget"),
            ChatTurn(
                role="assistant",
                content="未完成：旧收尾",
                stop_reason="step_budget",
            ),
        ],
    )

    tm._finalize_terminal(
        task,
        {
            "status": "FAILED",
            "steps": [],
            "messages": [
                {"role": "user", "content": "first"},
                {"role": "assistant", "content": "未完成：旧收尾"},
            ],
            "final_answer": "[error] provider down",
            "error": "provider down",
        },
    )

    assert task.stop_reason == ""
    assert [turn.stop_reason for turn in task.conversation] == ["", ""]


def test_chat_turn_stop_reason_resume_superseded_clears_stale_step_budget(
    tmp_path: Path,
) -> None:
    """#395 rework: claim clears the parked round's step_budget; a stop() that
    wins before the worker entry leaves user_stop, not the old round label."""
    settings = make_settings(tmp_path, checkpoint_enabled=True, max_steps=2)
    tm = make_manager(settings, _LoopingLLM())
    task_id = tm.create_task(title="budget", user_input="loop")
    parked = _wait_parked(tm, task_id)
    assert parked is not None and parked.stop_reason == "step_budget"
    assert [turn.stop_reason for turn in parked.conversation] == [
        "step_budget",
        "step_budget",
    ]

    # Deterministic race window: claim flips RUNNING and clears the round's
    # cause, then stop() lands before _execute_round's require_running check.
    tm._claim_restored_round(task_id, allow_failed=False)
    tm.stop(task_id)
    tm._resume_run(task_id)

    settled = tm.get_task(task_id)
    assert settled is not None
    assert settled.status == TaskStatus.INTERRUPTED
    assert settled.stop_reason == "user_stop"
    assert [turn.stop_reason for turn in settled.conversation] == ["", ""]


def test_chat_turn_stop_reason_resume_crash_clears_stale_step_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#395 rework: a resumed step_budget attempt that crashes outside
    _finalize_terminal lands in FAILED without the stale per-turn label."""
    settings = make_settings(tmp_path, checkpoint_enabled=True, max_steps=2)
    tm = make_manager(settings, _LoopingLLM())
    task_id = tm.create_task(title="budget", user_input="loop")
    parked = _wait_parked(tm, task_id)
    assert parked is not None and parked.stop_reason == "step_budget"

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("checkpoint read failed")

    monkeypatch.setattr(tm, "_read_restorable_state", _boom)
    tm.resume(task_id)
    failed = _wait_parked(tm, task_id)

    assert failed is not None
    assert failed.status == TaskStatus.FAILED
    assert failed.stop_reason == ""
    assert [turn.stop_reason for turn in failed.conversation] == ["", ""]
    restored = Persistence(settings).load_task(task_id)
    assert restored is not None
    assert [turn.stop_reason for turn in restored.conversation] == ["", ""]


def test_continuation_survives_a_process_restart(tmp_path: Path) -> None:
    """「停下后接着说能接着跑，含进程重启后」— on-disk record + checkpoint.

    The first manager is shut down the way a process exit does; the second one
    sees only the persisted record and the sqlite store.
    """
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm1 = make_manager(settings, MockLLMClient(final_answer="first"))
    task_id = tm1.create_task(title="restart", user_input="hi")
    first = _wait_parked(tm1, task_id)
    assert first is not None
    tm1.shutdown()

    tm2 = make_manager(settings, MockLLMClient(final_answer="second"))
    restored = tm2.get_task(task_id)
    assert restored is not None
    assert restored.mode.value == "build"  # sticky across restart

    tm2.send_message(task_id, "after restart")
    after = _wait_parked(tm2, task_id)
    assert after is not None
    assert [t.content for t in after.conversation][-2:] == ["after restart", "second"]
    assert after.status == TaskStatus.INTERRUPTED


def test_default_mode_is_build_and_sticky(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    task_id = tm.create_task(title="m", user_input="hi")
    parked = _wait_parked(tm, task_id)
    assert parked is not None
    assert parked.mode.value == "build"

    tm.set_mode(task_id, "plan")
    switched = tm.get_task(task_id)
    assert switched is not None
    assert switched.mode.value == "plan"
    tm.send_message(task_id, "plan please")
    _wait_parked(tm, task_id)
    again = tm.get_task(task_id)
    assert again is not None
    assert again.mode.value == "plan"  # sticky


# ── REST wiring ─────────────────────────────────────────────────────────────
def _api_client(tmp_path: Path, *, checkpoint_enabled: bool = True):
    settings = make_settings(tmp_path, checkpoint_enabled=checkpoint_enabled)
    eb = EventBus()
    persistence = Persistence(settings)
    tm = make_manager(
        settings,
        MockLLMClient(plan=["step"], final_answer="ok"),
        event_bus=eb,
        persistence=persistence,
    )
    # The manager under test is injected on the app the TestClient drives.
    app.state.settings = settings
    app.state.event_bus = eb
    app.state.persistence = persistence
    app.state.task_manager = tm
    return TestClient(app, base_url="http://localhost"), tm


def test_rest_mode_plan_messages(tmp_path: Path) -> None:
    client, tm = _api_client(tmp_path)
    task_id = tm.create_task(title="api", user_input="hi")
    _wait_parked(tm, task_id)

    assert client.put("/api/tasks/nope/mode", json={"mode": "plan"}).status_code == 404
    assert client.put(f"/api/tasks/{task_id}/mode", json={"mode": "bogus"}).status_code == 422
    r = client.put(f"/api/tasks/{task_id}/mode", json={"mode": "plan"})
    assert r.status_code == 200
    assert r.json()["data"]["mode"] == "plan"

    r = client.put(
        f"/api/tasks/{task_id}/plan",
        json={"text": "# Plan\n\n1. hand written"},
    )
    assert r.status_code == 200
    assert r.json()["data"]["version"] == 1
    assert "hand written" in client.get(f"/api/tasks/{task_id}/plan").json()["data"]["text"]

    r = client.post(f"/api/tasks/{task_id}/messages", json={"input": "continue"})
    assert r.status_code == 200
    assert r.json()["data"]["status"] == "RUNNING"
    parked = _wait_parked(tm, task_id)
    assert parked is not None
    assert parked.mode.value == "plan"  # the switch was set to plan earlier
    assert "step" in tm.get_plan(task_id)["text"]


@pytest.mark.parametrize("status", [TaskStatus.RUNNING, TaskStatus.PENDING])
def test_rest_plan_edit_is_refused_when_not_parked(
    tmp_path: Path, status: TaskStatus
) -> None:
    """Only a parked task is editable (the route and the UI say the same)."""
    client, tm = _api_client(tmp_path)
    task_id = tm.create_task(title="api2", user_input="hi")
    _wait_parked(tm, task_id)  # no live worker: the status alone is the gate
    task = tm.get_task(task_id)
    assert task is not None
    task.status = status
    tm.persistence.save_task(task)

    r = client.put(f"/api/tasks/{task_id}/plan", json={"text": "# x"})
    assert r.status_code == 409


def test_rest_plan_edit_is_allowed_when_failed(tmp_path: Path) -> None:
    """B1 (#219): FAILED is a parked state — the plan stays editable."""
    client, tm = _api_client(tmp_path)
    task_id = tm.create_task(title="api3", user_input="hi")
    _wait_parked(tm, task_id)
    task = tm.get_task(task_id)
    assert task is not None
    task.status = TaskStatus.FAILED
    task.error = "provider 401"
    tm.persistence.save_task(task)

    r = client.put(
        f"/api/tasks/{task_id}/plan",
        json={"text": "# Plan\n\n1. written after the failure"},
    )
    assert r.status_code == 200
    assert r.json()["data"]["version"] == 1
    assert "after the failure" in tm.get_plan(task_id)["text"]


def test_rest_message_continues_a_failed_task_with_a_checkpoint(
    tmp_path: Path,
) -> None:
    """B1 (#219): a failed task can be spoken to; the new round starts clean."""
    client, tm = _api_client(tmp_path)
    task_id = tm.create_task(title="api4", user_input="hi")
    _wait_parked(tm, task_id)
    task = tm.get_task(task_id)
    assert task is not None
    task.status = TaskStatus.FAILED
    task.error = "provider 401"
    tm.persistence.save_task(task)

    r = client.post(f"/api/tasks/{task_id}/messages", json={"input": "try again"})
    assert r.status_code == 200
    claimed = r.json()["data"]
    assert claimed["status"] == "RUNNING"
    assert claimed["task"]["error"] is None
    assert claimed["task"]["status"] == "RUNNING"

    parked = _wait_parked(tm, task_id)
    assert parked is not None
    assert parked.status == TaskStatus.INTERRUPTED
    assert parked.error is None
    assert [t.content for t in parked.conversation][-2:] == ["try again", "ok"]


def test_rest_message_refuses_a_failed_task_without_a_checkpoint(
    tmp_path: Path,
) -> None:
    """FAILED still needs a durable checkpoint to continue (no checkpoint → 409)."""
    client, tm = _api_client(tmp_path, checkpoint_enabled=False)
    task_id = tm.create_task(title="api5", user_input="hi")
    _wait_parked(tm, task_id)
    task = tm.get_task(task_id)
    assert task is not None
    task.status = TaskStatus.FAILED
    task.error = "provider 401"
    tm.persistence.save_task(task)

    r = client.post(f"/api/tasks/{task_id}/messages", json={"input": "try again"})
    assert r.status_code == 409
    assert "no checkpoint" in r.json()["detail"]

    after = tm.get_task(task_id)
    assert after is not None
    assert after.status == TaskStatus.FAILED
    assert [t.content for t in after.conversation][-1] != "try again"


def test_rest_message_is_refused_while_running(tmp_path: Path) -> None:
    client, tm = _api_client(tmp_path)
    task_id = tm.create_task(title="api6", user_input="hi")
    _wait_parked(tm, task_id)
    task = tm.get_task(task_id)
    assert task is not None
    task.status = TaskStatus.RUNNING
    tm.persistence.save_task(task)

    r = client.post(f"/api/tasks/{task_id}/messages", json={"input": "again"})
    assert r.status_code == 409
    assert "RUNNING" in r.json()["detail"]


# ── retired terminal value ──────────────────────────────────────────────────
def test_completed_is_not_a_live_status(tmp_path: Path) -> None:
    assert "COMPLETED" not in TaskStatus.__members__

    # ADR 0013 decision 1: a pre-S5 record is not mapped into the current
    # status; the file is refused readably and keeps its bytes.
    settings = make_settings(tmp_path)
    original = json.dumps(
        [{"id": "legacy", "status": "COMPLETED", "user_input": "old"}]
    ).encode("utf-8")
    (tmp_path / "tasks.json").write_bytes(original)

    with pytest.raises(UnsupportedTasksFileError) as excinfo:
        Persistence(settings)

    assert "COMPLETED" in str(excinfo.value)
    assert (tmp_path / "tasks.json").read_bytes() == original


# ── #255: finish only settles the step this round created ───────────────────
def _finish_state(**kw: Any) -> AgentState:
    base = dict(
        steps=[],
        final_answer="",
        error="",
        stop_requested=False,
        round_no=1,
    )
    base.update(kw)
    return _state(**base)


def test_finish_does_not_touch_a_previous_rounds_done_step(tmp_path: Path) -> None:
    """轮首停止时 agent 不建 step，finish 不得把上一轮已 done 的 step 改成 failed。"""
    rt = _runtime(make_settings(tmp_path), MockLLMClient(), [])
    state = _finish_state(
        round_no=2,
        stop_requested=True,
        steps=[{"index": 1, "round": 1, "status": "done", "tool_calls": []}],
    )

    out = rt.finish(state)

    assert out["status"] == "INTERRUPTED"
    assert out["steps"][0]["status"] == "done"


def test_finish_does_not_touch_a_done_step_in_the_same_round(
    tmp_path: Path,
) -> None:
    """本轮工具已执行完（step 已 done）后停止：终态由工具侧写定，finish 不改口。"""
    rt = _runtime(make_settings(tmp_path), MockLLMClient(), [])
    state = _finish_state(
        round_no=2,
        stop_requested=True,
        steps=[{"index": 2, "round": 2, "status": "done", "tool_calls": []}],
    )

    out = rt.finish(state)

    assert out["status"] == "INTERRUPTED"
    assert out["steps"][0]["status"] == "done"


def test_finish_marks_the_running_step_done(tmp_path: Path) -> None:
    """正常回答：本轮 running → done。"""
    rt = _runtime(make_settings(tmp_path), MockLLMClient(), [])
    state = _finish_state(
        round_no=1,
        final_answer="答案",
        steps=[{"index": 1, "round": 1, "status": "running", "tool_calls": []}],
    )

    out = rt.finish(state)

    assert out["status"] == "INTERRUPTED"
    assert out["steps"][0]["status"] == "done"


def test_finish_marks_the_running_step_failed_on_error(tmp_path: Path) -> None:
    """出错：本轮 running → failed。"""
    rt = _runtime(make_settings(tmp_path), MockLLMClient(), [])
    state = _finish_state(
        round_no=1,
        error="boom",
        steps=[{"index": 1, "round": 1, "status": "running", "tool_calls": []}],
    )

    out = rt.finish(state)

    assert out["status"] == "FAILED"
    assert out["steps"][0]["status"] == "failed"


def test_finish_settles_a_current_rounds_running_step(tmp_path: Path) -> None:
    """A step of the round being parked is settled; ``round`` is mandatory."""
    rt = _runtime(make_settings(tmp_path), MockLLMClient(), [])
    state = _finish_state(
        round_no=1,
        stop_requested=True,
        steps=[{"index": 1, "round": 1, "status": "running", "tool_calls": []}],
    )

    out = rt.finish(state)

    assert out["steps"][0]["status"] == "failed"
