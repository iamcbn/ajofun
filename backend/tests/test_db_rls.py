from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager, suppress
from decimal import Decimal
import json
import os
from pathlib import Path
import re
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pg8000.dbapi
import pytest

from app.auth import AuthenticatedUser, get_current_user
from app.db import DbConnection, get_db, get_db_session_factory, parse_database_url
from app.discord_alerts import collect_aggregate_metrics
from app.main import create_app
from app.qa_realtime import qa_message_limiter, qa_webhook_limiter

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()
_SKIP_REASON = "Set TEST_DATABASE_URL to run real PostgreSQL/RLS integration tests"

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCHEMA_PATH = _REPO_ROOT / "db" / "schema.sql"
_VECTORS_PATH = Path(__file__).resolve().parent / "fixtures" / "identity_guard_vectors.json"
_EXTENSION_LINE_RE = re.compile(
    r"(?m)^\s*CREATE\s+EXTENSION\s+IF\s+NOT\s+EXISTS\s+pg_session_jwt\s*;\r?\n?"
)


def _load_schema_sql(*, has_pg_session_jwt: bool) -> str:
    raw_sql = _SCHEMA_PATH.read_text(encoding="utf-8")
    if has_pg_session_jwt:
        return raw_sql
    return _EXTENSION_LINE_RE.sub("", raw_sql)


def _apply_schema(raw_conn: pg8000.dbapi.Connection) -> None:
    cur = raw_conn.cursor()
    try:
        cur.execute(
            "SELECT 1 FROM pg_available_extensions WHERE name = 'pg_session_jwt'"
        )
        has_pg_session_jwt = cur.fetchone() is not None
        if not has_pg_session_jwt:
            cur.execute(
                """
                CREATE SCHEMA IF NOT EXISTS auth;
                GRANT USAGE ON SCHEMA auth TO PUBLIC;
                CREATE OR REPLACE FUNCTION auth.user_id()
                RETURNS TEXT
                LANGUAGE sql
                STABLE
                AS $$
                  SELECT nullif(current_setting('request.jwt.claim.sub', true), '');
                $$;
                GRANT EXECUTE ON FUNCTION auth.user_id() TO PUBLIC;

                CREATE SCHEMA IF NOT EXISTS neon_auth;
                CREATE TABLE IF NOT EXISTS neon_auth."user" (
                  id TEXT PRIMARY KEY,
                  name TEXT,
                  email TEXT,
                  "emailVerified" BOOLEAN NOT NULL DEFAULT true
                );
                """
            )
        cur.execute(_load_schema_sql(has_pg_session_jwt=has_pg_session_jwt))
        raw_conn.commit()
    except Exception:
        raw_conn.rollback()
        raise
    finally:
        cur.close()


def _as_authenticated(cur: pg8000.dbapi.Cursor, user_id: str) -> None:
    cur.execute("SET LOCAL ROLE authenticated")
    cur.execute("SELECT set_config('request.jwt.claim.sub', %s, true)", (user_id,))


def _sqlstate(exc: BaseException) -> str | None:
    if exc.args and isinstance(exc.args[0], dict):
        code = exc.args[0].get("C")
        return str(code) if code is not None else None
    return None


def _assert_sqlstate(
    cur: pg8000.dbapi.Cursor,
    expected_code: str,
    query: str,
    params: tuple[Any, ...] = (),
) -> None:
    cur.execute("SAVEPOINT sp_expect_error")
    try:
        with pytest.raises(pg8000.dbapi.DatabaseError) as exc_info:
            cur.execute(query, params)
        actual_code = _sqlstate(exc_info.value)
        assert actual_code == expected_code, (
            f"Expected SQLSTATE {expected_code}, got {actual_code}: {exc_info.value}"
        )
    finally:
        cur.execute("ROLLBACK TO SAVEPOINT sp_expect_error")
        cur.execute("RELEASE SAVEPOINT sp_expect_error")


def _seed_user(
    cur: pg8000.dbapi.Cursor,
    user_id: str,
    name: str,
    email: str,
    *,
    email_verified: bool = True,
) -> None:
    cur.execute(
        """
        INSERT INTO neon_auth."user" (id, name, email, "emailVerified")
        VALUES (%s, %s, %s, %s)
        """,
        (user_id, name, email, email_verified),
    )


