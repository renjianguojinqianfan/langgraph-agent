"""Context token estimation, tool-result eviction and history compression.

Compression preserves OpenAI tool-call pairing and the newest messages. The
default truncate strategy is deterministic and makes no extra LLM calls.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional, Tuple

from ...utils.logging import get_logger

logger = get_logger("agent.context")

PLACEHOLDER_PREFIX = "[上下文已截断：前 "
PLACEHOLDER_SUFFIX = " 步历史已省略]"
# Keep at least one assistant/tool round in compressed history.
_MIN_KEEP_RECENT = 2

Meta = Dict[str, Any]


def _text_units(text: str) -> int:
    if text.isascii():
        return len(text)
    ascii_chars = len(text.encode("ascii", "ignore"))
    return len(text) + 3 * (len(text) - ascii_chars)


def estimate_tokens(messages: List[Dict[str, Any]]) -> int:
    """Estimate OpenAI-style message tokens, counting non-ASCII text conservatively.

    ASCII uses four characters per token; every non-ASCII codepoint costs at least
    one token. Tool-call JSON and per-message overhead are included.
    """
    total_units = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            total_units += _text_units(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    text = part.get("text")
                    if isinstance(text, str):
                        total_units += _text_units(text)
                elif isinstance(part, str):
                    total_units += _text_units(part)
        tool_calls = msg.get("tool_calls")
        if tool_calls:
            try:
                total_units += _text_units(json.dumps(tool_calls, ensure_ascii=False))
            except (TypeError, ValueError, OverflowError, RecursionError):
                total_units += 256 * 4
        total_units += 4
    return max(1, total_units // 4)


EVICT_PLACEHOLDER_PREFIX = "[tool result 已移除"
MESSAGE_PLACEHOLDER_PREFIX = "[消息原文已移除"
NOTE_PREFIXES = (EVICT_PLACEHOLDER_PREFIX, MESSAGE_PLACEHOLDER_PREFIX)
# Protect the newest reply while squeezing an oversized protected band.
_BAND_PROTECT_NEWEST = 1


def _note_ref(trace_ref: str, anchor: str) -> str:
    if not anchor:
        return "无（trace 不落该条原文）"
    if not trace_ref:
        return "无（trace 未开启）"
    # Only tool results have a trace event containing their full text.
    return f"{trace_ref}#{anchor}"


def _note_marker(text: str, *, prefix: str, label: str, ref: str) -> str:
    return f"{prefix} | {label} | 原文 {len(text)} 字符 | 留痕: {ref}]"


def _note_preview(text: str, head_chars: int, tail_chars: int) -> str:
    return (
        f"\n--- 头部预览（前 {head_chars} 字符）---\n{text[:head_chars]}\n"
        f"--- 尾部预览（后 {tail_chars} 字符）---\n"
        f"{text[-tail_chars:] if tail_chars > 0 else ''}"
    )


def _note_form(msg: Dict[str, Any], names: Dict[str, str]) -> Tuple[str, str, str]:
    role = str(msg.get("role") or "unknown")
    if role == "tool":
        call_id = str(msg.get("tool_call_id") or "?")
        return EVICT_PLACEHOLDER_PREFIX, f"工具: {names.get(call_id, '?')}", call_id
    return MESSAGE_PLACEHOLDER_PREFIX, f"消息: {role}", ""


def _squeeze_content(
    content: Any,
    *,
    prefix: str,
    label: str,
    anchor: str,
    trace_ref: str,
    head_chars: int,
    tail_chars: int,
    with_preview: bool,
    allow_marker_only: bool,
) -> Optional[str]:
    """Shrink content one notch, refusing growth and nested notes.

    Only tool results may lose their preview because their full text remains in the trace.
    """
    if not isinstance(content, str) or not content:
        return None
    # Existing notes are never wrapped again.
    if content.startswith(NOTE_PREFIXES):
        if with_preview:
            return None
        header, sep, rest = content.partition("\n")
        if not sep or not rest:
            return None
        return header
    marker = _note_marker(content, prefix=prefix, label=label, ref=_note_ref(trace_ref, anchor))
    preview_fits = int(head_chars) + int(tail_chars) < len(content)
    if with_preview and preview_fits:
        candidate = marker + _note_preview(content, head_chars, tail_chars)
    elif preview_fits or allow_marker_only:
        candidate = marker
    else:
        return None
    # Accept only strict shrinkage so repeated compression cannot loop.
    return candidate if len(candidate) < len(content) else None


def _squeeze_band(
    result: List[Dict[str, Any]],
    budget: int,
    *,
    head: int,
    names: Dict[str, str],
    head_chars: int,
    tail_chars: int,
    trace_ref: str,
) -> int:
    if len(result) <= head or estimate_tokens(result) <= int(budget):
        return 0
    newest = max(head, len(result) - _BAND_PROTECT_NEWEST)
    squeezed_idx: set[int] = set()
    fits = False
    passes = ((True, range(head, newest)), (False, range(len(result) - 1, head - 1, -1)))
    for with_preview, indices in passes:
        for i in indices:
            role = str(result[i].get("role") or "unknown")
            if not with_preview and role != "tool":
                continue
            prefix, label, anchor = _note_form(result[i], names)
            squeezed = _squeeze_content(
                result[i].get("content"),
                prefix=prefix,
                label=label,
                anchor=anchor,
                trace_ref=trace_ref,
                head_chars=head_chars,
                tail_chars=tail_chars,
                with_preview=with_preview,
                # Non-tool previews may be the last remaining copy.
                allow_marker_only=role == "tool",
            )
            if squeezed is None:
                continue
            result[i] = {**result[i], "content": squeezed}
            squeezed_idx.add(i)
            if estimate_tokens(result) <= int(budget):
                fits = True
                break
        if fits:
            break
    return len(squeezed_idx)


def _tool_names_by_call_id(messages: List[Dict[str, Any]]) -> Dict[str, str]:
    names: Dict[str, str] = {}
    for msg in messages:
        if msg.get("role") != "assistant":
            continue
        tool_calls = msg.get("tool_calls")
        if not isinstance(tool_calls, list):
            continue
        for tc in tool_calls:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function")
            name = fn.get("name") if isinstance(fn, dict) else None
            call_id = tc.get("id")
            if isinstance(call_id, str) and isinstance(name, str) and name:
                names[call_id] = name
    return names


def evict_tool_results(
    messages: List[Dict[str, Any]],
    *,
    threshold_chars: int = 4000,
    protect_recent: int = 10,
    head_chars: int = 800,
    tail_chars: int = 400,
    trace_ref: str = "",
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Replace oversized old tool content with a trace pointer and head/tail preview.

    The tool reply itself is retained to preserve OpenAI call/reply pairing.
    """
    if not messages:
        return messages, []

    protect_start = max(0, len(messages) - max(0, int(protect_recent)))
    names = _tool_names_by_call_id(messages)
    out = list(messages)
    evictions: List[Dict[str, Any]] = []
    for i, msg in enumerate(messages):
        if i >= protect_start:
            break
        if msg.get("role") != "tool":
            continue
        content = msg.get("content")
        if not isinstance(content, str) or len(content) <= int(threshold_chars):
            continue
        if content.startswith(NOTE_PREFIXES):
            continue
        if int(head_chars) + int(tail_chars) >= len(content):
            continue
        call_id = str(msg.get("tool_call_id") or "?")
        name = names.get(call_id, "?")
        placeholder = _note_marker(
            content,
            prefix=EVICT_PLACEHOLDER_PREFIX,
            label=f"工具: {name}",
            ref=_note_ref(trace_ref, call_id),
        )
        placeholder += _note_preview(content, head_chars, tail_chars)
        new_msg = dict(msg)
        new_msg["content"] = placeholder
        out[i] = new_msg
        evictions.append(
            {"tool_call_id": call_id, "tool_name": name, "original_chars": len(content)}
        )
    if not evictions:
        return messages, []
    return out, evictions


