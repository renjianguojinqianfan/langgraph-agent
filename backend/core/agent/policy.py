"""Settings-backed danger rules enforced by one read-only tool-call hook.

A match refuses the call without changing arguments and returns {block, reason}
as its tool result. Invalid rules warn and are ignored; an empty table blocks nothing.
"""

from __future__ import annotations

import fnmatch
import json
import re
from dataclasses import dataclass
from typing import Any, Iterator, Mapping, Optional, Sequence, Tuple

from ...config import Settings
from ...utils.logging import get_logger

logger = get_logger("agent.policy")


def _string_leaves(value: Any) -> Iterator[str]:
    """Yield argument string leaves, including numeric and boolean text; keys are excluded."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, (int, float)):
        yield str(value)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _string_leaves(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _string_leaves(item)


@dataclass(frozen=True)
class BlockRule:
    """A tool-name glob and optional case-insensitive argument-text regex.

    Omitting pattern blocks every call to the matching tool.
    """

    tool: str
    pattern: Optional["re.Pattern[str]"]
    reason: Optional[str]

    def matches(self, tool_name: str, args: Mapping[str, Any]) -> bool:
        if not fnmatch.fnmatchcase(tool_name, self.tool):
            return False
        if self.pattern is None:
            return True
        return any(self.pattern.search(leaf) for leaf in _string_leaves(args))


def _compile(rule: Any) -> Optional[BlockRule]:
    if not isinstance(rule, dict):
        logger.warning("policy_rules entry is not an object; ignored: %r", rule)
        return None
    tool = str(rule.get("tool") or "").strip()
    if not tool:
        logger.warning("policy_rules entry without a 'tool'; ignored: %r", rule)
        return None
    pattern: Optional[re.Pattern[str]] = None
    raw_pattern = rule.get("pattern")
    if raw_pattern:
        try:
            pattern = re.compile(str(raw_pattern), re.IGNORECASE)
        except (re.error, OverflowError):
            logger.warning("policy_rules pattern is not a valid regex; rule ignored: %r", rule)
            return None
    return BlockRule(tool=tool, pattern=pattern, reason=str(rule.get("reason") or "").strip() or None)


def _table_is_explicitly_empty(raw: str) -> bool:
    text = (raw or "").strip()
    if not text:
        return True
    try:
        return json.loads(text) in (None, [])
    except (ValueError, RecursionError):
        return False


class DangerPolicy:
    def __init__(self, rules: Sequence[BlockRule] = ()) -> None:
        self.rules: Tuple[BlockRule, ...] = tuple(rules)

    @classmethod
    def from_settings(cls, settings: Settings) -> "DangerPolicy":
        rules = [
            r for r in (_compile(item) for item in settings.policy_rules_list) if r is not None
        ]
        if not rules and not _table_is_explicitly_empty(settings.policy_rules):
            logger.warning(
                "policy_rules is set but yielded no rule (not a usable JSON array?); "
                "NOTHING is blocked: %r",
                settings.policy_rules,
            )
        return cls(rules)

    def check(self, tool_name: str, args: Mapping[str, Any]) -> Optional[str]:
        """Return the first matching rule's block reason, or None to allow the call.

        The check is read-only and preserves rule order.
        """
        for rule in self.rules:
            if rule.matches(tool_name, args):
                return rule.reason or f"{tool_name} is blocked by policy"
        return None


# Wildcard rule names cannot be checked against dynamic tool faces.
_GLOB_CHARS = frozenset("*?[")


def warn_unmatched_rules(
    rules: Sequence[BlockRule], tool_names: Sequence[str]
) -> Tuple[str, ...]:
    """Warn about exact rule names absent from the mounted tool face and return them.

    Wildcard rules are skipped because dynamic tools cannot be enumerated.
    """
    mounted = tuple(tool_names)
    dead = tuple(
        rule.tool
        for rule in rules
        if not _GLOB_CHARS.intersection(rule.tool)
        and not any(fnmatch.fnmatchcase(name, rule.tool) for name in mounted)
    )
    for rule_name in dead:
        logger.warning(
            "policy rule %r matches none of the %d mounted tool(s); check the "
            "tool name for a typo, or whether that tool is enabled here "
            "(wildcard rules are never checked)",
            rule_name,
            len(mounted),
        )
    return dead