@pytest.fixture(scope="session")
def _pg_schema_ready() -> None:
    if not TEST_DATABASE_URL:
        return
    conn = pg8000.dbapi.connect(**parse_database_url(TEST_DATABASE_URL))
    try:
        _apply_schema(conn)
    finally:
        conn.close()


@pytest.fixture()
def pg_db(_pg_schema_ready: None) -> Generator[pg8000.dbapi.Connection, None, None]:
    conn = pg8000.dbapi.connect(**parse_database_url(TEST_DATABASE_URL))
    try:
        cur = conn.cursor()
        try:
            cur.execute(
                'TRUNCATE TABLE public.exchanges, public.push_subscriptions, neon_auth."user" CASCADE'
            )
            conn.commit()
        finally:
            cur.close()
        yield conn
    finally:
        with suppress(Exception):
            conn.rollback()
        conn.close()


def test_schema_bootstrap_sql_rewrites_neon_extension_cleanly() -> None:
    with_ext = _load_schema_sql(has_pg_session_jwt=True)
    without_ext = _load_schema_sql(has_pg_session_jwt=False)

    assert "CREATE EXTENSION IF NOT EXISTS pg_session_jwt;" in with_ext
    assert "CREATE EXTENSION IF NOT EXISTS pg_session_jwt;" not in without_ext
    assert "Àjọfún" in without_ext

    for snippet in (
        "ENABLE ROW LEVEL SECURITY",
        "CREATE POLICY exchanges_insert ON public.exchanges",
        "CREATE POLICY participants_insert ON public.participants",
        "CREATE POLICY exclusions_insert ON public.exclusions",
        "CREATE POLICY assignments_select ON public.assignments",
        "CREATE POLICY thank_you_notes_insert ON public.thank_you_notes",
        "CREATE TRIGGER trg_set_participant_display_name",
        "CREATE TRIGGER trg_enforce_anonymous_message_privacy",
        "CREATE TRIGGER trg_resolve_thank_you_assignment",
    ):
        assert snippet in with_ext
        assert snippet in without_ext


