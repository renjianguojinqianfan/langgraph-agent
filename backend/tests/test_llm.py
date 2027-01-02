"""Tests for the LLM abstraction layer.

Covers :class:`MockLLMClient` behaviour, the :func:`create_llm_client` factory
returning the correct implementation for each provider configuration, and the
``reasoning_content`` round-trip (#45) — which the single ``agent`` node sends in
build mode, so the field is asserted on the request actually sent, not just on
the response parsed. All of this runs offline (no API keys, no network).
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Dict, List

import httpx
import pytest

from backend.config import Settings
from backend.core.agent.nodes import AgentRuntime
from backend.core.agent.prompts import EXECUTOR_SYSTEM, PLANNER_MARKER
from backend.core.agent.state import AgentState
from backend.core.llm.anthropic_native import AnthropicClient
from backend.core.llm.client import (
    LLMClient,
    LLMResponse,
    MockLLMClient,
    make_default_mock_client,
)
from backend.core.llm.factory import build_llm_client
from backend.core.llm.openai_compat import (
    OpenAICompatibleClient,
    create_llm_client,
)
from backend.core.llm.protocols import (
    IMPLEMENTED_PROTOCOLS,
    PROTOCOL_ANTHROPIC,
    PROTOCOL_OPENAI,
    SUPPORTED_PROTOCOLS,
)
from backend.services import model_store as model_store_module
from backend.tests.conftest import make_agent_host


# ── LLMResponse ──
def test_llm_response_defaults():
    resp = LLMResponse(content="hi")
    assert resp.content == "hi"
    assert resp.tool_calls == []
    assert resp.raw == {}


def test_llm_response_carries_tool_calls_and_raw():
    tc = {"id": "1", "name": "write", "arguments": {}}
    resp = LLMResponse(content="", tool_calls=[tc], raw={"x": 1})
    assert resp.tool_calls == [tc]
    assert resp.raw == {"x": 1}


# ── MockLLMClient behaviour ──
def _system(content_marker: str) -> List[Dict[str, Any]]:
    return [{"role": "system", "content": content_marker}]


def test_mock_plan_mode_returns_the_plan_block_even_with_no_tools():
    """S3 (#330): the plan marker, not the empty tool face, selects plan mode.

    ``plan`` mode can mount an empty explore face; that must still yield the
    plan block. The retired rule returned it on ``not tools`` alone, which also
    turned an empty-face *build* round into a plan (#326 legacy assertions S3).
    """
    mock = MockLLMClient(plan=["step A", "step B"], final_answer="done")
    resp = mock.complete(messages=_system(PLANNER_MARKER), tools=[])
    assert resp.tool_calls == []  # planner phase never emits tool calls
    assert "<qianfan-plan>" in resp.content
    assert "1. step A" in resp.content
    assert "2. step B" in resp.content


def test_mock_build_mode_with_no_tools_returns_the_final_answer():
    """An empty build face is a final answer, never the old plan JSON."""
    mock = MockLLMClient(plan=["step A"], final_answer="done")
    resp = mock.complete(messages=_system(EXECUTOR_SYSTEM), tools=[])
    assert resp.tool_calls == []
    assert resp.content == "done"
    with pytest.raises(json.JSONDecodeError):
        json.loads(resp.content)


def test_mock_executor_emits_scripted_tool_calls_then_final_answer():
    """Executor calls return one scripted tool call per turn, then final_answer."""
    tool_calls = [
        {"id": "c1", "name": "write", "arguments": {"path": "a.txt"}},
        {"id": "c2", "name": "shell", "arguments": {"command": "echo 1"}},
    ]
    mock = MockLLMClient(plan=["p"], tool_calls=tool_calls, final_answer="all done")

    r1 = mock.complete([], tools=[{"type": "function"}])
    r2 = mock.complete([], tools=[{"type": "function"}])
    r3 = mock.complete([], tools=[{"type": "function"}])

    assert r1.tool_calls[0]["name"] == "write"
    assert r2.tool_calls[0]["name"] == "shell"
    assert r3.tool_calls == []            # script exhausted
    assert r3.content == "all done"       # now a final answer


def test_mock_resets_executor_turn_counter():
    mock = MockLLMClient(plan=["p"], tool_calls=[{"id": "c1", "name": "write", "arguments": {}}], final_answer="x")
    assert mock.complete([], tools=[{}]).tool_calls  # c1
    assert mock.complete([], tools=[{}]).content == "x"  # exhausted
    mock.reset()
    assert mock.complete([], tools=[{}]).tool_calls[0]["id"] == "c1"  # back to start


def test_make_default_mock_client_is_runnable():
    mock = make_default_mock_client()
    assert isinstance(mock, MockLLMClient)
    assert any(tc["name"] == "web_search" for tc in mock.tool_calls)
    assert any(tc["name"] == "write" for tc in mock.tool_calls)


# ── retired reserved interface (#330) ──
def test_llm_client_has_no_reserved_stream_interface():
    """The ``stream()`` reservation had no runtime consumer; SSE is unaffected.

    Re-adding it needs a real consumer first — the seat is gone on the ABC and
    on every implementation, so a new provider cannot silently satisfy an
    unused contract.
    """
    assert not hasattr(LLMClient, "stream")
    for client_cls in (MockLLMClient, OpenAICompatibleClient, AnthropicClient):
        assert not hasattr(client_cls, "stream"), client_cls.__name__


# ── create_llm_client factory ──
def test_factory_returns_mock_when_use_mock_llm_true():
    s = Settings(_env_file=None, use_mock_llm=True, llm_provider="openai")
    client = create_llm_client(s)
    assert isinstance(client, MockLLMClient)


def test_factory_returns_openai_client_for_deepseek_provider():
    s = Settings(_env_file=None, use_mock_llm=False, llm_provider="deepseek", llm_base_url="", llm_api_key="sk-test")
    client = create_llm_client(s)
    assert isinstance(client, OpenAICompatibleClient)
    assert "deepseek" in client.base_url


def test_factory_without_a_preset_falls_back_to_deepseek():
    # M1: DeepSeek is the only built-in preset; openai / ollama are gone.
    s = Settings(_env_file=None, use_mock_llm=False, llm_provider="ollama", llm_base_url="", llm_api_key="")
    client = create_llm_client(s)
    assert isinstance(client, OpenAICompatibleClient)
    assert "deepseek" in client.base_url


def test_factory_uses_explicit_base_url_when_provided():
    s = Settings(_env_file=None, use_mock_llm=False, llm_provider="openai", llm_base_url="https://my.gw/v1", llm_api_key="x")
    client = create_llm_client(s)
    assert client.base_url == "https://my.gw/v1"


# ── Issue #108: injectable offline mock script ──
def _write_script(tmp_path, payload: Dict[str, Any]) -> str:
    p = tmp_path / "mock_script.json"
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return str(p)


def test_factory_reads_mock_llm_script_path(tmp_path):
    """A preset script carrying a tool call is what the factory hands out.

    This is the seam #108 exists for: offline (no key) the server-side client must be
    able to drive a real tool from a JSON script.
    """
    path = _write_script(
        tmp_path,
        {
            "plan": ["Run a probe command"],
            "tool_calls": [
                {
                    "id": "call_exec",
                    "name": "shell",
                    "arguments": {"command": "echo probe"},
                }
            ],
            "final_answer": "mock confirm demo finished.",
        },
    )
    client = create_llm_client(Settings(_env_file=None, use_mock_llm=True, mock_llm_script_path=path))

    assert isinstance(client, MockLLMClient)
    assert client.plan == ["Run a probe command"]
    assert client.final_answer == "mock confirm demo finished."
    assert [tc["name"] for tc in client.tool_calls] == ["shell"]
    assert client.tool_calls[0]["arguments"] == {"command": "echo probe"}


def test_factory_falls_back_to_default_script_when_injected_script_unreadable(tmp_path):
    """「读不到保持现状」: a missing / invalid / empty path hands out the built-in script.

    The default path is the zero-regression promise — an unusable injection must not
    change what ``use_mock_llm`` produces, it must only not override it.
    """
    expected = [tc["name"] for tc in make_default_mock_client().tool_calls]

    missing = create_llm_client(
        Settings(_env_file=None, use_mock_llm=True, mock_llm_script_path=str(tmp_path / "absent.json"))
    )
    assert [tc["name"] for tc in missing.tool_calls] == expected

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    invalid = create_llm_client(Settings(_env_file=None, use_mock_llm=True, mock_llm_script_path=str(broken)))
    assert [tc["name"] for tc in invalid.tool_calls] == expected

    unset = create_llm_client(Settings(_env_file=None, use_mock_llm=True, mock_llm_script_path=""))
    assert [tc["name"] for tc in unset.tool_calls] == expected


def test_llm_client_passes_bounded_request_timeout(monkeypatch):
    """Issue #13: one hung provider request must not eat the whole run budget —
    the SDK's own default is 600s."""
    import openai

    captured: dict = {}

    class _FakeOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(openai, "OpenAI", _FakeOpenAI)
    s = Settings(_env_file=None, use_mock_llm=False, llm_base_url="https://gw/v1", llm_api_key="x", llm_model="m")
    create_llm_client(s)
    assert captured.get("timeout") == s.llm_request_timeout_sec
    assert 0 < s.llm_request_timeout_sec < 600, "must stay below the SDK default"


# ── Issue #45 A：reasoning_content 回传 ──
# DeepSeek 官方端点在 thinking 模式下**强制**要求把上一轮 assistant 的
# ``reasoning_content`` 原样带回，否则第二轮起 400。下面三条路径全部离线：
# 假 ``chat.completions.create`` / 假 LLM 逐轮记录请求，不联网、零 Key。

_TOOL_CALL: Dict[str, Any] = {
    "id": "c1",
    "name": "write",
    "arguments": {"path": "a.txt", "content": "x"},
}


class _RecordingLLM(LLMClient):
    """按轮返回脚本化响应，并把每次收到的 messages 记下来。"""

    def __init__(self, responses: List[LLMResponse]) -> None:
        self._responses = list(responses)
        self.requests: List[List[Dict[str, Any]]] = []

    def _complete(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        self.requests.append([dict(m) for m in messages])
        return self._responses.pop(0)


def _runtime(settings: Settings, llm: LLMClient) -> AgentRuntime:
    """A runtime whose executor can be driven directly (no tools)."""
    return AgentRuntime(
        task_id="t45",
        task_manager=make_agent_host(settings),
        llm=llm,
        tools=[],
        tool_schemas=[],
    )


def _state() -> AgentState:
    return {
        "step_index": 1,
        "steps": [{"index": 1, "thought": "", "tool_calls": [], "status": "running"}],
        "messages": [{"role": "user", "content": "写一个文件"}],
    }


def _assistants(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [m for m in messages if m.get("role") == "assistant"]


def _stub_completion(monkeypatch, client: OpenAICompatibleClient, message: SimpleNamespace) -> None:
    """Replace the SDK call so ``complete()`` sees exactly ``message`` back."""

    def _create(**_kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], model_dump=lambda: {})

    monkeypatch.setattr(client._client.chat.completions, "create", _create)


def test_llm_response_reasoning_content_defaults_to_empty():
    """基线：默认构造为 ``""``，现役构造点与 nodes.py 的组装都不必改。"""
    assert LLMResponse().reasoning_content == ""


def test_openai_compat_complete_reads_reasoning_content(monkeypatch):
    client = OpenAICompatibleClient(
        base_url="https://api.deepseek.com/v1", api_key="sk-test", model="deepseek-flash"
    )
    _stub_completion(
        monkeypatch,
        client,
        SimpleNamespace(content="答案", tool_calls=None, reasoning_content="先拆解任务"),
    )
    resp = client.complete([{"role": "user", "content": "hi"}])
    assert resp.reasoning_content == "先拆解任务"


def test_openai_compat_complete_normalises_missing_reasoning_content(monkeypatch):
    """属性缺失与显式 null 两种形态都归一成 ``""``（DashScope / OpenAI 现状）。"""
    client = OpenAICompatibleClient(
        base_url="https://dashscope/v1", api_key="sk-test", model="deepseek-v4.1-flash"
    )

    _stub_completion(monkeypatch, client, SimpleNamespace(content="答案", tool_calls=None))
    assert client.complete([{"role": "user", "content": "hi"}]).reasoning_content == ""

    _stub_completion(
        monkeypatch, client, SimpleNamespace(content="答案", tool_calls=None, reasoning_content=None)
    )
    assert client.complete([{"role": "user", "content": "hi"}]).reasoning_content == ""


def test_executor_sends_previous_reasoning_content_back(settings):
    """本 bug 的回归测试：第 2 轮请求里的 assistant 消息带上第 1 轮的思考内容。"""
    llm = _RecordingLLM(
        [
            LLMResponse(content="", tool_calls=[_TOOL_CALL], reasoning_content="先想清楚写什么"),
            LLMResponse(content="已经写好了"),
        ]
    )
    rt = _runtime(settings, llm)
    state = _state()
    rt.agent(state)  # turn 1 -> tool call
    rt.agent(state)  # turn 2

    assert _assistants(llm.requests[1])[-1]["reasoning_content"] == "先想清楚写什么"


def test_executor_final_answer_turn_carries_reasoning_content(settings):
    """executor 的两处 assistant 组装（工具轮 / 最终答案轮）都回传。"""
    llm = _RecordingLLM(
        [
            LLMResponse(content="", tool_calls=[_TOOL_CALL], reasoning_content="思考一"),
            LLMResponse(content="已经写好了", reasoning_content="思考二"),
        ]
    )
    rt = _runtime(settings, llm)
    state = _state()
    rt.agent(state)
    rt.agent(state)

    assert [a.get("reasoning_content") for a in _assistants(state["messages"])] == ["思考一", "思考二"]


def test_executor_omits_reasoning_content_key_when_provider_has_none(settings):
    """护栏：不回该字段的端点必须逐字节保持现状——请求里不出现这个键。"""
    llm = _RecordingLLM(
        [
            LLMResponse(content="", tool_calls=[_TOOL_CALL]),
            LLMResponse(content="已经写好了"),
        ]
    )
    rt = _runtime(settings, llm)
    state = _state()
    rt.agent(state)
    rt.agent(state)

    assert "reasoning_content" not in _assistants(llm.requests[1])[-1]
    assert all("reasoning_content" not in a for a in _assistants(state["messages"]))

# ── D-35: 协议分派与 Anthropic 适配器 ──
def test_build_llm_client_dispatches_on_protocol():
    openai_client = build_llm_client(
        protocol=PROTOCOL_OPENAI,
        base_url="https://gw.test/v1",
        model="m",
        key="sk-x",
        timeout=5,
    )
    assert isinstance(openai_client, OpenAICompatibleClient)

    anthropic_client = build_llm_client(
        protocol=PROTOCOL_ANTHROPIC,
        base_url="https://api.anthropic.com",
        model="claude-3",
        key="sk-y",
        timeout=5,
    )
    assert isinstance(anthropic_client, AnthropicClient)
    assert anthropic_client.model == "claude-3"

    with pytest.raises(ValueError, match="不支持"):
        build_llm_client(
            protocol="grpc",
            base_url="https://x.test/v1",
            model="m",
            key="",
        )


_ANTHROPIC_MESSAGES: List[Dict[str, Any]] = [
    {"role": "system", "content": "you are helpful"},
    {"role": "user", "content": "write a file"},
    {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": "c1",
                "type": "function",
                "function": {"name": "write", "arguments": json.dumps({"path": "a.txt"})},
            }
        ],
    },
    {"role": "tool", "tool_call_id": "c1", "content": "ok"},
    {"role": "assistant", "content": "done"},
]

_OPENAI_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "write",
            "description": "write file",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
            },
        },
    }
]


