import asyncio
from collections.abc import Generator
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import ssl
import threading
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from jwt import PyJWTError

from app import auth, web_push
from app.auth import AuthenticatedUser, get_current_user
from app.config import Settings
from app.db import DbConnection, get_db, get_db_session_factory, parse_database_url
from app.main import create_app
from app.qa_realtime import QARealtimeBroker, qa_broker, qa_message_limiter, qa_webhook_limiter
from app.routes import push as push_routes
from app.routes.exchanges import MAX_MESSAGES_PER_THREAD


class FakeCursor:
    def __init__(self, state: dict[str, dict]) -> None:
        self.state = state
        self._result: list[dict] = []

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def execute(self, query: str, params: tuple = ()) -> None:
        normalized_sql = " ".join(query.split())
        self._result = []

        if "FROM public.exchanges e" in normalized_sql and "WHERE upper(e.invite_code) = %s" in normalized_sql:
            code = params[0]
            for ex in self.state["exchanges"].values():
                if ex["invite_code"].upper() == code:
                    count = sum(1 for p in self.state["participants"].values() if p["exchange_id"] == ex["id"])
                    self._result = [
                        {
                            "exchange_id": ex["id"],
                            "title": ex["title"],
                            "description": ex["description"],
                            "budget_amount": ex["budget_amount"],
                            "currency": ex["currency"],
                            "exchange_date": ex["exchange_date"],
                            "status": ex["status"],
                            "target_participants": ex.get("target_participants"),
                            "participant_count": count,
                        }
                    ]
                    break
            return

        if "SELECT id, status, target_participants FROM public.exchanges WHERE upper(invite_code) = %s" in normalized_sql:
            code = params[0]
            for ex in self.state["exchanges"].values():
                if ex["invite_code"].upper() == code:
                    self._result = [
                        {
                            "id": ex["id"],
                            "status": ex["status"],
                            "target_participants": ex.get("target_participants"),
                        }
                    ]
                    break
            return

        if "SELECT COUNT(*)::int AS participant_count FROM public.participants WHERE exchange_id = %s" in normalized_sql:
            ex_id = params[0]
            count = sum(1 for p in self.state["participants"].values() if p["exchange_id"] == ex_id)
            self._result = [{"participant_count": count}]
            return

        if "SELECT id FROM public.participants WHERE exchange_id = %s AND user_id = %s" in normalized_sql:
            ex_id, uid = params
            for p in self.state["participants"].values():
                if p["exchange_id"] == ex_id and p["user_id"] == uid:
                    self._result = [{"id": p["id"]}]
                    break
            return

        if normalized_sql.startswith("INSERT INTO public.participants"):
            ex_id, uid, display_name, alias, wishlist_json, dislikes, delivery_notes = params
            for p in self.state["participants"].values():
                if p["exchange_id"] == ex_id and p["user_id"] == uid:
                    self._result = []
                    return
            pid = uuid4()
            self.state["participants"][pid] = {
                "id": pid,
                "exchange_id": ex_id,
                "user_id": uid,
                "display_name": display_name,
                "alias": alias,
                "wishlist_items": wishlist_json,
                "dislikes": dislikes,
                "delivery_notes": delivery_notes,
                "joined_at": datetime.now(timezone.utc),
            }
            self._result = [{"id": pid}]
            return

        if "SELECT id, organizer_id, status, target_participants FROM public.exchanges WHERE id = %s" in normalized_sql:
            ex_id = params[0]
            ex = self.state["exchanges"].get(ex_id)
            if ex is not None:
                self._result = [
                    {
                        "id": ex["id"],
                        "organizer_id": ex["organizer_id"],
                        "status": ex["status"],
                        "target_participants": ex.get("target_participants"),
                    }
                ]
            return

        if "SELECT id, user_id FROM public.participants WHERE exchange_id = %s" in normalized_sql:
            ex_id = params[0]
            rows = [
                {"id": p["id"], "user_id": p["user_id"], "joined_at": p["joined_at"]}
                for p in self.state["participants"].values()
                if p["exchange_id"] == ex_id
            ]
            rows.sort(key=lambda r: r["joined_at"])
            self._result = [{"id": r["id"], "user_id": r["user_id"]} for r in rows]
            return

        if "SELECT giver_participant_id, excluded_participant_id FROM public.exclusions WHERE exchange_id = %s" in normalized_sql:
            ex_id = params[0]
            self._result = [
                {
                    "giver_participant_id": r["giver_participant_id"],
                    "excluded_participant_id": r["excluded_participant_id"],
                }
                for r in self.state["exclusions"]
                if r["exchange_id"] == ex_id
            ]
            return

        if "UPDATE public.exchanges SET status = 'drawn'" in normalized_sql:
            ex_id = params[0]
            now = datetime.now(timezone.utc)
            self.state["exchanges"][ex_id]["status"] = "drawn"
            self.state["exchanges"][ex_id]["drawn_at"] = now
            self._result = [{"drawn_at": now}]
            return

        if "DELETE FROM public.anonymous_messages WHERE exchange_id = %s" in normalized_sql:
            ex_id = params[0]
            self.state["anonymous_messages"] = [
                m for m in self.state["anonymous_messages"] if m["exchange_id"] != ex_id
            ]
            return

        if "DELETE FROM public.fun_ratings WHERE exchange_id = %s" in normalized_sql:
            ex_id = params[0]
            self.state["fun_ratings"] = [
                r for r in self.state.get("fun_ratings", []) if r["exchange_id"] != ex_id
            ]
            return

        if "DELETE FROM public.assignments WHERE exchange_id = %s" in normalized_sql:
            ex_id = params[0]
            self.state["assignments"] = [
                a for a in self.state["assignments"] if a["exchange_id"] != ex_id
            ]
            return

        if "UPDATE public.exchanges SET status = 'open', drawn_at = NULL WHERE id = %s" in normalized_sql:
            ex_id = params[0]
            self.state["exchanges"][ex_id]["status"] = "open"
            self.state["exchanges"][ex_id]["drawn_at"] = None
            return

        if "SELECT id, giver_id, recipient_id FROM public.assignments WHERE id = %s AND exchange_id = %s" in normalized_sql:
            asgn_id, ex_id = params
            for asgn in self.state["assignments"]:
                if asgn["id"] == asgn_id and asgn["exchange_id"] == ex_id:
                    self._result = [
                        {
                            "id": asgn["id"],
                            "giver_id": asgn["giver_id"],
                            "recipient_id": asgn["recipient_id"],
                        }
                    ]
                    break
            return

        if "SELECT display_name, alias FROM public.participants WHERE exchange_id = %s AND user_id = %s" in normalized_sql:
            ex_id, uid = params
            for p in self.state["participants"].values():
                if p["exchange_id"] == ex_id and p["user_id"] == uid:
                    self._result = [
                        {
                            "display_name": p["display_name"],
                            "alias": p.get("alias", ""),
                        }
                    ]
                    break
            return

        if "SELECT COUNT(*)::int AS message_count FROM public.anonymous_messages WHERE assignment_id = %s" in normalized_sql:
            asgn_id = params[0]
            count = sum(1 for m in self.state["anonymous_messages"] if m["assignment_id"] == asgn_id)
            self._result = [{"message_count": count}]
            return

        if normalized_sql.startswith("INSERT INTO public.anonymous_messages"):
            ex_id, asgn_id, sender_role, body = params
            row = {
                "id": uuid4(),
                "exchange_id": ex_id,
                "assignment_id": asgn_id,
                "sender_role": sender_role,
                "body": body,
                "created_at": datetime.now(timezone.utc),
            }
            self.state["anonymous_messages"].append(row)
            self._result = [row]
            return

        if normalized_sql.startswith("INSERT INTO public.push_subscriptions"):
            uid, endpoint, p256dh, auth_secret = params
            self.state["push_subscriptions"][endpoint] = {
                "user_id": uid,
                "endpoint": endpoint,
                "p256dh": p256dh,
                "auth": auth_secret,
            }
            return

        if normalized_sql == "DELETE FROM public.push_subscriptions WHERE user_id = %s AND endpoint = %s":
            uid, endpoint = params
            existing = self.state["push_subscriptions"].get(endpoint)
            if existing and existing["user_id"] == uid:
                del self.state["push_subscriptions"][endpoint]
            return

        if normalized_sql == "DELETE FROM public.push_subscriptions WHERE endpoint = ANY(%s)":
            endpoints = set(params[0])
            for ep in endpoints:
                self.state["push_subscriptions"].pop(ep, None)
            return

        if "FROM public.push_subscriptions WHERE user_id = ANY(%s)" in normalized_sql:
            user_ids = set(params[0])
            self._result = [
                {
                    "endpoint": sub["endpoint"],
                    "p256dh": sub["p256dh"],
                    "auth": sub["auth"],
                }
                for sub in self.state["push_subscriptions"].values()
                if sub["user_id"] in user_ids
            ]
            return

        if normalized_sql == "SELECT status FROM public.exchanges WHERE id = %s":
            self._result = [{"status": self.state["exchanges"][params[0]]["status"]}]
            return

        if "FROM public.assignments WHERE exchange_id = %s" in normalized_sql and "COUNT(received_at)" in normalized_sql:
            uid, ex_id = params
            rows = [a for a in self.state["assignments"] if a["exchange_id"] == ex_id]
            self._result = [
                {
                    "total_count": len(rows),
                    "confirmed_count": sum(1 for a in rows if a.get("received_at")),
                    "received": any(a.get("received_at") and a["recipient_id"] == uid for a in rows),
                }
            ]
            return

        if normalized_sql == "SELECT id FROM public.assignments WHERE exchange_id = %s AND recipient_id = %s":
            ex_id, uid = params
            self._result = [
                {"id": a["id"]}
                for a in self.state["assignments"]
                if a["exchange_id"] == ex_id and a["recipient_id"] == uid
            ][:1]
            return

        if normalized_sql.startswith("UPDATE public.assignments SET received_at = now()"):
            ex_id, uid = params
            for a in self.state["assignments"]:
                if a["exchange_id"] == ex_id and a["recipient_id"] == uid and not a.get("received_at"):
                    a["received_at"] = datetime.now(timezone.utc)
            return

        if normalized_sql.startswith("UPDATE public.exchanges e SET status = 'completed'"):
            ex = self.state["exchanges"][params[0]]
            rows = [a for a in self.state["assignments"] if a["exchange_id"] == ex["id"]]
            due = ex["exchange_date"] is not None and ex["exchange_date"] + timedelta(days=7) <= date.today()
            if ex["status"] == "drawn" and (due or all(a.get("received_at") for a in rows)):
                ex["status"] = "completed"
            return

        if "SELECT id, giver_id FROM public.assignments WHERE exchange_id = %s AND recipient_id = %s" in normalized_sql:
            ex_id, uid = params
            for asgn in self.state["assignments"]:
                if asgn["exchange_id"] == ex_id and asgn["recipient_id"] == uid:
                    self._result = [{"id": asgn["id"], "giver_id": asgn["giver_id"]}]
                    break
            return

        if normalized_sql == "SELECT id FROM public.thank_you_notes WHERE assignment_id = %s":
            asgn_id = params[0]
            for note in self.state["thank_you_notes"]:
                if note["assignment_id"] == asgn_id:
                    self._result = [{"id": note["id"]}]
                    break
            return

        if normalized_sql.startswith("INSERT INTO public.thank_you_notes"):
            ex_id, asgn_id, reaction, note = params
            row = {
                "id": uuid4(),
                "exchange_id": ex_id,
                "assignment_id": asgn_id,
                "reaction": reaction,
                "note": note,
                "created_at": datetime.now(timezone.utc),
            }
            self.state["thank_you_notes"].append(row)
            self._result = [row]
            return

        if "UPDATE public.exchanges SET date_reminder_sent_on = CURRENT_DATE" in normalized_sql:
            today = date.today()
            matched = []
            for ex in self.state["exchanges"].values():
                if (
                    ex.get("exchange_date") == today
                    and ex["status"] in ("open", "drawn")
                    and (
                        ex.get("date_reminder_sent_on") is None
                        or ex.get("date_reminder_sent_on") < today
                    )
                ):
                    ex["date_reminder_sent_on"] = today
                    matched.append(
                        {
                            "id": ex["id"],
                            "title": ex["title"],
                            "organizer_id": ex["organizer_id"],
                        }
                    )
            self._result = matched
            return

        if "SELECT id, organizer_id, status, enable_fun_ratings FROM public.exchanges WHERE id = %s" in normalized_sql:
            ex_id = params[0]
            ex = self.state["exchanges"].get(ex_id)
            if ex is not None:
                self._result = [
                    {
                        "id": ex["id"],
                        "organizer_id": ex["organizer_id"],
                        "status": ex["status"],
                        "enable_fun_ratings": ex.get("enable_fun_ratings", False),
                    }
                ]
            return

        if "SELECT id FROM public.fun_ratings WHERE exchange_id = %s AND recipient_user_id = %s" in normalized_sql:
            ex_id, uid = params
            for rating in self.state.get("fun_ratings", []):
                if rating["exchange_id"] == ex_id and rating["recipient_user_id"] == uid:
                    self._result = [{"id": rating["id"]}]
                    break
            return

        if normalized_sql.startswith("INSERT INTO public.fun_ratings"):
            ex_id, uid, stars, banter, vote_compile = params
            row = {
                "id": uuid4(),
                "exchange_id": ex_id,
                "recipient_user_id": uid,
                "stars": stars,
                "banter": banter,
                "vote_compile": vote_compile,
                "created_at": datetime.now(timezone.utc),
            }
            self.state.setdefault("fun_ratings", []).append(row)
            self._result = [row]
            return

        if "FROM public.fun_ratings fr JOIN public.participants p" in normalized_sql:
            ex_id = params[0]
            names_by_user = {
                p["user_id"]: p["display_name"]
                for p in self.state["participants"].values()
                if p["exchange_id"] == ex_id
            }
            rows = [
                {
                    "stars": r["stars"],
                    "banter": r["banter"],
                    "vote_compile": r["vote_compile"],
                    "created_at": r["created_at"],
                    "recipient_name": names_by_user[r["recipient_user_id"]],
                }
                for r in self.state.get("fun_ratings", [])
                if r["exchange_id"] == ex_id and r["recipient_user_id"] in names_by_user
            ]
            rows.sort(key=lambda r: (-int(r["stars"]), r["created_at"]))
            self._result = rows
            return

        if normalized_sql == "SELECT user_id FROM public.participants WHERE exchange_id = %s":
            ex_id = params[0]
            self._result = [
                {"user_id": p["user_id"]}
                for p in self.state["participants"].values()
                if p["exchange_id"] == ex_id
            ]
            return

        raise AssertionError(f"Unhandled fake SQL: {normalized_sql}")

    def executemany(self, query: str, params_seq: list[tuple]) -> None:
        normalized_sql = " ".join(query.split())
        if normalized_sql.startswith("INSERT INTO public.assignments"):
            for ex_id, giver_id, recipient_id in params_seq:
                self.state["assignments"].append(
                    {
                        "id": uuid4(),
                        "exchange_id": ex_id,
                        "giver_id": giver_id,
                        "recipient_id": recipient_id,
                    }
                )
            return
        raise AssertionError(f"Unhandled fake executemany SQL: {normalized_sql}")

    def fetchone(self) -> dict | None:
        return self._result[0] if self._result else None

    def fetchall(self) -> list[dict]:
        return list(self._result)