@pytest.mark.skipif(not TEST_DATABASE_URL, reason=_SKIP_REASON)
def test_rls_enforces_assignment_secrecy_and_column_grants(
    pg_db: pg8000.dbapi.Connection,
) -> None:
    ex_id = uuid4()
    cur = pg_db.cursor()
    try:
        _seed_user(cur, "user-org", "Organizer", "org@example.com")
        _seed_user(cur, "user-alice", "Alice", "alice@example.com")
        _seed_user(cur, "user-bob", "Bob", "bob@example.com")

        cur.execute(
            """
            INSERT INTO public.exchanges (id, title, organizer_id, status, invite_code)
            VALUES (%s, 'Secret Secrecy Swap', 'user-org', 'drawn', 'SECRECY1')
            """,
            (ex_id,),
        )
        for uid, name in (
            ("user-org", "Organizer"),
            ("user-alice", "Alice"),
            ("user-bob", "Bob"),
        ):
            cur.execute(
                """
                INSERT INTO public.participants (exchange_id, user_id, display_name)
                VALUES (%s, %s, %s)
                """,
                (ex_id, uid, name),
            )

        assignment_ids: dict[str, UUID] = {}
        for giver, recipient in (
            ("user-org", "user-alice"),
            ("user-alice", "user-bob"),
            ("user-bob", "user-org"),
        ):
            cur.execute(
                """
                INSERT INTO public.assignments (exchange_id, giver_id, recipient_id)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                (ex_id, giver, recipient),
            )
            assignment_ids[giver] = cur.fetchone()[0]
        pg_db.commit()

        _as_authenticated(cur, "user-alice")
        cur.execute("SELECT giver_id, recipient_id FROM public.assignments")
        assert [tuple(row) for row in cur.fetchall()] == [("user-alice", "user-bob")]

        cur.execute(
            """
            UPDATE public.assignments
            SET revealed_at = now()
            WHERE id = %s
            RETURNING revealed_at
            """,
            (assignment_ids["user-alice"],),
        )
        assert cur.fetchone()[0] is not None

        _assert_sqlstate(
            cur,
            "42501",
            "UPDATE public.assignments SET recipient_id = 'user-org' WHERE id = %s",
            (assignment_ids["user-alice"],),
        )
        _assert_sqlstate(
            cur,
            "42501",
            "UPDATE public.exchanges SET status = 'open' WHERE id = %s",
            (ex_id,),
        )
    finally:
        cur.close()


@pytest.mark.skipif(not TEST_DATABASE_URL, reason=_SKIP_REASON)
def test_rls_enforces_organizer_exclusions_email_verification_and_caps(
    pg_db: pg8000.dbapi.Connection,
) -> None:
    ex_id = uuid4()
    cur = pg_db.cursor()
    try:
        _seed_user(cur, "user-org", "Organizer", "org@example.com")
        _seed_user(cur, "user-alice", "Alice", "alice@example.com")
        _seed_user(cur, "user-bob", "Bob", "bob@example.com")
        _seed_user(cur, "user-fourth", "Fourth", "fourth@example.com")
        _seed_user(
            cur,
            "user-unverified",
            "Unverified",
            "unverified@example.com",
            email_verified=False,
        )

        cur.execute(
            """
            INSERT INTO public.exchanges (
              id, title, organizer_id, status, target_participants, invite_code
            )
            VALUES (%s, 'Organizer Caps Swap', 'user-org', 'open', 3, 'CAPSWAP1')
            """,
            (ex_id,),
        )
        participant_ids: dict[str, UUID] = {}
        for uid, name in (
            ("user-alice", "Alice"),
            ("user-bob", "Bob"),
            ("user-fourth", "Fourth"),
        ):
            cur.execute(
                """
                INSERT INTO public.participants (exchange_id, user_id, display_name)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                (ex_id, uid, name),
            )
            participant_ids[uid] = cur.fetchone()[0]
        pg_db.commit()

        # Unverified user cannot create an exchange under exchanges_insert RLS
        _as_authenticated(cur, "user-unverified")
        _assert_sqlstate(
            cur,
            "42501",
            """
            INSERT INTO public.exchanges (title, organizer_id, status)
            VALUES ('Unverified Swap', 'user-unverified', 'open')
            """,
        )
        pg_db.rollback()

        # With target_participants=3 and 3 participants already present, 4th insert hits has_open_spot
        _as_authenticated(cur, "user-org")
        _assert_sqlstate(
            cur,
            "42501",
            """
            INSERT INTO public.participants (exchange_id, user_id, display_name)
            VALUES (%s, 'user-org', 'Organizer')
            """,
            (ex_id,),
        )

        # Organizer inserts a valid exclusion between two same-exchange participants
        cur.execute(
            """
            INSERT INTO public.exclusions (
              exchange_id, giver_participant_id, excluded_participant_id
            )
            VALUES (%s, %s, %s)
            RETURNING id
            """,
            (ex_id, participant_ids["user-alice"], participant_ids["user-bob"]),
        )
        assert cur.fetchone() is not None
        pg_db.commit()

        # Non-organizer sees 0 rows in public.exclusions and cannot insert into public.exclusions
        _as_authenticated(cur, "user-alice")
        cur.execute("SELECT id FROM public.exclusions WHERE exchange_id = %s", (ex_id,))
        assert cur.fetchall() == ()
        _assert_sqlstate(
            cur,
            "42501",
            """
            INSERT INTO public.exclusions (
              exchange_id, giver_participant_id, excluded_participant_id
            )
            VALUES (%s, %s, %s)
            """,
            (ex_id, participant_ids["user-bob"], participant_ids["user-fourth"]),
        )
        pg_db.rollback()

        # Once status='drawn', organizer cannot UPDATE public.exchanges (0 rows updated)
        cur.execute(
            "UPDATE public.exchanges SET status = 'drawn', drawn_at = now() WHERE id = %s",
            (ex_id,),
        )
        pg_db.commit()

        _as_authenticated(cur, "user-org")
        cur.execute(
            "UPDATE public.exchanges SET title = 'Blocked Edit' WHERE id = %s",
            (ex_id,),
        )
        assert cur.rowcount == 0
        pg_db.rollback()

        cur.execute("SELECT title FROM public.exchanges WHERE id = %s", (ex_id,))
        assert cur.fetchone()[0] == "Organizer Caps Swap"
    finally:
        cur.close()