def _anthropic_capture(captured):
    def handler(request):
        captured.append(
            {
                "url": str(request.url),
                "headers": {k.lower(): v for k, v in request.headers.items()},
                "payload": json.loads(request.content),
            }
        )
        return httpx.Response(
            200,
            json={
                "content": [
                    {"type": "text", "text": "hello"},
                    {
                        "type": "tool_use",
                        "id": "c2",
                        "name": "write",
                        "input": {"path": "b.txt"},
                    },
                ]
            },
        )

    return httpx.MockTransport(handler)


def test_anthropic_client_maps_openai_messages_and_tools():
    captured: List[Dict[str, Any]] = []
    client = AnthropicClient(
        "https://api.anthropic.com",
        "sk-secret",
        "claude-3",
        5,
        transport=_anthropic_capture(captured),
    )

    response = client.complete(_ANTHROPIC_MESSAGES, tools=_OPENAI_TOOLS)

    request = captured[-1]
    assert request["url"] == "https://api.anthropic.com/v1/messages"
    assert request["headers"]["x-api-key"] == "sk-secret"
    assert request["headers"]["anthropic-version"] == "2023-06-01"
    payload = request["payload"]
    assert payload["model"] == "claude-3"
    assert payload["system"] == "you are helpful"
    assert payload["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "write a file"}]},
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "c1",
                    "name": "write",
                    "input": {"path": "a.txt"},
                }
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "ok"}],
        },
        {"role": "assistant", "content": [{"type": "text", "text": "done"}]},
    ]
    assert payload["tools"] == [
        {
            "name": "write",
            "description": "write file",
            "input_schema": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
            },
        }
    ]

    assert response.content == "hello"
    assert response.tool_calls == [
        {"id": "c2", "name": "write", "arguments": {"path": "b.txt"}}
    ]
    assert response.raw["content"][1]["type"] == "tool_use"


