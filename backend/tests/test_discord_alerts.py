from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import discord_alerts, main as app_main
from app.config import Settings
from app.db import get_db
from app.discord_alerts import (
    ErrorAlertLimiter,
    collect_aggregate_metrics,
    format_daily_digest_embed,
    validate_discord_webhook_url,
)


def test_validate_discord_webhook_url() -> None:
    valid_urls = [
        "https://discord.com/api/webhooks/123456789/abc_DEF-123",
        "https://discordapp.com/api/webhooks/123456789/token",
        "https://ptb.discord.com/api/webhooks/123456789/token",
        "https://canary.discord.com/api/webhooks/123456789/token",
    ]
    for url in valid_urls:
        assert validate_discord_webhook_url(f"  {url}  ") == url

    invalid_urls = [
        "",
        "http://discord.com/api/webhooks/123/abc",
        "https://evil.com/api/webhooks/123/abc",
        "https://discord.com.evil.com/api/webhooks/123/abc",
        "https://discord.com/api/webhooks/123",
        "https://discord.com/not-webhooks/123/abc",
        "https://discord.com/api/webhooks/123/abc?wait=true",
        "https://discord.com/api/webhooks/123/abc#frag",
        "https://user:pass@discord.com/api/webhooks/123/abc",
        "https://discord.com:8443/api/webhooks/123/abc",
    ]
    for bad in invalid_urls:
        with pytest.raises(ValueError):
            validate_discord_webhook_url(bad)


def test_error_alert_limiter_cooldown_and_cap() -> None:
    now = [100.0]
    limiter = ErrorAlertLimiter(cooldown_seconds=300.0, max_entries=2, clock=lambda: now[0])

    k1 = ("GET", "/api/a", "RuntimeError")
    k2 = ("POST", "/api/b", "ValueError")
    k3 = ("GET", "/api/c", "KeyError")

    assert limiter.allow(k1) is True
    assert limiter.allow(k1) is False
    now[0] += 299.0
    assert limiter.allow(k1) is False
    now[0] += 2.0
    assert limiter.allow(k1) is True

    assert limiter.allow(k2) is True
    now[0] += 10.0
    # Adding k3 when at max_entries=2 evicts oldest active entry (k1)
    assert limiter.allow(k3) is True
    assert len(limiter._seen) == 2
    assert k1 not in limiter._seen


def test_format_daily_digest_embed() -> None:
    metrics: dict[str, int | float] = {
        "users_total": 42,
        "users_verified": 38,
        "verified_pct": 90.5,
        "hosts_total": 9,
        "guests_became_hosts": 3,
        "participants_total": 35,
        "participants_joined_24h": 6,
        "participants_with_wishlist": 28,
        "wishlist_fill_pct": 80.0,
        "exchanges_total": 10,
        "exchanges_open": 3,
        "exchanges_drawn": 5,
        "exchanges_completed": 2,
        "exchanges_3plus": 8,
        "exchanges_created_24h": 2,
        "exchanges_drawn_24h": 1,
        "assignments_total": 25,
        "assignments_revealed": 20,
        "qa_active_exchanges": 4,
        "thank_you_total": 10,
        "drawn_rate_pct": 70.0,
        "reveal_rate_pct": 80.0,
        "qa_adoption_pct": 57.1,
        "thank_you_rate_pct": 50.0,
    }

    ok_embed = format_daily_digest_embed(metrics, health_status=(True, "OK (45ms)"))
    assert ok_embed["title"] == "Àjọfún Daily Digest"
    assert ok_embed["color"] == 0x2E7D32
    assert "42 (90.5% verified)" in ok_embed["description"]
    assert "8 ≥3 joined → 7 drawn (70.0%)" in ok_embed["description"]
    assert "API Health:** OK (45ms)" in ok_embed["description"]

    down_embed = format_daily_digest_embed(metrics, health_status=(False, "DOWN (HTTP 503)"))
    assert down_embed["color"] == 0xC62828
    assert "API Health:** DOWN (HTTP 503)" in down_embed["description"]


class _FakeMetricCursor:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self._current: dict[str, Any] | None = None

    def __enter__(self) -> "_FakeMetricCursor":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def execute(self, _query: str, _params: tuple = ()) -> None:
        self._current = self._responses.pop(0) if self._responses else None

    def fetchone(self) -> dict[str, Any] | None:
        return self._current


