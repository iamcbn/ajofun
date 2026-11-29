import json
from pathlib import Path
from typing import Any

import pytest

from app.identity_guard import check_identity_leak

_VECTORS_PATH = Path(__file__).parent / "fixtures" / "identity_guard_vectors.json"
_GROUPS: list[dict[str, Any]] = json.loads(_VECTORS_PATH.read_text(encoding="utf-8"))["groups"]


@pytest.mark.parametrize("group", _GROUPS, ids=[g["name"] for g in _GROUPS])
def test_identity_guard_vectors(group: dict[str, Any]) -> None:
    sender = group["sender"]
    expect_blocked = group["expect_blocked"]
    for msg in group["messages"]:
        res = check_identity_leak(msg, **sender)
        if expect_blocked:
            assert res.blocked, f"Expected identity leak to be blocked: {msg!r}"
            assert res.reason
        else:
            assert not res.blocked, f"Unexpectedly blocked normal question: {msg!r} ({res.reason})"