def test_anthropic_client_accepts_a_v1_base_url():
    captured: List[Dict[str, Any]] = []
    client = AnthropicClient(
        "https://api.anthropic.com/v1/",
        "sk",
        "claude-3",
        5,
        transport=_anthropic_capture(captured),
    )
    client.complete([{"role": "user", "content": "hi"}])
    assert captured[-1]["url"] == "https://api.anthropic.com/v1/messages"


def test_anthropic_client_defaults_and_per_call_overrides():
    captured: List[Dict[str, Any]] = []
    transport = _anthropic_capture(captured)

    default_client = AnthropicClient(
        "https://api.anthropic.com", "sk", "claude-3", 5, transport=transport
    )
    default_client.complete([{"role": "user", "content": "hi"}])
    assert captured[-1]["payload"]["temperature"] == 0.2
    assert captured[-1]["payload"]["max_tokens"] == 4096

    configured = AnthropicClient(
        "https://api.anthropic.com",
        "sk",
        "claude-3",
        5,
        temperature=0.7,
        max_tokens=1234,
        transport=transport,
    )
    configured.complete([{"role": "user", "content": "hi"}])
    assert captured[-1]["payload"]["temperature"] == 0.7
    assert captured[-1]["payload"]["max_tokens"] == 1234

    configured.complete([{"role": "user", "content": "hi"}], max_tokens=1)
    assert captured[-1]["payload"]["max_tokens"] == 1