@pytest.mark.skipif(not TEST_DATABASE_URL, reason=_SKIP_REASON)
def test_triggers_identity_guard_display_name_and_thank_you(
    pg_db: pg8000.dbapi.Connection,
) -> None:
    groups: list[dict[str, Any]] = json.loads(
        _VECTORS_PATH.read_text(encoding="utf-8")
    )["groups"]
    ex_id = uuid4()
    cur = pg_db.cursor()
    try:
        _seed_user(cur, "user-org", "Organizer", "org@example.com")
        _seed_user(cur, "user-alice", "Alice Verified", "alice@example.com")
        _seed_user(cur, "user-bob", "Bob", "bob@example.com")
        _seed_user(cur, "user-outsider", "Outsider", "outsider@example.com")

        cur.execute(
            """
            INSERT INTO public.exchanges (id, title, organizer_id, status, invite_code)
            VALUES (%s, 'Trigger Verification Swap', 'user-org', 'drawn', 'TRIGGERS1')
            """,
            (ex_id,),
        )

        # 1. trg_set_participant_display_name overwrites spoofed display_name with neon_auth."user".name
        cur.execute(
            """
            INSERT INTO public.participants (exchange_id, user_id, display_name)
            VALUES (%s, 'user-alice', 'Spoofed Name')
            RETURNING display_name
            """,
            (ex_id,),
        )
        assert cur.fetchone()[0] == "Alice Verified"

        for uid, name in (("user-org", "Organizer"), ("user-bob", "Bob")):
            cur.execute(
                """
                INSERT INTO public.participants (exchange_id, user_id, display_name)
                VALUES (%s, %s, %s)
                """,
                (ex_id, uid, name),
            )

        assignment_ids: dict[str, UUID] = {}
        for giver, recipient in (
            ("user-org", "user-alice"),
            ("user-alice", "user-bob"),
            ("user-bob", "user-org"),
        ):
            cur.execute(
                """
                INSERT INTO public.assignments (exchange_id, giver_id, recipient_id)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                (ex_id, giver, recipient),
            )
            assignment_ids[giver] = cur.fetchone()[0]
        a_org_alice = assignment_ids["user-org"]

        # 2. trg_enforce_anonymous_message_privacy across all 3 groups (42 vectors)
        for group in groups:
            sender = group["sender"]
            cur.execute(
                'UPDATE neon_auth."user" SET name = %s, email = %s WHERE id = %s',
                (sender["account_name"], sender["email"], "user-org"),
            )
            cur.execute(
                """
                UPDATE public.participants
                SET display_name = %s, alias = %s
                WHERE exchange_id = %s AND user_id = 'user-org'
                """,
                (sender["display_name"], sender["alias"], ex_id),
            )
            for msg in group["messages"]:
                if group["expect_blocked"]:
                    _assert_sqlstate(
                        cur,
                        "22023",
                        """
                        INSERT INTO public.anonymous_messages (
                          exchange_id, assignment_id, sender_role, body
                        )
                        VALUES (%s, %s, 'santa', %s)
                        """,
                        (ex_id, a_org_alice, msg),
                    )
                else:
                    cur.execute("SAVEPOINT sp_allowed_msg")
                    try:
                        cur.execute(
                            """
                            INSERT INTO public.anonymous_messages (
                              exchange_id, assignment_id, sender_role, body
                            )
                            VALUES (%s, %s, 'santa', %s)
                            RETURNING id
                            """,
                            (ex_id, a_org_alice, msg),
                        )
                        assert cur.fetchone() is not None
                    finally:
                        cur.execute("ROLLBACK TO SAVEPOINT sp_allowed_msg")
                        cur.execute("RELEASE SAVEPOINT sp_allowed_msg")

        # 201st message on the same assignment raises SQLSTATE 54000
        cur.execute(
            """
            INSERT INTO public.anonymous_messages (exchange_id, assignment_id, sender_role, body)
            SELECT %s, %s, 'santa', 'Question ' || g
            FROM generate_series(1, 200) AS g
            """,
            (ex_id, a_org_alice),
        )
        _assert_sqlstate(
            cur,
            "54000",
            """
            INSERT INTO public.anonymous_messages (exchange_id, assignment_id, sender_role, body)
            VALUES (%s, %s, 'santa', 'Question 201')
            """,
            (ex_id, a_org_alice),
        )
        pg_db.commit()

        # 3. trg_resolve_thank_you_assignment resolves assignment_id, trims note, blocks dup & outsider
        _as_authenticated(cur, "user-alice")
        cur.execute(
            """
            INSERT INTO public.thank_you_notes (exchange_id, reaction, note)
            VALUES (%s, 'nailed_it', '  Love the mug!  ')
            RETURNING assignment_id, note
            """,
            (ex_id,),
        )
        resolved_assignment_id, trimmed_note = cur.fetchone()
        assert resolved_assignment_id == a_org_alice
        assert trimmed_note == "Love the mug!"

        _assert_sqlstate(
            cur,
            "23505",
            """
            INSERT INTO public.thank_you_notes (exchange_id, reaction, note)
            VALUES (%s, 'wishlist_hit', 'Duplicate note')
            """,
            (ex_id,),
        )
        pg_db.commit()

        _as_authenticated(cur, "user-outsider")
        _assert_sqlstate(
            cur,
            "42501",
            """
            INSERT INTO public.thank_you_notes (exchange_id, reaction, note)
            VALUES (%s, 'made_my_day', 'Not a recipient')
            """,
            (ex_id,),
        )
    finally:
        cur.close()


@pytest.mark.skipif(not TEST_DATABASE_URL, reason=_SKIP_REASON)
def test_fastapi_routes_end_to_end_against_real_postgres(
    pg_db: pg8000.dbapi.Connection,
) -> None:
    qa_message_limiter.reset()
    qa_webhook_limiter.reset()

    conn_kwargs = parse_database_url(TEST_DATABASE_URL)

    @contextmanager
    def test_session_factory() -> Generator[DbConnection, None, None]:
        raw_conn = pg8000.dbapi.connect(**conn_kwargs)
        conn = DbConnection(raw_conn)
        try:
            yield conn
        finally:
            conn.close()

    def override_get_db() -> Generator[DbConnection, None, None]:
        with test_session_factory() as conn:
            yield conn

    organizer = AuthenticatedUser(
        user_id="user-org",
        email="org@example.com",
        name="Organizer",
        email_verified=True,
    )
    alice = AuthenticatedUser(
        user_id="user-alice",
        email="alice@example.com",
        name="Alice",
        email_verified=True,
    )
    bob = AuthenticatedUser(
        user_id="user-bob",
        email="bob@example.com",
        name="Bob",
        email_verified=True,
    )
    active_user = {"current": organizer}

    ex_id = uuid4()
    cur = pg_db.cursor()
    try:
        _seed_user(cur, organizer.user_id, organizer.name or "", organizer.email or "")
        _seed_user(cur, alice.user_id, alice.name or "", alice.email or "")
        _seed_user(cur, bob.user_id, bob.name or "", bob.email or "")
        cur.execute(
            """
            INSERT INTO public.exchanges (
              id, title, description, budget_amount, currency,
              invite_code, organizer_id, status, target_participants
            )
            VALUES (
              %s, 'Real PG Swap', 'End-to-end DB route test', 30.00, 'USD',
              'REALPG26', 'user-org', 'open', 3
            )
            """,
            (ex_id,),
        )
        cur.execute(
            """
            INSERT INTO public.participants (exchange_id, user_id, display_name)
            VALUES (%s, 'user-org', 'Organizer')
            """,
            (ex_id,),
        )
        pg_db.commit()

        app = create_app()
        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_db_session_factory] = lambda: test_session_factory
        app.dependency_overrides[get_current_user] = lambda: active_user["current"]
        client = TestClient(app)

        try:
            preview = client.get("/api/invites/realpg26")
            assert preview.status_code == 200
            preview_body = preview.json()
            assert preview_body["exchange_id"] == str(ex_id)
            assert preview_body["participant_count"] == 1
            assert preview_body["budget_amount"] == float(Decimal("30.00"))

            active_user["current"] = alice
            join_alice = client.post(
                "/api/invites/REALPG26/join",
                json={
                    "display_name": "Alice Spoofed",
                    "alias": "WinterOwl",
                    "wishlist_items": [{"title": "Tea sampler", "url": "https://example.com/tea"}],
                },
            )
            assert join_alice.status_code == 200
            assert join_alice.json()["already_joined"] is False

            active_user["current"] = bob
            join_bob = client.post(
                "/api/invites/REALPG26/join",
                json={"display_name": "Bob", "wishlist_items": []},
            )
            assert join_bob.status_code == 200
            assert join_bob.json()["already_joined"] is False

            cur.execute(
                "SELECT COUNT(*) FROM public.participants WHERE exchange_id = %s",
                (ex_id,),
            )
            assert cur.fetchone()[0] == 3
            pg_db.commit()

            active_user["current"] = organizer
            draw_res = client.post(f"/api/exchanges/{ex_id}/draw")
            assert draw_res.status_code == 200
            draw_body = draw_res.json()
            assert draw_body["status"] == "drawn"
            assert draw_body["participant_count"] == 3
            assert "assignments" not in draw_body

            cur.execute(
                "SELECT status, drawn_at FROM public.exchanges WHERE id = %s",
                (ex_id,),
            )
            ex_status, drawn_at = cur.fetchone()
            assert ex_status == "drawn"
            assert drawn_at is not None

            cur.execute(
                "SELECT id, giver_id, recipient_id FROM public.assignments WHERE exchange_id = %s",
                (ex_id,),
            )
            rows = cur.fetchall()
            assert len(rows) == 3
            assert all(row[1] != row[2] for row in rows)
            org_assignment_id = next(row[0] for row in rows if row[1] == "user-org")
            pg_db.commit()

            valid_qa = client.post(
                f"/api/exchanges/{ex_id}/qa/messages",
                json={
                    "assignment_id": str(org_assignment_id),
                    "sender_role": "santa",
                    "body": "Hi, do you prefer tea or coffee?",
                },
            )
            assert valid_qa.status_code == 201
            assert valid_qa.json()["sender_role"] == "santa"

            leak_qa = client.post(
                f"/api/exchanges/{ex_id}/qa/messages",
                json={
                    "assignment_id": str(org_assignment_id),
                    "sender_role": "santa",
                    "body": "Hey, it's Organizer — org@example.com",
                },
            )
            assert leak_qa.status_code == 422

            cur.execute(
                "SELECT COUNT(*) FROM public.anonymous_messages WHERE exchange_id = %s",
                (ex_id,),
            )
            assert cur.fetchone()[0] == 1
            pg_db.commit()

            active_user["current"] = alice
            thank_you_payload = {"reaction": "so_thoughtful", "note": "  Loved the gift!  "}
            thank_you_res = client.post(
                f"/api/exchanges/{ex_id}/thank-you",
                json=thank_you_payload,
            )
            assert thank_you_res.status_code == 201
            thank_you_body = thank_you_res.json()
            assert "giver_id" not in thank_you_body
            assert thank_you_body["note"] == "Loved the gift!"

            dup_thank_you_res = client.post(
                f"/api/exchanges/{ex_id}/thank-you",
                json=thank_you_payload,
            )
            assert dup_thank_you_res.status_code == 409

            active_user["current"] = organizer
            reset_res = client.post(f"/api/exchanges/{ex_id}/reset-draw")
            assert reset_res.status_code == 200
            assert reset_res.json() == {"exchange_id": str(ex_id), "status": "open"}

            cur.execute(
                "SELECT status, drawn_at FROM public.exchanges WHERE id = %s",
                (ex_id,),
            )
            reset_status, reset_drawn_at = cur.fetchone()
            assert reset_status == "open"
            assert reset_drawn_at is None

            cur.execute(
                "SELECT COUNT(*) FROM public.assignments WHERE exchange_id = %s",
                (ex_id,),
            )
            assert cur.fetchone()[0] == 0
            cur.execute(
                "SELECT COUNT(*) FROM public.anonymous_messages WHERE exchange_id = %s",
                (ex_id,),
            )
            assert cur.fetchone()[0] == 0
        finally:
            app.dependency_overrides.clear()
    finally:
        qa_message_limiter.reset()
        qa_webhook_limiter.reset()
        cur.close()


@pytest.mark.skipif(not TEST_DATABASE_URL, reason=_SKIP_REASON)
def test_collect_aggregate_metrics_against_real_postgres(
    pg_db: pg8000.dbapi.Connection,
) -> None:
    cur = pg_db.cursor()
    try:
        u1 = f"user-1-{uuid4()}"
        u2 = f"user-2-{uuid4()}"
        u3 = f"user-3-{uuid4()}"
        _seed_user(cur, u1, "Host One", "host1@example.com", email_verified=True)
        _seed_user(cur, u2, "Guest Two", "guest2@example.com", email_verified=True)
        _seed_user(cur, u3, "Guest Three", "guest3@example.com", email_verified=False)

        ex_id = str(uuid4())
        cur.execute(
            """
            INSERT INTO public.exchanges (id, title, organizer_id, status, drawn_at)
            VALUES (%s, 'Aggregate Metrics Test', %s, 'drawn', now())
            """,
            (ex_id, u1),
        )
        cur.execute(
            """
            INSERT INTO public.participants (exchange_id, user_id, display_name, wishlist_items)
            VALUES
              (%s, %s, 'Host One', '[{"title":"Mug"}]'::jsonb),
              (%s, %s, 'Guest Two', '[{"title":"Book"}]'::jsonb),
              (%s, %s, 'Guest Three', '[]'::jsonb)
            """,
            (ex_id, u1, ex_id, u2, ex_id, u3),
        )

        a1 = str(uuid4())
        a2 = str(uuid4())
        a3 = str(uuid4())
        cur.execute(
            """
            INSERT INTO public.assignments (id, exchange_id, giver_id, recipient_id, revealed_at)
            VALUES
              (%s, %s, %s, %s, now()),
              (%s, %s, %s, %s, now()),
              (%s, %s, %s, %s, NULL)
            """,
            (a1, ex_id, u1, u2, a2, ex_id, u2, u3, a3, ex_id, u3, u1),
        )
        cur.execute(
            """
            INSERT INTO public.anonymous_messages (exchange_id, assignment_id, sender_role, body)
            VALUES (%s, %s, 'santa', 'Do you like tea or coffee?')
            """,
            (ex_id, a1),
        )
        cur.execute(
            """
            INSERT INTO public.thank_you_notes (exchange_id, assignment_id, reaction, note)
            VALUES (%s, %s, 'so_thoughtful', 'Thank you!')
            """,
            (ex_id, a1),
        )
        pg_db.commit()
    finally:
        cur.close()

    metrics = collect_aggregate_metrics(DbConnection(pg_db))
    assert metrics["users_total"] == 3
    assert metrics["users_verified"] == 2
    assert metrics["verified_pct"] == 66.7
    assert metrics["hosts_total"] == 1
    assert metrics["guests_became_hosts"] == 0
    assert metrics["participants_total"] == 3
    assert metrics["participants_with_wishlist"] == 2
    assert metrics["wishlist_fill_pct"] == 66.7
    assert metrics["exchanges_total"] == 1
    assert metrics["exchanges_drawn"] == 1
    assert metrics["exchanges_3plus"] == 1
    assert metrics["assignments_total"] == 3
    assert metrics["assignments_revealed"] == 2
    assert metrics["reveal_rate_pct"] == 66.7
    assert metrics["qa_active_exchanges"] == 1
    assert metrics["qa_adoption_pct"] == 100.0
    assert metrics["thank_you_total"] == 1
    assert metrics["thank_you_rate_pct"] == 50.0