class FakeConnection:
    def __init__(self, state: dict[str, dict]) -> None:
        self.state = state

    def cursor(self) -> FakeCursor:
        return FakeCursor(self.state)

    @contextmanager
    def transaction(self) -> Generator[None, None, None]:
        yield


@pytest.fixture()
def seeded_env() -> Generator[tuple[TestClient, dict, dict[str, AuthenticatedUser], UUID], None, None]:
    qa_message_limiter.reset()
    qa_webhook_limiter.reset()
    ex_id = UUID("11111111-1111-1111-1111-111111111111")
    organizer = AuthenticatedUser(user_id="user-org", email="org@example.com", name="Organizer")
    guest = AuthenticatedUser(user_id="user-guest", email="guest@example.com", name="Guest")
    active_user = {"current": organizer}

    state: dict = {
        "exchanges": {
            ex_id: {
                "id": ex_id,
                "title": "Design Team Gift Swap",
                "description": "Bring something thoughtful!",
                "budget_amount": Decimal("25.00"),
                "currency": "USD",
                "exchange_date": date(2026, 12, 20),
                "invite_code": "SNOW2026",
                "organizer_id": organizer.user_id,
                "status": "open",
                "enable_fun_ratings": False,
                "target_participants": None,
                "drawn_at": None,
            }
        },
        "participants": {},
        "exclusions": [],
        "assignments": [],
        "anonymous_messages": [],
        "thank_you_notes": [],
        "fun_ratings": [],
        "push_subscriptions": {},
    }

    p1, p2 = uuid4(), uuid4()
    state["participants"][p1] = {
        "id": p1,
        "exchange_id": ex_id,
        "user_id": "user-org",
        "display_name": "Organizer",
        "alias": "",
        "wishlist_items": "[]",
        "dislikes": "",
        "delivery_notes": "",
        "joined_at": datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc),
    }
    state["participants"][p2] = {
        "id": p2,
        "exchange_id": ex_id,
        "user_id": "user-alice",
        "display_name": "Alice",
        "alias": "",
        "wishlist_items": "[]",
        "dislikes": "",
        "delivery_notes": "",
        "joined_at": datetime(2026, 11, 20, 10, 5, tzinfo=timezone.utc),
    }

    app = create_app()
    fake_conn = FakeConnection(state)

    @contextmanager
    def fake_session_factory() -> Generator[FakeConnection, None, None]:
        yield fake_conn

    app.dependency_overrides[get_db] = lambda: fake_conn
    app.dependency_overrides[get_db_session_factory] = lambda: fake_session_factory
    app.dependency_overrides[get_current_user] = lambda: active_user["current"]

    client = TestClient(app)
    users = {"organizer": organizer, "guest": guest, "active": active_user}
    try:
        yield client, state, users, ex_id
    finally:
        qa_message_limiter.reset()
        qa_webhook_limiter.reset()