def test_anthropic_client_refuses_thinking_and_reasoning_effort():
    def handler(request):
        raise AssertionError("no request expected")

    transport = httpx.MockTransport(handler)
    with pytest.raises(ValueError, match="thinking"):
        AnthropicClient(
            "https://api.anthropic.com",
            "sk",
            "claude-3",
            5,
            thinking=True,
            transport=transport,
        )
    with pytest.raises(ValueError, match="thinking"):
        AnthropicClient(
            "https://api.anthropic.com",
            "sk",
            "claude-3",
            5,
            reasoning_effort="high",
            transport=transport,
        )
    # #330 retired the reserved stream seat: ``complete`` is the adapter's only
    # path, and it still runs (the thinking refusals above stay the guard).
    captured: List[Dict[str, Any]] = []
    answered = AnthropicClient(
        "https://api.anthropic.com",
        "sk",
        "claude-3",
        5,
        transport=_anthropic_capture(captured),
    ).complete([{"role": "user", "content": "hi"}])
    assert answered.content == "hello"


def test_anthropic_client_requires_a_key():
    with pytest.raises(ValueError, match="no API key"):
        AnthropicClient("https://api.anthropic.com", "", "claude-3", 5)


@pytest.mark.parametrize(
    "status, fragment",
    [(401, "认证失败"), (403, "认证失败"), (429, "限流"), (400, "请求被拒绝"), (500, "服务错误")],
)
def test_anthropic_http_errors_are_readable_and_never_echo_the_key(status, fragment):
    def handler(request):
        return httpx.Response(status, json={"error": {"message": "bad"}})

    client = AnthropicClient(
        "https://api.anthropic.com",
        "sk-secret",
        "claude-3",
        5,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(RuntimeError) as excinfo:
        client.complete([{"role": "user", "content": "hi"}])
    message = str(excinfo.value)
    assert fragment in message
    assert "sk-secret" not in message


def test_anthropic_timeout_connection_and_bad_json_are_readable():
    def timeout_handler(request):
        raise httpx.TimeoutException("timed out")

    timeout_client = AnthropicClient(
        "https://api.anthropic.com",
        "sk-secret",
        "claude-3",
        5,
        transport=httpx.MockTransport(timeout_handler),
    )
    with pytest.raises(RuntimeError, match="超时"):
        timeout_client.complete([{"role": "user", "content": "hi"}])

    # No configured timeout must not render as "(Nones)".
    no_budget_client = AnthropicClient(
        "https://api.anthropic.com",
        "sk-secret",
        "claude-3",
        transport=httpx.MockTransport(timeout_handler),
    )
    with pytest.raises(RuntimeError) as excinfo:
        no_budget_client.complete([{"role": "user", "content": "hi"}])
    assert "None" not in str(excinfo.value)

    def connect_handler(request):
        raise httpx.ConnectError("refused")

    connect_client = AnthropicClient(
        "https://api.anthropic.com",
        "sk-secret",
        "claude-3",
        5,
        transport=httpx.MockTransport(connect_handler),
    )
    with pytest.raises(RuntimeError, match="无法连接"):
        connect_client.complete([{"role": "user", "content": "hi"}])

    def html_handler(request):
        return httpx.Response(200, text="<html>nope</html>")

    bad_json_client = AnthropicClient(
        "https://api.anthropic.com",
        "sk-secret",
        "claude-3",
        5,
        transport=httpx.MockTransport(html_handler),
    )
    with pytest.raises(RuntimeError, match="合法 JSON"):
        bad_json_client.complete([{"role": "user", "content": "hi"}])


def test_anthropic_client_rejects_unsupported_input_shapes():
    def handler(request):
        raise AssertionError("no request expected")

    client = AnthropicClient(
        "https://api.anthropic.com", "sk", "claude-3", 5, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ValueError, match="arguments are not valid JSON"):
        client.complete(
            [
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "function": {"name": "write", "arguments": "{bad"},
                        }
                    ],
                }
            ]
        )
    with pytest.raises(ValueError, match="unsupported role"):
        client.complete([{"role": "toolx", "content": "hi"}])
    with pytest.raises(ValueError, match="tool_call_id"):
        client.complete([{"role": "tool", "content": "hi"}])
    with pytest.raises(ValueError, match="function.name"):
        client.complete(
            [{"role": "user", "content": "hi"}],
            tools=[{"type": "function", "function": {}}],
        )


