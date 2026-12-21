"""Keep ``.env.example`` honest about every :class:`Settings` field.

A setting that exists only in code is invisible in the sample file; one that
exists only in the sample file is a lie. The sample also documents optional
values as commented assignments on purpose, so both active and commented
``key=`` lines count as documented. ``llm_api_key`` is the exception that must
stay active and blank: the key belongs in the environment or the pasted
credentials file, never in a sample default.
"""

from __future__ import annotations

import re
from pathlib import Path

from backend.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_EXAMPLE = REPO_ROOT / ".env.example"

_ACTIVE_ASSIGNMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_COMMENTED_ASSIGNMENT = re.compile(r"^#\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


def _documented_keys(text: str, field_names: set[str]) -> dict[str, str]:
    """Return every documented key -> raw value (active wins over commented)."""
    documented: dict[str, str] = {}
    for line in text.splitlines():
        match = _ACTIVE_ASSIGNMENT.match(line)
        if match:
            documented[match.group(1)] = match.group(2)
            continue
        match = _COMMENTED_ASSIGNMENT.match(line)
        if match and match.group(1) in field_names:
            documented.setdefault(match.group(1), match.group(2))
    return documented


def test_parser_sees_active_and_commented_assignments() -> None:
    text = "active=1\n# optional=2\n# prose = not a setting\n"
    assert _documented_keys(text, {"active", "optional"}) == {
        "active": "1",
        "optional": "2",
    }


def test_env_example_documents_every_settings_field() -> None:
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    documented = _documented_keys(text, set(Settings.model_fields))
    missing = sorted(set(Settings.model_fields) - set(documented))
    unknown = sorted(set(documented) - set(Settings.model_fields))
    assert not missing, f".env.example does not document: {missing}"
    assert not unknown, f".env.example documents non-Settings keys: {unknown}"


def test_env_example_keeps_the_llm_key_blank() -> None:
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    documented = _documented_keys(text, set(Settings.model_fields))
    assert documented["llm_api_key"].strip() == ""