def test_health(seeded_env) -> None:
    client, *_ = seeded_env
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_invite_preview_returns_non_pii_summary_and_404_unknown(seeded_env) -> None:
    client, _, _, ex_id = seeded_env
    res = client.get("/api/invites/snow2026")
    assert res.status_code == 200
    body = res.json()
    assert body["exchange_id"] == str(ex_id)
    assert body["title"] == "Design Team Gift Swap"
    assert body["budget_amount"] == 25.0
    assert body["participant_count"] == 2
    assert set(body.keys()) == {
        "exchange_id",
        "title",
        "description",
        "budget_amount",
        "currency",
        "exchange_date",
        "status",
        "participant_count",
        "target_participants",
    }

    missing = client.get("/api/invites/DOESNOTEXIST")
    assert missing.status_code == 404


def test_join_exchange_idempotent_and_rejects_bad_urls_or_closed(seeded_env) -> None:
    client, state, users, ex_id = seeded_env

    # Unverified email is rejected
    users["active"]["current"] = AuthenticatedUser(
        user_id="user-unverified",
        email="unverified@example.com",
        email_verified=False,
    )
    unverified_res = client.post(
        "/api/invites/SNOW2026/join",
        json={"display_name": "Unverified", "wishlist_items": []},
    )
    assert unverified_res.status_code == 403

    users["active"]["current"] = users["guest"]

    bad_url = client.post(
        "/api/invites/SNOW2026/join",
        json={
            "display_name": "Guest",
            "wishlist_items": [{"title": "XSS link", "url": "javascript:alert(1)"}],
        },
    )
    assert bad_url.status_code == 422

    first = client.post(
        "/api/invites/SNOW2026/join",
        json={
            "display_name": "Fake Name",
            "alias": "Guesty",
            "wishlist_items": [{"title": "Pour-over kettle", "url": "https://example.com/kettle"}],
            "dislikes": "Peanuts",
            "delivery_notes": "Front desk",
        },
    )
    assert first.status_code == 200
    assert first.json()["already_joined"] is False
    assert first.json()["exchange_id"] == str(ex_id)

    joined_pid = UUID(first.json()["participant_id"])
    assert state["participants"][joined_pid]["display_name"] == "Guest"
    assert state["participants"][joined_pid]["alias"] == "Guesty"

    second = client.post(
        "/api/invites/SNOW2026/join",
        json={"display_name": "Guest"},
    )
    assert second.status_code == 200
    assert second.json()["already_joined"] is True

    # Closed exchange blocks brand-new joiners
    state["exchanges"][ex_id]["status"] = "drawn"
    users["active"]["current"] = AuthenticatedUser(user_id="user-latecomer")
    closed = client.post("/api/invites/SNOW2026/join", json={"display_name": "Late"})
    assert closed.status_code == 409


