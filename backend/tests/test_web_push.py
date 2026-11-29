from contextlib import contextmanager
import json
import os
import socket
import struct
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app import web_push
from app.config import Settings
from app.web_push import (
    b64url_decode,
    b64url_encode,
    build_vapid_auth_header,
    encrypt_web_push_payload,
    generate_vapid_keys,
    notify_users_push,
    send_web_push,
    validate_push_endpoint,
    validate_subscription_keys,
)


def test_encrypt_web_push_payload_round_trip() -> None:
    ua_priv = ec.generate_private_key(ec.SECP256R1())
    ua_pub_bytes = ua_priv.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    auth_secret = os.urandom(16)
    p256dh_b64 = b64url_encode(ua_pub_bytes)
    auth_b64 = b64url_encode(auth_secret)

    payload = {
        "title": "You received a thank-you note!",
        "body": 'Alice reacted "So thoughtful" to your gift.',
        "url": "/exchanges/123/match",
        "tag": "thank-you-123",
    }
    encrypted = encrypt_web_push_payload(payload, p256dh_b64, auth_b64)

    # Parse RFC 8291 / 8188 aes128gcm header: salt(16) || rs(4) || idlen(1) || as_pub(idlen)
    salt = encrypted[:16]
    record_size = struct.unpack("!I", encrypted[16:20])[0]
    id_len = encrypted[20]
    as_pub_bytes = encrypted[21 : 21 + id_len]
    ciphertext = encrypted[21 + id_len :]

    assert record_size == 4096
    assert id_len == 65

    as_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub_bytes)
    shared = ua_priv.exchange(ec.ECDH(), as_pub)
    ikm = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=auth_secret,
        info=b"WebPush: info\x00" + ua_pub_bytes + as_pub_bytes,
    ).derive(shared)
    cek = HKDF(
        algorithm=hashes.SHA256(),
        length=16,
        salt=salt,
        info=b"Content-Encoding: aes128gcm\x00",
    ).derive(ikm)
    nonce = HKDF(
        algorithm=hashes.SHA256(),
        length=12,
        salt=salt,
        info=b"Content-Encoding: nonce\x00",
    ).derive(ikm)

    decrypted = AESGCM(cek).decrypt(nonce, ciphertext, None)
    assert decrypted.endswith(b"\x02")
    assert json.loads(decrypted[:-1].decode("utf-8")) == payload


def test_vapid_jwt_signs_and_verifies() -> None:
    pub_b64, priv_b64 = generate_vapid_keys()
    endpoint = "https://fcm.googleapis.com/fcm/send/example-token"
    header = build_vapid_auth_header(
        endpoint,
        pub_b64,
        priv_b64,
        "mailto:test@example.com",
    )

    assert header.startswith("vapid t=")
    token_part, key_part = header[len("vapid ") :].split(", ")
    token = token_part[len("t=") :]
    assert key_part == f"k={pub_b64}"

    pub_key = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(),
        b64url_decode(pub_b64),
    )
    decoded = jwt.decode(
        token,
        pub_key,
        algorithms=["ES256"],
        audience="https://fcm.googleapis.com",
    )
    assert decoded["sub"] == "mailto:test@example.com"


def test_validate_push_endpoint_ssrf_guards() -> None:
    assert (
        validate_push_endpoint("https://fcm.googleapis.com/fcm/send/abc123")
        == "https://fcm.googleapis.com/fcm/send/abc123"
    )

    for bad in [
        "http://fcm.googleapis.com/fcm/send/abc123",
        "https://localhost/push",
        "https://sub.localhost/push",
        "https://printer.local/push",
        "https://127.0.0.1/push",
        "https://[::1]/push",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.5/push",
        "https://user:pass@fcm.googleapis.com/push",
        "https://x",
    ]:
        with pytest.raises(ValueError):
            validate_push_endpoint(bad)


def test_validate_subscription_keys_rejects_bad_lengths() -> None:
    pub_b64, _ = generate_vapid_keys()
    auth_b64 = b64url_encode(os.urandom(16))
    ua_bytes, auth_bytes = validate_subscription_keys(pub_b64, auth_b64)
    assert len(ua_bytes) == 65
    assert len(auth_bytes) == 16

    with pytest.raises(ValueError):
        validate_subscription_keys("dG9vLXNob3J0", auth_b64)
    with pytest.raises(ValueError):
        validate_subscription_keys(pub_b64, b64url_encode(b"short"))


