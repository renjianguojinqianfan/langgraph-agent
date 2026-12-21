"""Tool registry and capability-assembled tool face.

Tools register their *class* (keyed by ``name``) via the :func:`register`
decorator. Registration alone does not mount a tool into the Agent: the
capability-package assembler decides the active tool face (ADR 0012), and
:func:`build_tools` instantiates only the enabled names with the current
:class:`~backend.config.Settings`. Adding a tool therefore requires a
``BaseTool`` subclass with ``@register`` plus a declaration in the
capability-package manifest.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Type

from ...config import Settings
from ...utils.logging import get_logger
from .base import BaseTool

logger = get_logger("tool.registry")

_REGISTRY: Dict[str, Type[BaseTool]] = {}


def register(cls: Type[BaseTool]) -> Type[BaseTool]:
    """Class decorator that registers a tool by its ``name``.

    If another tool with the same ``name`` is already registered, the first one
    wins and a warning is logged (the new class is still returned so chained
    usage keeps working, but it is *not* installed into the registry).
    """
    if not cls.name:
        raise ValueError(f"Tool {cls.__name__} must define a non-empty `name`.")
    existing = _REGISTRY.get(cls.name)
    if existing is not None:
        logger.warning(
            "Tool name %r already registered by %s; keeping the existing one "
            "(new %s ignored).",
            cls.name,
            existing.__name__,
            cls.__name__,
        )
        return cls
    _REGISTRY[cls.name] = cls
    return cls


def get_tool(name: str) -> Type[BaseTool] | None:
    cls = _REGISTRY.get(name)
    return cls


def list_tools() -> List[Type[BaseTool]]:
    return list(_REGISTRY.values())


def build_tools(
    settings: Settings, *, names: Optional[Iterable[str]] = None
) -> List[BaseTool]:
    """Instantiate registered tools, optionally restricted to `names`.

    `names=None` keeps the pre-#67 behaviour (every registered tool); the
    capability-package assembler passes the enabled-package name set so a
    disabled package is **never constructed** (D-55 "真关").
    """
    wanted = None if names is None else set(names)
    return [
        cls(settings)
        for name, cls in _REGISTRY.items()
        if wanted is None or name in wanted
    ]


def build_tool_schemas(
    settings: Settings, *, names: Optional[Iterable[str]] = None
) -> List[Dict[str, Any]]:
    """OpenAI-compatible function schemas for the built tool face."""
    return [tool.to_openai_schema() for tool in build_tools(settings, names=names)]