def test_draw_permissions_validation_blind_response_and_reset(seeded_env) -> None:
    client, state, users, ex_id = seeded_env

    # Non-organizer cannot draw
    users["active"]["current"] = users["guest"]
    forbidden = client.post(f"/api/exchanges/{ex_id}/draw")
    assert forbidden.status_code == 403

    # Organizer cannot draw with < 3 participants
    users["active"]["current"] = users["organizer"]
    too_few = client.post(f"/api/exchanges/{ex_id}/draw")
    assert too_few.status_code == 422

    # Add 3rd participant
    users["active"]["current"] = users["guest"]
    joined = client.post("/api/invites/SNOW2026/join", json={"display_name": "Guest"})
    assert joined.status_code == 200

    # Organizer draws successfully, and response does NOT leak assignments
    users["active"]["current"] = users["organizer"]
    drawn = client.post(f"/api/exchanges/{ex_id}/draw")
    assert drawn.status_code == 200
    draw_body = drawn.json()
    assert draw_body["status"] == "drawn"
    assert draw_body["participant_count"] == 3
    assert set(draw_body.keys()) == {"exchange_id", "status", "participant_count", "drawn_at"}
    assert len(state["assignments"]) == 3

    # Re-drawing while already drawn returns 409
    already = client.post(f"/api/exchanges/{ex_id}/draw")
    assert already.status_code == 409

    # Non-organizer cannot reset
    users["active"]["current"] = users["guest"]
    assert client.post(f"/api/exchanges/{ex_id}/reset-draw").status_code == 403

    # Organizer resets draw
    users["active"]["current"] = users["organizer"]
    reset = client.post(f"/api/exchanges/{ex_id}/reset-draw")
    assert reset.status_code == 200
    assert reset.json() == {"exchange_id": str(ex_id), "status": "open"}
    assert state["exchanges"][ex_id]["status"] == "open"
    assert state["assignments"] == []

    # Resetting again when already 'open' (or 'completed') is rejected
    reset_again = client.post(f"/api/exchanges/{ex_id}/reset-draw")
    assert reset_again.status_code == 400


def test_target_participants_blocks_overflow_and_gates_draw(seeded_env) -> None:
    client, state, users, ex_id = seeded_env
    state["exchanges"][ex_id]["target_participants"] = 3

    preview = client.get("/api/invites/SNOW2026")
    assert preview.status_code == 200
    assert preview.json()["participant_count"] == 2
    assert preview.json()["target_participants"] == 3

    # Draw fails while 2 of 3 joined
    users["active"]["current"] = users["organizer"]
    waiting = client.post(f"/api/exchanges/{ex_id}/draw")
    assert waiting.status_code == 422

    # 3rd spot succeeds
    users["active"]["current"] = users["guest"]
    third = client.post("/api/invites/SNOW2026/join", json={"display_name": "Guest"})
    assert third.status_code == 200
    assert third.json()["already_joined"] is False

    # 4th new user is blocked once full
    users["active"]["current"] = AuthenticatedUser(user_id="user-fourth", email="fourth@example.com")
    overflow = client.post("/api/invites/SNOW2026/join", json={"display_name": "Fourth"})
    assert overflow.status_code == 409

    # Existing member re-opening invite remains idempotent
    users["active"]["current"] = users["guest"]
    repeat = client.post("/api/invites/SNOW2026/join", json={"display_name": "Guest"})
    assert repeat.status_code == 200
    assert repeat.json()["already_joined"] is True

    # Draw succeeds once 3 of 3 joined
    users["active"]["current"] = users["organizer"]
    drawn = client.post(f"/api/exchanges/{ex_id}/draw")
    assert drawn.status_code == 200
    assert drawn.json()["participant_count"] == 3

    # Reset and remove limit -> reverts to default open-ended behavior
    assert client.post(f"/api/exchanges/{ex_id}/reset-draw").status_code == 200
    state["exchanges"][ex_id]["target_participants"] = None

    users["active"]["current"] = AuthenticatedUser(user_id="user-fourth", email="fourth@example.com")
    fourth = client.post("/api/invites/SNOW2026/join", json={"display_name": "Fourth"})
    assert fourth.status_code == 200
    assert fourth.json()["already_joined"] is False

    users["active"]["current"] = users["organizer"]
    drawn_four = client.post(f"/api/exchanges/{ex_id}/draw")
    assert drawn_four.status_code == 200
    assert drawn_four.json()["participant_count"] == 4