def _messages_to_text(messages: List[Dict[str, Any]]) -> str:
    parts: List[str] = []
    for msg in messages:
        role = msg.get("role", "unknown")
        content = msg.get("content") or ""
        if isinstance(content, list):
            texts = []
            for part in content:
                if isinstance(part, dict) and part.get("text"):
                    texts.append(part["text"])
                elif isinstance(part, str):
                    texts.append(part)
            content = " ".join(texts)
        line = f"{role}: {content}"
        if msg.get("tool_calls"):
            line += f" [tool_calls: {json.dumps(msg['tool_calls'], ensure_ascii=False)}]"
        parts.append(line)
    return "\n".join(parts)


def summarize_messages(
    llm: Any,
    messages: List[Dict[str, Any]],
    max_tokens: int = 300,
    *,
    redact: Optional[Callable[[str], str]] = None,
    session_id: str = "",
) -> str:
    if not messages:
        return "[无早期消息]"
    text = _messages_to_text(messages)
    budget_chars = max(50, int(max_tokens) * 3)
    prompt = (
        "请将以下 Agent 历史对话压缩为一段中文摘要，保留关键事实、已执行的动作与结果，"
        f"总字数控制在约 {budget_chars} 字以内，不要输出额外说明：\n\n{text}"
    )
    try:
        resp = llm.complete([{"role": "user", "content": prompt}], session_id=session_id)
        summary = (resp.content or "").strip()
        return summary or "[上下文摘要生成失败，已省略早期消息]"
    except Exception as exc:
        detail = redact(str(exc)) if redact is not None else str(exc)
        logger.warning("summarize_messages failed: %s", detail)
        return f"[上下文摘要失败({detail})，已省略早期消息]"