def test_supported_protocols_have_offline_clients():
    assert set(SUPPORTED_PROTOCOLS) == set(IMPLEMENTED_PROTOCOLS)
    for protocol in IMPLEMENTED_PROTOCOLS:
        client = build_llm_client(
            protocol=protocol,
            base_url="https://gw.test/v1",
            model="m",
            key="sk-x",
            timeout=5,
        )
        assert client.protocol == protocol


def test_protocol_gate_rejects_missing_and_unknown_implementation(monkeypatch):
    monkeypatch.setattr(model_store_module, "IMPLEMENTED_PROTOCOLS", (PROTOCOL_OPENAI,))
    with pytest.raises(ValueError, match="协议尚未实现"):
        model_store_module.require_implemented_protocol(PROTOCOL_ANTHROPIC)
    with pytest.raises(ValueError, match="不支持的协议"):
        model_store_module.require_implemented_protocol("unknown-proto")


@pytest.mark.parametrize(
    "arguments, expected",
    [
        ("{bad", {}),
        ("[]", {}),
        ("null", {}),
        ("123", {}),
        ('{"path":"a.txt"}', {"path": "a.txt"}),
    ],
)
def test_openai_tool_call_arguments_normalize_to_objects(
    monkeypatch, arguments, expected
):
    client = OpenAICompatibleClient("https://gw.test/v1", "sk-test", "m")
    tool_call = SimpleNamespace(
        id="c1",
        function=SimpleNamespace(name="write", arguments=arguments),
    )
    _stub_completion(
        monkeypatch,
        client,
        SimpleNamespace(content="", tool_calls=[tool_call]),
    )

    assert client.complete([]).tool_calls == [
        {"id": "c1", "name": "write", "arguments": expected}
    ]