def test_qa_messages_identity_guard_and_realtime_fanout(seeded_env) -> None:
    client, state, users, ex_id = seeded_env
    alice = AuthenticatedUser(user_id="user-alice", email="alice@example.com", name="Alice")
    outsider = AuthenticatedUser(user_id="user-outsider", email="out@example.com", name="Outsider")

    # Join guest so we have 3 participants, but test 409 while exchange is still open
    users["active"]["current"] = users["guest"]
    assert client.post("/api/invites/SNOW2026/join", json={"display_name": "Guest"}).status_code == 200

    open_res = client.post(
        f"/api/exchanges/{ex_id}/qa/messages",
        json={
            "assignment_id": str(uuid4()),
            "sender_role": "santa",
            "body": "Too early!",
        },
    )
    assert open_res.status_code == 409

    # Draw names
    users["active"]["current"] = users["organizer"]
    assert client.post(f"/api/exchanges/{ex_id}/draw").status_code == 200

    # Pick an assignment where user-org is giver
    org_asgn = next(a for a in state["assignments"] if a["giver_id"] == "user-org")
    other_uid = next(
        uid
        for uid in ("user-alice", "user-guest")
        if uid != org_asgn["recipient_id"]
    )
    recipient_user = alice if org_asgn["recipient_id"] == "user-alice" else users["guest"]

    # Subscribe all 3 users to qa_broker for this exchange
    ex_key = str(ex_id)
    q_org = qa_broker.subscribe(ex_key, "user-org")
    q_recipient = qa_broker.subscribe(ex_key, org_asgn["recipient_id"])
    q_bystander = qa_broker.subscribe(ex_key, other_uid)
    try:
        # 1. Wrong role returns 403
        users["active"]["current"] = users["organizer"]
        wrong_role = client.post(
            f"/api/exchanges/{ex_id}/qa/messages",
            json={
                "assignment_id": str(org_asgn["id"]),
                "sender_role": "recipient",
                "body": "Trying wrong role",
            },
        )
        assert wrong_role.status_code == 403

        # 2. Identity reveal blocked with 422 and NOT persisted
        blocked = client.post(
            f"/api/exchanges/{ex_id}/qa/messages",
            json={
                "assignment_id": str(org_asgn["id"]),
                "sender_role": "santa",
                "body": "Hey, it's Organizer! Check org@example.com",
            },
        )
        assert blocked.status_code == 422
        assert len(state["anonymous_messages"]) == 0

        # 3. Valid send returns 201 and pushes ONLY to giver & recipient queues
        valid = client.post(
            f"/api/exchanges/{ex_id}/qa/messages",
            json={
                "assignment_id": str(org_asgn["id"]),
                "sender_role": "santa",
                "body": "Hi, I'm your Secret Santa! Do you prefer coffee or tea?",
            },
        )
        assert valid.status_code == 201
        body = valid.json()
        assert body["sender_role"] == "santa"
        assert body["body"] == "Hi, I'm your Secret Santa! Do you prefer coffee or tea?"
        assert "giver_id" not in body
        assert "recipient_id" not in body
        assert len(state["anonymous_messages"]) == 1

        assert not q_org.empty()
        assert not q_recipient.empty()
        assert q_bystander.empty()

        pushed = q_recipient.get_nowait()
        assert pushed["event"] == "qa_message"
        assert pushed["data"]["id"] == body["id"]
        assert "giver_id" not in pushed["data"]
        assert "recipient_id" not in pushed["data"]

        # Recipient reply works too
        users["active"]["current"] = recipient_user
        reply = client.post(
            f"/api/exchanges/{ex_id}/qa/messages",
            json={
                "assignment_id": str(org_asgn["id"]),
                "sender_role": "recipient",
                "body": "Coffee please!",
            },
        )
        assert reply.status_code == 201
        assert reply.json()["sender_role"] == "recipient"

        # 4. Webhook & SSE access control
        users["active"]["current"] = outsider
        assert (
            client.post(f"/api/exchanges/{ex_id}/qa-webhook", json={"event": "message_created"}).status_code
            == 403
        )
        assert client.get(f"/api/exchanges/{ex_id}/qa-stream").status_code == 403
        assert client.get(f"/api/exchanges/{uuid4()}/qa-stream").status_code == 404

        users["active"]["current"] = users["organizer"]
        webhook_ok = client.post(
            f"/api/exchanges/{ex_id}/qa-webhook",
            json={"event": "message_created", "assignment_id": str(org_asgn["id"])},
        )
        assert webhook_ok.status_code == 200
        assert webhook_ok.json()["status"] == "broadcast"
        assert webhook_ok.json()["delivered"] >= 2
    finally:
        qa_broker.unsubscribe(ex_key, "user-org", q_org)
        qa_broker.unsubscribe(ex_key, org_asgn["recipient_id"], q_recipient)
        qa_broker.unsubscribe(ex_key, other_uid, q_bystander)


def test_qa_rejects_completed_exchange_and_enforces_limits(seeded_env) -> None:
    client, state, users, ex_id = seeded_env

    users["active"]["current"] = users["guest"]
    assert client.post("/api/invites/SNOW2026/join", json={"display_name": "Guest"}).status_code == 200

    users["active"]["current"] = users["organizer"]
    assert client.post(f"/api/exchanges/{ex_id}/draw").status_code == 200
    org_asgn = next(a for a in state["assignments"] if a["giver_id"] == "user-org")

    # 1. Completed exchange blocks new Q&A messages with 409
    state["exchanges"][ex_id]["status"] = "completed"
    completed_res = client.post(
        f"/api/exchanges/{ex_id}/qa/messages",
        json={
            "assignment_id": str(org_asgn["id"]),
            "sender_role": "santa",
            "body": "Hope you liked your gift!",
        },
    )
    assert completed_res.status_code == 409

    # 2. Per-thread message cap blocks inserts at MAX_MESSAGES_PER_THREAD
    state["exchanges"][ex_id]["status"] = "drawn"
    qa_message_limiter.reset()
    state["anonymous_messages"].extend(
        {
            "id": uuid4(),
            "exchange_id": ex_id,
            "assignment_id": org_asgn["id"],
            "sender_role": "santa",
            "body": f"Message {i}",
            "created_at": datetime.now(timezone.utc),
        }
        for i in range(MAX_MESSAGES_PER_THREAD)
    )
    capped_res = client.post(
        f"/api/exchanges/{ex_id}/qa/messages",
        json={
            "assignment_id": str(org_asgn["id"]),
            "sender_role": "santa",
            "body": "One message too many",
        },
    )
    assert capped_res.status_code == 429

    # 3. Message rate limit returns 429 with Retry-After header after 15 requests/min
    state["anonymous_messages"].clear()
    qa_message_limiter.reset()
    for i in range(15):
        res = client.post(
            f"/api/exchanges/{ex_id}/qa/messages",
            json={
                "assignment_id": str(org_asgn["id"]),
                "sender_role": "santa",
                "body": f"Question {i}",
            },
        )
        assert res.status_code == 201

    rate_limited_msg = client.post(
        f"/api/exchanges/{ex_id}/qa/messages",
        json={
            "assignment_id": str(org_asgn["id"]),
            "sender_role": "santa",
            "body": "Question 16",
        },
    )
    assert rate_limited_msg.status_code == 429
    assert int(rate_limited_msg.headers["Retry-After"]) >= 1

    # 4. Webhook rate limit returns 429 with Retry-After header after 10 requests/min
    qa_webhook_limiter.reset()
    for _ in range(10):
        res = client.post(
            f"/api/exchanges/{ex_id}/qa-webhook",
            json={"event": "message_created", "assignment_id": str(org_asgn["id"])},
        )
        assert res.status_code == 200

    rate_limited_hook = client.post(
        f"/api/exchanges/{ex_id}/qa-webhook",
        json={"event": "message_created", "assignment_id": str(org_asgn["id"])},
    )
    assert rate_limited_hook.status_code == 429
    assert int(rate_limited_hook.headers["Retry-After"]) >= 1