class _FakeMetricDb:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._cursor = _FakeMetricCursor(responses)

    def cursor(self) -> _FakeMetricCursor:
        return self._cursor


def test_collect_aggregate_metrics_with_and_without_neon_auth_table() -> None:
    ex_row = {
        "exchanges_total": 4,
        "exchanges_open": 1,
        "exchanges_drawn": 2,
        "exchanges_completed": 1,
        "exchanges_3plus": 3,
        "exchanges_created_24h": 1,
        "exchanges_drawn_24h": 1,
        "hosts_total": 3,
        "assignments_total": 10,
        "assignments_revealed": 8,
        "qa_active_exchanges": 2,
        "thank_you_total": 4,
    }
    part_row = {
        "participants_total": 12,
        "participants_joined_24h": 3,
        "participants_with_wishlist": 9,
        "guests_became_hosts": 1,
    }

    db_with_users = _FakeMetricDb(
        [
            ex_row,
            part_row,
            {"has_users": True},
            {"users_total": 20, "users_verified": 17},
        ]
    )
    m1 = collect_aggregate_metrics(db_with_users)  # type: ignore[arg-type]
    assert m1["users_total"] == 20
    assert m1["users_verified"] == 17
    assert m1["verified_pct"] == 85.0
    assert m1["drawn_rate_pct"] == 75.0
    assert m1["reveal_rate_pct"] == 80.0
    assert m1["qa_adoption_pct"] == 66.7
    assert m1["thank_you_rate_pct"] == 50.0
    assert m1["wishlist_fill_pct"] == 75.0
    assert m1["guests_became_hosts"] == 1

    db_without_users = _FakeMetricDb([ex_row, part_row, {"has_users": False}])
    m2 = collect_aggregate_metrics(db_without_users)  # type: ignore[arg-type]
    assert m2["users_total"] == 0
    assert m2["users_verified"] == 0
    assert m2["verified_pct"] == 0.0


def test_unhandled_500_sends_pii_free_discord_alert_and_4xx_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    discord_alerts._error_limiter.reset()
    sent_embeds: list[tuple[str, dict[str, Any]]] = []

    def fake_send(webhook_url: str, embed: dict[str, Any], *, timeout: float = 5.0) -> bool:
        sent_embeds.append((webhook_url, embed))
        return True

    webhook = "https://discord.com/api/webhooks/123456789/test-token"
    monkeypatch.setattr(discord_alerts, "send_discord_embed", fake_send)
    monkeypatch.setattr(
        app_main,
        "get_settings",
        lambda: Settings(discord_webhook_url=webhook),
    )

    app = app_main.create_app()

    @app.get("/api/test-boom/{secret_code}")
    def boom(secret_code: str) -> dict[str, str]:
        raise RuntimeError(f"leak alice@example.com {secret_code}")

    class _EmptyCursor:
        def __enter__(self) -> "_EmptyCursor":
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def execute(self, *_args: Any) -> None:
            return None

        def fetchone(self) -> None:
            return None

    class _EmptyDb:
        def cursor(self) -> _EmptyCursor:
            return _EmptyCursor()

        @contextmanager
        def transaction(self) -> Generator[None, None, None]:
            yield

    def override_db() -> Generator[_EmptyDb, None, None]:
        yield _EmptyDb()

    app.dependency_overrides[get_db] = override_db

    try:
        client = TestClient(app, raise_server_exceptions=False)

        resp1 = client.get("/api/test-boom/SECRET123")
        assert resp1.status_code == 500
        assert resp1.json() == {"detail": "Internal server error."}
        assert len(sent_embeds) == 1

        # Second identical 500 within cooldown is deduped
        resp2 = client.get("/api/test-boom/SECRET123")
        assert resp2.status_code == 500
        assert len(sent_embeds) == 1

        url, embed = sent_embeds[0]
        assert url == webhook
        assert embed["color"] == 0xC62828
        assert "/api/test-boom/{secret_code}" in embed["description"]
        assert "RuntimeError" in embed["description"]
        assert "SECRET123" not in embed["description"]
        assert "alice@example.com" not in embed["description"]

        # 404 responses must not trigger 500 alerts
        not_found = client.get("/api/invites/NOPE")
        assert not_found.status_code == 404
        assert len(sent_embeds) == 1
    finally:
        app.dependency_overrides.clear()
        discord_alerts._error_limiter.reset()