def test_send_web_push_handles_success_gone_and_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vapid_pub, vapid_priv = generate_vapid_keys()
    p256dh_b64, _ = generate_vapid_keys()
    auth_b64 = b64url_encode(os.urandom(16))
    settings = Settings(
        vapid_public_key=vapid_pub,
        vapid_private_key=vapid_priv,
        vapid_subject="mailto:test@example.com",
    )
    endpoint = "https://fcm.googleapis.com/fcm/send/example-token"
    payload = {"title": "Secret Santa", "body": "New message"}

    monkeypatch.setattr(
        web_push.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("142.250.190.14", 443))
        ],
    )

    state: dict = {"outcome": 201, "headers": {}, "calls": 0}

    class StubClient:
        def __init__(self, *args, **kwargs) -> None:
            state["calls"] += 1

        def __enter__(self) -> "StubClient":
            return self

        def __exit__(self, *args) -> None:
            return None

        def post(self, url: str, *, content: bytes, headers: dict[str, str]):
            state["headers"] = headers
            outcome = state["outcome"]
            if isinstance(outcome, Exception):
                raise outcome
            return SimpleNamespace(status_code=outcome)

    monkeypatch.setattr(web_push.httpx, "Client", StubClient)

    assert send_web_push(endpoint, p256dh_b64, auth_b64, payload, settings) == "sent"
    assert state["headers"]["Content-Encoding"] == "aes128gcm"
    assert state["headers"]["Authorization"].startswith("vapid t=")

    for outcome, expected in [
        (404, "gone"),
        (410, "gone"),
        (500, "failed"),
        (httpx.ConnectTimeout("timed out"), "failed"),
    ]:
        state["outcome"] = outcome
        assert send_web_push(endpoint, p256dh_b64, auth_b64, payload, settings) == expected

    calls_before_ssrf = state["calls"]
    assert send_web_push("https://127.0.0.1/push", p256dh_b64, auth_b64, payload, settings) == "failed"
    assert state["calls"] == calls_before_ssrf


def test_notify_users_push_prunes_stale_subscriptions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deleted: list[str] = []
    db_calls = 0

    class FakeCursor:
        def __init__(self) -> None:
            self._rows: list[dict[str, str]] = []

        def __enter__(self) -> "FakeCursor":
            return self

        def __exit__(self, *args) -> None:
            return None

        def execute(self, query: str, params: tuple = ()) -> None:
            sql = " ".join(query.split())
            if sql.startswith("SELECT ") and "FROM public.push_subscriptions" in sql:
                self._rows = [
                    {"endpoint": "ep-ok", "p256dh": "k1", "auth": "a1"},
                    {"endpoint": "ep-gone", "p256dh": "k2", "auth": "a2"},
                    {"endpoint": "ep-fail", "p256dh": "k3", "auth": "a3"},
                ]
            elif sql == "DELETE FROM public.push_subscriptions WHERE endpoint = ANY(%s)":
                deleted.extend(params[0])
            else:
                raise AssertionError(f"Unexpected SQL: {sql}")

        def fetchall(self) -> list[dict[str, str]]:
            return self._rows

    class FakeDb:
        def cursor(self) -> FakeCursor:
            return FakeCursor()

        @contextmanager
        def transaction(self):
            yield

    @contextmanager
    def fake_db_factory():
        nonlocal db_calls
        db_calls += 1
        yield FakeDb()

    monkeypatch.setattr(
        web_push,
        "get_settings",
        lambda: Settings(vapid_public_key="", vapid_private_key=""),
    )
    assert notify_users_push(fake_db_factory, ["user-1"], {"title": "Hi"}) == 0
    assert db_calls == 0

    pub_b64, priv_b64 = generate_vapid_keys()
    monkeypatch.setattr(
        web_push,
        "get_settings",
        lambda: Settings(
            vapid_public_key=pub_b64,
            vapid_private_key=priv_b64,
            vapid_subject="mailto:test@example.com",
        ),
    )
    outcomes = {"ep-ok": "sent", "ep-gone": "gone", "ep-fail": "failed"}
    monkeypatch.setattr(
        web_push,
        "send_web_push",
        lambda endpoint, *_args: outcomes[endpoint],
    )

    assert notify_users_push(fake_db_factory, ["user-1"], {"title": "Hi"}) == 1
    assert deleted == ["ep-gone"]