def test_push_subscriptions_qa_thank_you_and_date_reminders(
    seeded_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os

    client, state, users, ex_id = seeded_env
    pub_b64, priv_b64 = web_push.generate_vapid_keys()
    settings = Settings(
        vapid_public_key=pub_b64,
        vapid_private_key=priv_b64,
        vapid_subject="mailto:test@example.com",
        push_cron_secret="cron-secret-123",
    )
    monkeypatch.setattr(push_routes, "get_settings", lambda: settings)
    monkeypatch.setattr(web_push, "get_settings", lambda: settings)

    sent_pushes: list[tuple[str, dict]] = []

    def fake_send_web_push(endpoint: str, p256dh: str, auth: str, payload: dict, _settings: Settings):
        sent_pushes.append((endpoint, payload))
        return "sent"

    monkeypatch.setattr(web_push, "send_web_push", fake_send_web_push)

    # 1. VAPID public key endpoint
    key_res = client.get("/api/push/vapid-public-key")
    assert key_res.status_code == 200
    assert key_res.json() == {"enabled": True, "public_key": pub_b64}

    # 2. Subscribe & reject SSRF endpoint
    auth_b64 = web_push.b64url_encode(os.urandom(16))
    bad_sub = client.post(
        "/api/push/subscribe",
        json={
            "endpoint": "https://127.0.0.1/push",
            "keys": {"p256dh": pub_b64, "auth": auth_b64},
        },
    )
    assert bad_sub.status_code == 422

    # Join guest and draw names
    users["active"]["current"] = users["guest"]
    assert client.post("/api/invites/SNOW2026/join", json={"display_name": "Guest"}).status_code == 200

    users["active"]["current"] = users["organizer"]
    assert client.post(f"/api/exchanges/{ex_id}/draw").status_code == 200

    # Subscribe organizer and the recipient/giver peers
    alice = AuthenticatedUser(user_id="user-alice", email="alice@example.com", name="Alice")
    for person, ep in [
        (users["organizer"], "https://fcm.googleapis.com/fcm/send/org-device"),
        (users["guest"], "https://fcm.googleapis.com/fcm/send/guest-device"),
        (alice, "https://fcm.googleapis.com/fcm/send/alice-device"),
    ]:
        users["active"]["current"] = person
        res = client.post(
            "/api/push/subscribe",
            json={"endpoint": ep, "keys": {"p256dh": pub_b64, "auth": auth_b64}},
        )
        assert res.status_code == 200

    # 3. Q&A message triggers push only to the opposite party
    users["active"]["current"] = users["organizer"]
    org_asgn = next(a for a in state["assignments"] if a["giver_id"] == "user-org")
    recipient_ep = (
        "https://fcm.googleapis.com/fcm/send/guest-device"
        if org_asgn["recipient_id"] == "user-guest"
        else "https://fcm.googleapis.com/fcm/send/alice-device"
    )
    sent_pushes.clear()
    msg_res = client.post(
        f"/api/exchanges/{ex_id}/qa/messages",
        json={
            "assignment_id": str(org_asgn["id"]),
            "sender_role": "santa",
            "body": "Do you prefer tea or coffee?",
        },
    )
    assert msg_res.status_code == 201
    assert len(sent_pushes) == 1
    assert sent_pushes[0][0] == recipient_ep
    assert sent_pushes[0][1]["url"] == f"/exchanges/{ex_id}/qa"

    # 4. Thank-you note saves once, never leaks giver_id, and pushes to the giver
    incoming_to_org = next(a for a in state["assignments"] if a["recipient_id"] == "user-org")
    expected_giver_ep = (
        "https://fcm.googleapis.com/fcm/send/guest-device"
        if incoming_to_org["giver_id"] == "user-guest"
        else "https://fcm.googleapis.com/fcm/send/alice-device"
    )
    sent_pushes.clear()
    ty_res = client.post(
        f"/api/exchanges/{ex_id}/thank-you",
        json={"reaction": "so_thoughtful", "note": "Loved the gift!"},
    )
    assert ty_res.status_code == 201
    ty_body = ty_res.json()
    assert ty_body["reaction"] == "so_thoughtful"
    assert ty_body["note"] == "Loved the gift!"
    assert "giver_id" not in ty_body
    assert len(sent_pushes) == 1
    assert sent_pushes[0][0] == expected_giver_ep
    assert sent_pushes[0][1]["url"] == f"/exchanges/{ex_id}/match"

    # Duplicate thank-you note rejected with 409
    dup_ty = client.post(
        f"/api/exchanges/{ex_id}/thank-you",
        json={"reaction": "nailed_it", "note": ""},
    )
    assert dup_ty.status_code == 409

    # 5. Date reminder cron endpoint verifies secret, notifies once, and deduplicates repeat run
    state["exchanges"][ex_id]["exchange_date"] = date.today()
    bad_cron = client.post("/api/push/run-date-reminders", headers={"X-Cron-Secret": "wrong"})
    assert bad_cron.status_code == 403

    sent_pushes.clear()
    cron_ok = client.post(
        "/api/push/run-date-reminders",
        headers={"X-Cron-Secret": "cron-secret-123"},
    )
    assert cron_ok.status_code == 200
    assert cron_ok.json() == {"notified": 3}
    assert len(sent_pushes) == 3

    sent_pushes.clear()
    cron_repeat = client.post(
        "/api/push/run-date-reminders",
        headers={"X-Cron-Secret": "cron-secret-123"},
    )
    assert cron_repeat.status_code == 200
    assert cron_repeat.json() == {"notified": 0}
    assert len(sent_pushes) == 0

    # 6. Unsubscribe removes subscription
    unsub_res = client.post(
        "/api/push/unsubscribe",
        json={"endpoint": "https://fcm.googleapis.com/fcm/send/org-device"},
    )
    assert unsub_res.status_code == 200
    assert "https://fcm.googleapis.com/fcm/send/org-device" not in state["push_subscriptions"]


def test_qa_broker_cross_thread_publish_wakes_event_loop() -> None:
    async def _run() -> dict:
        ex_key = f"thread-test-{uuid4()}"
        queue = qa_broker.subscribe(ex_key, "user-1")
        worker_errors: list[BaseException] = []

        def _worker() -> None:
            try:
                delivered = qa_broker.publish_to_users(
                    ex_key,
                    ("user-1",),
                    "qa_message",
                    {"id": "m1", "body": "hello"},
                )
                assert delivered == 1
            except BaseException as exc:
                worker_errors.append(exc)

        thread = threading.Thread(target=_worker)
        try:
            thread.start()
            item = await asyncio.wait_for(queue.get(), timeout=2.0)
            thread.join(timeout=2.0)
            assert not worker_errors
            return item
        finally:
            thread.join(timeout=2.0)
            qa_broker.unsubscribe(ex_key, "user-1", queue)

    item = asyncio.run(_run())
    assert item == {"event": "qa_message", "data": {"id": "m1", "body": "hello"}}


def test_protected_routes_require_bearer_auth_without_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    fake_conn = FakeConnection({})

    @contextmanager
    def fake_session_factory() -> Generator[FakeConnection, None, None]:
        yield fake_conn

    app.dependency_overrides[get_db] = lambda: fake_conn
    app.dependency_overrides[get_db_session_factory] = lambda: fake_session_factory
    client = TestClient(app)

    protected_requests = [
        ("/api/invites/SNOW2026/join", {"display_name": "Guest"}),
        (f"/api/exchanges/{uuid4()}/draw", None),
        (
            f"/api/exchanges/{uuid4()}/qa/messages",
            {"assignment_id": str(uuid4()), "sender_role": "santa", "body": "Hi"},
        ),
        (
            "/api/push/subscribe",
            {
                "endpoint": "https://fcm.googleapis.com/fcm/send/abc123",
                "keys": {"p256dh": "A" * 20, "auth": "B" * 16},
            },
        ),
    ]
    for path, body in protected_requests:
        res = client.post(path, json=body) if body is not None else client.post(path)
        assert res.status_code == 401
        assert res.headers.get("WWW-Authenticate") == "Bearer"

    class StubJwkClient:
        def get_signing_key_from_jwt(self, token: str):
            raise PyJWTError("Malformed token")

    monkeypatch.setattr(
        auth,
        "get_settings",
        lambda: Settings(neon_auth_url="https://auth.example.com/neondb/auth"),
    )
    monkeypatch.setattr(auth, "_get_jwk_client", lambda _url: StubJwkClient())

    bad_auth = client.post(
        f"/api/exchanges/{uuid4()}/draw",
        headers={"Authorization": "Bearer malformed.token.value"},
    )
    assert bad_auth.status_code == 401
    assert bad_auth.headers.get("WWW-Authenticate") == "Bearer"


def test_qa_broker_connection_cap_and_queue_overflow_fallback(seeded_env) -> None:
    broker = QARealtimeBroker(max_queue_size=2, max_queues_per_user=2)
    q1 = broker.subscribe("ex-1", "user-1")
    broker.subscribe("ex-1", "user-1")
    with pytest.raises(RuntimeError):
        broker.subscribe("ex-1", "user-1")

    for i in range(1, 4):
        broker.publish_to_users("ex-1", ("user-1",), "qa_message", {"n": i})

    assert q1.get_nowait() == {"event": "qa_message", "data": {"n": 2}}
    assert q1.get_nowait() == {"event": "sync_required", "data": {"exchange_id": "ex-1"}}
    assert q1.empty()

    client, _, _, ex_id = seeded_env
    ex_key = str(ex_id)
    queues = [qa_broker.subscribe(ex_key, "user-org") for _ in range(5)]
    try:
        res = client.get(f"/api/exchanges/{ex_id}/qa-stream")
        assert res.status_code == 429
    finally:
        for q in queues:
            qa_broker.unsubscribe(ex_key, "user-org", q)


def test_db_url_parsing_and_transaction_rollback() -> None:
    parsed = parse_database_url(
        "postgresql://user:p%40ss@db.example.com:5433/neondb?sslmode=require"
    )
    assert parsed["user"] == "user"
    assert parsed["password"] == "p@ss"
    assert parsed["host"] == "db.example.com"
    assert parsed["port"] == 5433
    assert parsed["database"] == "neondb"
    assert isinstance(parsed["ssl_context"], ssl.SSLContext)

    no_ssl = parse_database_url(
        "postgresql://user:pass@db.example.com/neondb?sslmode=disable"
    )
    assert "ssl_context" not in no_ssl
    assert no_ssl["port"] == 5432

    with pytest.raises(ValueError):
        parse_database_url("mysql://user:pass@db.example.com/neondb")
    with pytest.raises(ValueError):
        parse_database_url("postgresql://user:pass@db.example.com/")

    class StubRawConn:
        def __init__(self) -> None:
            self.autocommit = True
            self.commits = 0
            self.rollbacks = 0

        def commit(self) -> None:
            self.commits += 1

        def rollback(self) -> None:
            self.rollbacks += 1

    raw_ok = StubRawConn()
    conn_ok = DbConnection(raw_ok)  # type: ignore[arg-type]
    assert raw_ok.autocommit is False
    with conn_ok.transaction():
        pass
    assert raw_ok.commits == 1
    assert raw_ok.rollbacks == 0

    raw_err = StubRawConn()
    conn_err = DbConnection(raw_err)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="boom"):
        with conn_err.transaction():
            raise RuntimeError("boom")
    assert raw_err.commits == 0
    assert raw_err.rollbacks == 1