def _safe_cuts(messages: List[Dict[str, Any]]) -> List[bool]:
    """Mark boundaries where no assistant tool call remains unanswered on either side."""
    out: List[bool] = [True]
    balance = 0
    for msg in messages:
        role = msg.get("role")
        if role == "assistant":
            balance += len(msg.get("tool_calls") or [])
        elif role == "tool":
            balance = max(0, balance - 1)
        out.append(balance == 0)
    return out


def _pair_safe_drop(messages: List[Dict[str, Any]], dropped: int) -> int:
    """Retreat a cut until no OpenAI assistant call/tool reply pair is split.

    The protocol forbids either an unanswered reply or an assistant call without its reply.
    """
    safe_cuts = _safe_cuts(messages)
    while dropped > 0:
        if safe_cuts[dropped] and messages[dropped].get("role") != "tool":
            return dropped
        dropped -= 1
    return 0


def _droppable_count(messages: List[Dict[str, Any]], keep_recent: int) -> int:
    keep = max(_MIN_KEEP_RECENT, min(int(keep_recent), len(messages)))
    return max(0, len(messages) - keep)


def _truncate_candidate(
    messages: List[Dict[str, Any]], keep_recent: int
) -> Tuple[List[Dict[str, Any]], int]:
    dropped = _pair_safe_drop(messages, _droppable_count(messages, keep_recent))
    if not dropped:
        return messages, 0
    placeholder = {
        "role": "system",
        "content": f"{PLACEHOLDER_PREFIX}{dropped}{PLACEHOLDER_SUFFIX}",
    }
    return [placeholder, *messages[dropped:]], dropped


def _summarize_candidate(
    messages: List[Dict[str, Any]],
    keep_recent: int,
    llm: Any,
    summary_max_tokens: int,
    redact: Optional[Callable[[str], str]] = None,
    session_id: str = "",
) -> Tuple[List[Dict[str, Any]], int]:
    dropped = _pair_safe_drop(messages, _droppable_count(messages, keep_recent))
    if not dropped:
        return messages, 0
    summary = summarize_messages(
        llm,
        messages[:dropped],
        summary_max_tokens,
        redact=redact,
        session_id=session_id,
    )
    return [{"role": "system", "content": summary}, *messages[dropped:]], dropped


def compress_messages(
    messages: List[Dict[str, Any]],
    budget: int,
    keep_recent: int = 10,
    max_messages: int = 0,
    strategy: str = "truncate",
    llm: Optional[Any] = None,
    summary_max_tokens: int = 300,
    *,
    trace_ref: str = "",
    head_chars: int = 800,
    tail_chars: int = 400,
    redact: Optional[Callable[[str], str]] = None,
    session_id: str = "",
) -> Tuple[List[Dict[str, Any]], Meta]:
    """Compress history when token or count thresholds are exceeded.

    Returns (messages, meta); meta reports compressed, dropped, band_evicted, converged,
    context_tokens, strategy and trigger. Input identity is preserved when unchanged.
    """
    tokens_in = estimate_tokens(messages)
    meta_base: Meta = {
        "compressed": False,
        "dropped": 0,
        "band_evicted": 0,
        "context_tokens": tokens_in,
        "strategy": "truncate",
        "trigger": "none",
        "converged": tokens_in <= int(budget),
    }
    if not messages:
        return messages, meta_base

    over_token = meta_base["context_tokens"] > int(budget)
    over_count = int(max_messages) > 0 and len(messages) > int(max_messages)
    if not (over_token or over_count):
        return messages, meta_base

    meta_base["trigger"] = "token" if over_token else "count"

    if strategy == "summarize" and llm is not None:
        meta_base["strategy"] = "summarize"
        candidate, dropped = _summarize_candidate(
            messages,
            keep_recent,
            llm,
            summary_max_tokens,
            redact=redact,
            session_id=session_id,
        )
    else:
        candidate, dropped = _truncate_candidate(messages, keep_recent)

    band = candidate if candidate is not messages else list(messages)
    band_evicted = _squeeze_band(
        band,
        budget,
        head=1 if dropped else 0,
        names=_tool_names_by_call_id(messages),
        head_chars=head_chars,
        tail_chars=tail_chars,
        trace_ref=trace_ref,
    )
    tokens = estimate_tokens(band)
    if not (dropped or band_evicted):
        return messages, meta_base
    # Token-triggered rounds must strictly reduce size; count-triggered rounds need not.
    if over_token and tokens >= tokens_in:
        return messages, meta_base
    meta = dict(meta_base)
    meta["compressed"] = True
    meta["dropped"] = dropped
    meta["band_evicted"] = band_evicted
    meta["context_tokens"] = tokens
    meta["converged"] = tokens <= int(budget)
    return band, meta