# ── D-36: OpenAI 兼容路径的参数映射（extra_body 透传） ──
def test_openai_client_forwards_d36_params_through_extra_body(monkeypatch):
    import openai

    captured: List[Dict[str, Any]] = []

    def _create(**kwargs):
        captured.append(kwargs)
        message = SimpleNamespace(content="ok", tool_calls=None, reasoning_content="")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message)], model_dump=lambda: {}
        )

    def _fake_openai(**kwargs):
        return SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=_create))
        )

    monkeypatch.setattr(openai, "OpenAI", _fake_openai)

    configured = OpenAICompatibleClient(
        "https://gw.test/v1",
        "sk-test",
        "m",
        timeout=5,
        temperature=0.7,
        max_tokens=256,
        thinking=True,
        reasoning_effort="high",
    )
    configured.complete([{"role": "user", "content": "hi"}])
    payload = captured[-1]
    assert payload["temperature"] == 0.7
    assert payload["max_tokens"] == 256
    assert payload["extra_body"] == {"thinking": True, "reasoning_effort": "high"}

    default = OpenAICompatibleClient("https://gw.test/v1", "sk-test", "m", timeout=5)
    default.complete([{"role": "user", "content": "hi"}])
    default_payload = captured[-1]
    assert default_payload["temperature"] == 0.2
    assert "max_tokens" not in default_payload
    assert "extra_body" not in default_payload

    # Per-call kwargs win for every D-36 knob, not only temperature/max_tokens.
    configured.complete(
        [{"role": "user", "content": "hi"}],
        thinking=False,
        reasoning_effort="low",
    )
    assert captured[-1]["extra_body"] == {"thinking": False, "reasoning_effort": "low"}