def test_fun_ratings_majority_gate_and_anonymity(seeded_env) -> None:
    client, state, users, ex_id = seeded_env
    alice = AuthenticatedUser(user_id="user-alice", email="alice@example.com", name="Alice")

    # Join guest and draw names
    users["active"]["current"] = users["guest"]
    assert client.post("/api/invites/SNOW2026/join", json={"display_name": "Guest"}).status_code == 200
    users["active"]["current"] = users["organizer"]
    assert client.post(f"/api/exchanges/{ex_id}/draw").status_code == 200

    # Disabled exchange rejects both submit and summary
    disabled_post = client.post(
        f"/api/exchanges/{ex_id}/fun-ratings",
        json={"stars": 5, "banter": "Awesome gift!", "vote_compile": True},
    )
    assert disabled_post.status_code == 403
    disabled_get = client.get(f"/api/exchanges/{ex_id}/fun-ratings/summary")
    assert disabled_get.status_code == 403

    # Enable for this exchange only (DB-level flag)
    state["exchanges"][ex_id]["enable_fun_ratings"] = True

    # Invalid inputs fail validation
    assert (
        client.post(
            f"/api/exchanges/{ex_id}/fun-ratings",
            json={"stars": 6, "banter": "Too high", "vote_compile": True},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/exchanges/{ex_id}/fun-ratings",
            json={"stars": 4, "banter": "   ", "vote_compile": True},
        ).status_code
        == 422
    )

    # Non-organizer cannot access host summary
    users["active"]["current"] = users["guest"]
    assert client.get(f"/api/exchanges/{ex_id}/fun-ratings/summary").status_code == 403

    # 1 Yes + 1 No -> tie stays locked (unlocked=False, entries=[])
    assert (
        client.post(
            f"/api/exchanges/{ex_id}/fun-ratings",
            json={"stars": 3, "banter": "Socks again? Classic.", "vote_compile": False},
        ).status_code
        == 201
    )
    # Duplicate submission blocked
    assert (
        client.post(
            f"/api/exchanges/{ex_id}/fun-ratings",
            json={"stars": 5, "banter": "Changed my mind", "vote_compile": True},
        ).status_code
        == 409
    )

    users["active"]["current"] = users["organizer"]
    assert (
        client.post(
            f"/api/exchanges/{ex_id}/fun-ratings",
            json={"stars": 5, "banter": "Best mug ever!", "vote_compile": True},
        ).status_code
        == 201
    )
    tie_summary = client.get(f"/api/exchanges/{ex_id}/fun-ratings/summary")
    assert tie_summary.status_code == 200
    assert tie_summary.json() == {
        "exchange_id": str(ex_id),
        "total_participants": 3,
        "submitted_count": 2,
        "yes_count": 1,
        "no_count": 1,
        "unlocked": False,
        "entries": [],
    }

    # Alice votes Yes -> 2 Yes vs 1 No -> unlocked, sorted by stars DESC, recipient_name only
    users["active"]["current"] = alice
    assert (
        client.post(
            f"/api/exchanges/{ex_id}/fun-ratings",
            json={"stars": 4, "banter": "Solid snack box!", "vote_compile": True},
        ).status_code
        == 201
    )

    users["active"]["current"] = users["organizer"]
    unlocked_res = client.get(f"/api/exchanges/{ex_id}/fun-ratings/summary")
    assert unlocked_res.status_code == 200
    body = unlocked_res.json()
    assert body["unlocked"] is True
    assert body["yes_count"] == 2
    assert body["no_count"] == 1
    assert [e["rank"] for e in body["entries"]] == [1, 2, 3]
    assert [e["recipient_name"] for e in body["entries"]] == ["Organizer", "Alice", "Guest"]
    assert [e["stars"] for e in body["entries"]] == [5, 4, 3]
    for entry in body["entries"]:
        assert "giver_id" not in entry
        assert "recipient_user_id" not in entry


