from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
import os
import sys
import threading
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import get_settings
from app.db import DbConnection, db_session

_ALLOWED_DISCORD_HOSTS = frozenset(
    {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"}
)
_COLOR_OK = 0x2E7D32
_COLOR_ALERT = 0xC62828
_TRANSIENT_HEALTH_STATUSES = frozenset({502, 503, 504})
_COLD_START_THRESHOLD_SECONDS = 3.0


def validate_discord_webhook_url(url: str) -> str:
    """Validate an HTTPS Discord webhook URL to prevent SSRF or malformed targets."""
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("Discord webhook URL is empty.")

    parsed = urlparse(cleaned)
    if parsed.scheme != "https":
        raise ValueError("Discord webhook URL must use HTTPS.")
    if parsed.username or parsed.password:
        raise ValueError("Discord webhook URL must not contain credentials.")
    if parsed.port not in (None, 443):
        raise ValueError("Discord webhook URL must not specify a custom port.")
    if parsed.query or parsed.fragment:
        raise ValueError("Discord webhook URL must not contain query parameters or fragments.")

    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_DISCORD_HOSTS:
        raise ValueError("Discord webhook URL host is not an official Discord domain.")

    segments = [seg for seg in parsed.path.split("/") if seg]
    if len(segments) < 4 or segments[0] != "api" or segments[1] != "webhooks":
        raise ValueError("Discord webhook URL must use /api/webhooks/<id>/<token>.")

    return cleaned


def send_discord_embed(
    webhook_url: str,
    embed: dict[str, Any],
    *,
    timeout: float = 5.0,
) -> bool:
    """Post a single Discord embed to a validated webhook without raising on network errors."""
    try:
        safe_url = validate_discord_webhook_url(webhook_url)
        resp = httpx.post(safe_url, json={"embeds": [embed]}, timeout=timeout)
    except (httpx.HTTPError, ValueError):
        return False
    return 200 <= resp.status_code < 300


# shortcut: in-memory 5-min dedupe resets on Render restarts, upgrade to Sentry free tier if repeat alerts or frontend JS errors matter
class ErrorAlertLimiter:
    """Thread-safe cooldown limiter keyed by (method, route_path, exc_name)."""

    def __init__(
        self,
        cooldown_seconds: float = 300.0,
        max_entries: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cooldown = cooldown_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        self._seen: dict[tuple[str, str, str], float] = {}

    def allow(self, key: tuple[str, str, str]) -> bool:
        now = self._clock()
        with self._lock:
            last = self._seen.get(key)
            if last is not None and (now - last) < self._cooldown:
                return False

            if len(self._seen) >= self._max_entries:
                expired = [k for k, ts in self._seen.items() if (now - ts) >= self._cooldown]
                for k in expired:
                    del self._seen[k]
                if len(self._seen) >= self._max_entries:
                    oldest_key = min(self._seen, key=lambda k: self._seen[k])
                    del self._seen[oldest_key]

            self._seen[key] = now
            return True

    def reset(self) -> None:
        with self._lock:
            self._seen.clear()


_error_limiter = ErrorAlertLimiter()


def report_unhandled_error(
    webhook_url: str,
    *,
    method: str,
    route_path: str,
    exc_name: str,
    limiter: ErrorAlertLimiter = _error_limiter,
) -> bool:
    """Send a strictly PII-free 500 alert embed for an unhandled backend exception."""
    if not webhook_url.strip():
        return False
    key = (method.upper(), route_path or "unknown", exc_name or "Exception")
    if not limiter.allow(key):
        return False

    embed = {
        "title": "Àjọfún API 500 Error",
        "color": _COLOR_ALERT,
        "description": (
            f"**Route:** `{key[0]} {key[1]}`\n"
            f"**Status:** `500`\n"
            f"**Error:** `{key[2]}`"
        ),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    return send_discord_embed(webhook_url, embed, timeout=2.0)


def _pct(part: int, total: int) -> float:
    return round((100.0 * part) / total, 1) if total > 0 else 0.0


def collect_aggregate_metrics(db: DbConnection) -> dict[str, int | float]:
    """Query strictly aggregate counts (never names, emails, wishlists, messages, or pairings)."""
    with db.cursor() as cur:
        cur.execute(
            """
            WITH exchange_stats AS (
              SELECT
                e.id,
                e.organizer_id,
                e.status,
                e.created_at,
                e.drawn_at,
                (SELECT COUNT(*)::int FROM public.participants p WHERE p.exchange_id = e.id) AS participant_count,
                (SELECT COUNT(*)::int FROM public.assignments a WHERE a.exchange_id = e.id) AS assignment_count,
                (SELECT COUNT(*)::int FROM public.assignments a WHERE a.exchange_id = e.id AND a.revealed_at IS NOT NULL) AS revealed_count,
                (SELECT COUNT(*)::int FROM public.anonymous_messages m WHERE m.exchange_id = e.id) AS message_count,
                (SELECT COUNT(*)::int FROM public.thank_you_notes t WHERE t.exchange_id = e.id) AS thank_you_count
              FROM public.exchanges e
            )
            SELECT
              COUNT(*)::int AS exchanges_total,
              COUNT(*) FILTER (WHERE status = 'open')::int AS exchanges_open,
              COUNT(*) FILTER (WHERE status = 'drawn')::int AS exchanges_drawn,
              COUNT(*) FILTER (WHERE status = 'completed')::int AS exchanges_completed,
              COUNT(*) FILTER (WHERE participant_count >= 3)::int AS exchanges_3plus,
              COUNT(*) FILTER (WHERE created_at >= now() - interval '7 days')::int AS exchanges_created_7d,
              COUNT(*) FILTER (WHERE drawn_at >= now() - interval '7 days')::int AS exchanges_drawn_7d,
              COUNT(DISTINCT organizer_id)::int AS hosts_total,
              COALESCE(SUM(assignment_count), 0)::int AS assignments_total,
              COALESCE(SUM(revealed_count), 0)::int AS assignments_revealed,
              COUNT(*) FILTER (WHERE status IN ('drawn', 'completed') AND message_count > 0)::int AS qa_active_exchanges,
              COALESCE(SUM(thank_you_count), 0)::int AS thank_you_total
            FROM exchange_stats
            """
        )
        ex_row = cur.fetchone() or {}

        cur.execute(
            """
            SELECT
              COUNT(*)::int AS participants_total,
              COUNT(*) FILTER (WHERE p.joined_at >= now() - interval '7 days')::int AS participants_joined_7d,
              COUNT(*) FILTER (WHERE jsonb_array_length(p.wishlist_items) > 0)::int AS participants_with_wishlist,
              (
                SELECT COUNT(DISTINCT p2.user_id)::int
                FROM public.participants p2
                JOIN public.exchanges e_joined
                  ON e_joined.id = p2.exchange_id AND e_joined.organizer_id <> p2.user_id
                JOIN public.exchanges e_hosted
                  ON e_hosted.organizer_id = p2.user_id AND e_hosted.created_at > p2.joined_at
              ) AS guests_became_hosts
            FROM public.participants p
            """
        )
        part_row = cur.fetchone() or {}

        cur.execute('SELECT (to_regclass(\'neon_auth."user"\') IS NOT NULL) AS has_users')
        has_users_row = cur.fetchone() or {}
        if has_users_row.get("has_users"):
            cur.execute(
                """
                SELECT
                  COUNT(*)::int AS users_total,
                  COUNT(*) FILTER (WHERE "emailVerified" = true)::int AS users_verified
                FROM neon_auth."user"
                """
            )
            user_row = cur.fetchone() or {}
        else:
            user_row = {"users_total": 0, "users_verified": 0}

    exchanges_total = int(ex_row.get("exchanges_total", 0) or 0)
    exchanges_drawn = int(ex_row.get("exchanges_drawn", 0) or 0)
    exchanges_completed = int(ex_row.get("exchanges_completed", 0) or 0)
    drawn_or_completed = exchanges_drawn + exchanges_completed
    assignments_total = int(ex_row.get("assignments_total", 0) or 0)
    assignments_revealed = int(ex_row.get("assignments_revealed", 0) or 0)
    qa_active_exchanges = int(ex_row.get("qa_active_exchanges", 0) or 0)
    thank_you_total = int(ex_row.get("thank_you_total", 0) or 0)

    participants_total = int(part_row.get("participants_total", 0) or 0)
    participants_with_wishlist = int(part_row.get("participants_with_wishlist", 0) or 0)
    users_total = int(user_row.get("users_total", 0) or 0)
    users_verified = int(user_row.get("users_verified", 0) or 0)

    return {
        "users_total": users_total,
        "users_verified": users_verified,
        "verified_pct": _pct(users_verified, users_total),
        "hosts_total": int(ex_row.get("hosts_total", 0) or 0),
        "guests_became_hosts": int(part_row.get("guests_became_hosts", 0) or 0),
        "participants_total": participants_total,
        "participants_joined_7d": int(part_row.get("participants_joined_7d", 0) or 0),
        "participants_with_wishlist": participants_with_wishlist,
        "wishlist_fill_pct": _pct(participants_with_wishlist, participants_total),
        "exchanges_total": exchanges_total,
        "exchanges_open": int(ex_row.get("exchanges_open", 0) or 0),
        "exchanges_drawn": exchanges_drawn,
        "exchanges_completed": exchanges_completed,
        "exchanges_3plus": int(ex_row.get("exchanges_3plus", 0) or 0),
        "exchanges_created_7d": int(ex_row.get("exchanges_created_7d", 0) or 0),
        "exchanges_drawn_7d": int(ex_row.get("exchanges_drawn_7d", 0) or 0),
        "assignments_total": assignments_total,
        "assignments_revealed": assignments_revealed,
        "qa_active_exchanges": qa_active_exchanges,
        "thank_you_total": thank_you_total,
        "drawn_rate_pct": _pct(drawn_or_completed, exchanges_total),
        "reveal_rate_pct": _pct(assignments_revealed, assignments_total),
        "qa_adoption_pct": _pct(qa_active_exchanges, drawn_or_completed),
        "thank_you_rate_pct": _pct(thank_you_total, assignments_revealed),
    }


def check_health_url(
    health_url: str,
    *,
    timeout: float = 45.0,
    max_attempts: int = 3,
    retry_delay: float = 5.0,
    cold_start_threshold: float = _COLD_START_THRESHOLD_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[bool, str]:
    """Ping a backend /api/health URL with cold-start tolerance and specific failure diagnostics."""
    cleaned = health_url.strip()
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    is_local_http = parsed.scheme == "http" and host in {"localhost", "127.0.0.1"}
    if parsed.scheme != "https" and not is_local_http:
        return False, "DOWN (invalid health URL)"

    attempts = max(1, max_attempts)
    overall_started = clock()

    for attempt in range(1, attempts + 1):
        attempt_started = clock()
        try:
            resp = httpx.get(cleaned, timeout=timeout, follow_redirects=False)
        except httpx.TimeoutException:
            if attempt < attempts:
                sleep(retry_delay)
                continue
            elapsed_s = max(1, round(clock() - overall_started))
            return False, f"DOWN (timed out after {elapsed_s}s)"
        except httpx.ConnectError:
            if attempt < attempts:
                sleep(retry_delay)
                continue
            return False, "DOWN (DNS/connection failed)"
        except httpx.HTTPError as exc:
            if attempt < attempts:
                sleep(retry_delay)
                continue
            return False, f"DOWN ({type(exc).__name__})"

        if resp.status_code in _TRANSIENT_HEALTH_STATUSES:
            if attempt < attempts:
                sleep(retry_delay)
                continue
            return False, f"DOWN (HTTP {resp.status_code} after {attempts} attempts)"

        if resp.status_code != 200:
            if 300 <= resp.status_code < 400:
                return False, f"DOWN (HTTP {resp.status_code} redirect)"
            return False, f"DOWN (HTTP {resp.status_code})"

        try:
            body = resp.json()
        except ValueError:
            return False, "DOWN (non-JSON response)"

        if not isinstance(body, dict) or body.get("status") != "ok":
            return False, "DOWN (bad payload)"

        attempt_elapsed = clock() - attempt_started
        if attempt == 1 and attempt_elapsed < cold_start_threshold:
            return True, f"OK ({int(attempt_elapsed * 1000)}ms)"

        cold_s = clock() - overall_started
        warm_started = clock()
        try:
            warm_resp = httpx.get(cleaned, timeout=10.0, follow_redirects=False)
            warm_ms = int((clock() - warm_started) * 1000)
            if warm_resp.status_code == 200:
                warm_body = warm_resp.json()
                if isinstance(warm_body, dict) and warm_body.get("status") == "ok":
                    return True, f"OK (cold start {cold_s:.1f}s, warm {warm_ms}ms)"
        except (httpx.HTTPError, ValueError):
            pass

        return True, f"OK (cold start {cold_s:.1f}s)"

    return False, "DOWN (unreachable)"


def format_weekly_digest_embed(
    metrics: dict[str, int | float],
    *,
    health_status: tuple[bool, str] | None = None,
) -> dict[str, Any]:
    """Build a compact 6-line aggregate Discord embed for weekly product tracking."""
    drawn_total = int(metrics["exchanges_drawn"]) + int(metrics["exchanges_completed"])
    lines = [
        (
            f"**Users:** {metrics['users_total']} "
            f"({metrics['verified_pct']}% verified) · "
            f"**Participants:** {metrics['participants_total']} (+{metrics['participants_joined_7d']} 7d)"
        ),
        (
            f"**Hosts:** {metrics['hosts_total']} · "
            f"**Guest → Host:** {metrics['guests_became_hosts']}"
        ),
        (
            f"**Exchanges:** {metrics['exchanges_total']} total "
            f"({metrics['exchanges_open']} open · {metrics['exchanges_drawn']} drawn · "
            f"{metrics['exchanges_completed']} completed) · "
            f"+{metrics['exchanges_created_7d']} created / +{metrics['exchanges_drawn_7d']} drawn (7d)"
        ),
        (
            f"**Funnel:** {metrics['exchanges_3plus']} ≥3 joined → "
            f"{drawn_total} drawn ({metrics['drawn_rate_pct']}%) → "
            f"{metrics['reveal_rate_pct']}% revealed → "
            f"{metrics['qa_adoption_pct']}% Q&A → "
            f"{metrics['thank_you_rate_pct']}% thank-you"
        ),
        f"**Wishlists:** {metrics['wishlist_fill_pct']}% filled ({metrics['participants_with_wishlist']}/{metrics['participants_total']})",
    ]
    if health_status is not None:
        lines.append(f"**API Health:** {health_status[1]}")

    color = _COLOR_ALERT if (health_status is not None and not health_status[0]) else _COLOR_OK
    return {
        "title": "Àjọfún Weekly Digest",
        "color": color,
        "description": "\n".join(lines),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def run_weekly_digest(
    *,
    webhook_url: str | None = None,
    health_url: str | None = None,
) -> bool:
    """Collect zero-PII aggregate metrics and post the weekly digest embed to Discord."""
    target_webhook = (
        webhook_url if webhook_url is not None else get_settings().discord_webhook_url
    ).strip()
    validate_discord_webhook_url(target_webhook)

    with db_session() as db:
        metrics = collect_aggregate_metrics(db)

    target_health = (
        health_url if health_url is not None else os.getenv("BACKEND_HEALTH_URL", "")
    ).strip()
    health_status = check_health_url(target_health) if target_health else None

    embed = format_weekly_digest_embed(metrics, health_status=health_status)
    return send_discord_embed(target_webhook, embed, timeout=10.0)


if __name__ == "__main__":
    try:
        ok = run_weekly_digest()
    except Exception as exc:
        print(f"Weekly digest failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
    if not ok:
        print("Weekly digest failed: Discord webhook returned non-2xx.", file=sys.stderr)
        sys.exit(1)