# ── PR #298 返工：thinking=False / max_tokens=None / 连续同角色消息 ──
def test_anthropic_client_treats_thinking_false_as_off():
    captured: List[Dict[str, Any]] = []
    client = build_llm_client(
        protocol=PROTOCOL_ANTHROPIC,
        base_url="https://api.anthropic.com",
        model="claude-3",
        key="sk",
        thinking=False,
        transport=_anthropic_capture(captured),
    )
    assert isinstance(client, AnthropicClient)
    client.complete([{"role": "user", "content": "hi"}])

    payload = captured[-1]["payload"]
    assert "thinking" not in payload
    assert "reasoning_effort" not in payload


def test_anthropic_client_falls_back_when_per_call_max_tokens_is_none():
    captured: List[Dict[str, Any]] = []
    client = AnthropicClient(
        "https://api.anthropic.com",
        "sk",
        "claude-3",
        5,
        transport=_anthropic_capture(captured),
    )
    client.complete([{"role": "user", "content": "hi"}], max_tokens=None)
    assert captured[-1]["payload"]["max_tokens"] == 4096


def test_anthropic_client_keeps_consecutive_same_role_messages():
    """Plan notes can produce user, assistant, user, user; mapping must not crash.

    Anthropic's API merges consecutive same-role turns server-side; this pins
    our client-side behaviour (one message per input, no local merging).
    """
    captured: List[Dict[str, Any]] = []
    client = AnthropicClient(
        "https://api.anthropic.com",
        "sk",
        "claude-3",
        5,
        transport=_anthropic_capture(captured),
    )
    client.complete(
        [
            {"role": "user", "content": "plan this"},
            {"role": "assistant", "content": "plan"},
            {"role": "user", "content": "next"},
            {"role": "user", "content": "again"},
        ]
    )
    roles = [message["role"] for message in captured[-1]["payload"]["messages"]]
    assert roles == ["user", "assistant", "user", "user"]