def test_receipt_confirmation_completes_exchange_without_organizer_override(seeded_env) -> None:
    client, state, users, ex_id = seeded_env
    users["active"]["current"] = users["guest"]
    assert client.post("/api/invites/SNOW2026/join", json={"display_name": "Guest"}).status_code == 200
    users["active"]["current"] = users["organizer"]
    assert client.post(f"/api/exchanges/{ex_id}/draw").status_code == 200
    url = f"/api/exchanges/{ex_id}/received"

    # Organizer has no complete endpoint, and confirming only touches their own gift
    assert client.post(f"/api/exchanges/{ex_id}/complete").status_code in (404, 405)
    body = client.post(url).json()
    assert (body["confirmed_count"], body["total_count"], body["received"]) == (1, 3, True)
    assert client.post(url).json()["confirmed_count"] == 1  # idempotent
    assert state["exchanges"][ex_id]["status"] == "drawn"

    # Non-participant rejected
    users["active"]["current"] = AuthenticatedUser(user_id="user-x", email="x@example.com", name="X")
    assert client.post(url).status_code == 403

    # Everyone confirmed -> completed (alice has no login in the fake; stamp her row directly)
    for a in state["assignments"]:
        if a["recipient_id"] == "user-alice":
            a["received_at"] = datetime.now(timezone.utc)
    users["active"]["current"] = users["guest"]
    done = client.post(url).json()
    assert done["status"] == "completed" and done["confirmed_count"] == 3
    assert client.post(url).status_code == 409  # only while drawn


def test_exchange_completes_seven_days_after_exchange_date_on_read(seeded_env) -> None:
    client, state, users, ex_id = seeded_env
    users["active"]["current"] = users["guest"]
    assert client.post("/api/invites/SNOW2026/join", json={"display_name": "Guest"}).status_code == 200
    users["active"]["current"] = users["organizer"]
    assert client.post(f"/api/exchanges/{ex_id}/draw").status_code == 200
    url = f"/api/exchanges/{ex_id}/received"

    assert client.get(url).json()["status"] == "drawn"
    state["exchanges"][ex_id]["exchange_date"] = date.today() - timedelta(days=6)
    assert client.get(url).json()["status"] == "drawn"
    state["exchanges"][ex_id]["exchange_date"] = date.today() - timedelta(days=7)
    assert client.get(url).json()["status"] == "completed"
