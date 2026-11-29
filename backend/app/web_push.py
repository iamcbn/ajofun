from __future__ import annotations

import base64
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import os
import socket
import struct
from typing import Literal
from urllib.parse import urlparse

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
import httpx
import jwt

from app.config import Settings, get_settings
from app.db import DbConnection

_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".arpa")


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Missing base64url value.")
    padded = cleaned + "=" * ((4 - len(cleaned) % 4) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception as exc:
        raise ValueError("Invalid base64url encoding.") from exc


def validate_push_endpoint(endpoint: str, *, require_dns: bool = False) -> str:
    cleaned = endpoint.strip()
    if len(cleaned) < 10 or len(cleaned) > 2048:
        raise ValueError("Push endpoint URL length is invalid.")

    parsed = urlparse(cleaned)
    if parsed.scheme != "https" or not parsed.netloc or not parsed.hostname:
        raise ValueError("Push endpoint must be a valid https:// URL.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Push endpoint must not contain credentials.")

    host = parsed.hostname.lower().rstrip(".")
    if host == "localhost" or any(host.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES):
        raise ValueError("Push endpoint host is not allowed.")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if not ip.is_global:
            raise ValueError("Push endpoint IP address must be publicly routable.")
        return cleaned

    try:
        addr_infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        if require_dns:
            raise ValueError("Push endpoint hostname could not be resolved.") from exc
        return cleaned

    for info in addr_infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        resolved_ip = ipaddress.ip_address(sockaddr[0])
        if not resolved_ip.is_global:
            raise ValueError("Push endpoint resolves to a non-public address.")

    return cleaned


def validate_subscription_keys(p256dh: str, auth: str) -> tuple[bytes, bytes]:
    ua_pub_bytes = b64url_decode(p256dh)
    if len(ua_pub_bytes) != 65 or ua_pub_bytes[0] != 0x04:
        raise ValueError("Invalid p256dh public key.")
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub_bytes)
    except ValueError as exc:
        raise ValueError("Invalid P-256 point in p256dh key.") from exc

    auth_bytes = b64url_decode(auth)
    if len(auth_bytes) != 16:
        raise ValueError("Invalid push auth secret length.")

    return ua_pub_bytes, auth_bytes


def generate_vapid_keys() -> tuple[str, str]:
    private_key = ec.generate_private_key(ec.SECP256R1())
    pub_bytes = private_key.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    priv_bytes = private_key.private_numbers().private_value.to_bytes(32, "big")
    return b64url_encode(pub_bytes), b64url_encode(priv_bytes)


def _load_vapid_private_key(private_key_raw: str) -> ec.EllipticCurvePrivateKey:
    cleaned = private_key_raw.strip()
    if cleaned.startswith("-----BEGIN"):
        loaded = serialization.load_pem_private_key(cleaned.encode("utf-8"), password=None)
        if not isinstance(loaded, ec.EllipticCurvePrivateKey):
            raise ValueError("VAPID private key must be an EC P-256 key.")
        return loaded
    scalar_bytes = b64url_decode(cleaned)
    if len(scalar_bytes) != 32:
        raise ValueError("Raw VAPID private key must be 32 bytes.")
    return ec.derive_private_key(int.from_bytes(scalar_bytes, "big"), ec.SECP256R1())


def build_vapid_auth_header(
    endpoint: str,
    public_key_b64: str,
    private_key_raw: str,
    subject: str,
) -> str:
    parsed = urlparse(endpoint)
    audience = f"{parsed.scheme}://{parsed.netloc}"
    now = datetime.now(timezone.utc)
    claims = {
        "aud": audience,
        "exp": int((now + timedelta(hours=12)).timestamp()),
        "sub": subject.strip() or "mailto:admin@ajofun.pages.dev",
    }
    private_key = _load_vapid_private_key(private_key_raw)
    token = jwt.encode(claims, private_key, algorithm="ES256")
    return f"vapid t={token}, k={public_key_b64.strip()}"


def encrypt_web_push_payload(payload: dict, p256dh_b64: str, auth_b64: str) -> bytes:
    ua_pub_bytes, auth_bytes = validate_subscription_keys(p256dh_b64, auth_b64)
    ua_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub_bytes)

    as_priv = ec.generate_private_key(ec.SECP256R1())
    as_pub_bytes = as_priv.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    ecdh_secret = as_priv.exchange(ec.ECDH(), ua_pub)

    salt = os.urandom(16)
    ikm = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=auth_bytes,
        info=b"WebPush: info\x00" + ua_pub_bytes + as_pub_bytes,
    ).derive(ecdh_secret)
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

    plaintext = json.dumps(payload, separators=(",", ":")).encode("utf-8") + b"\x02"
    ciphertext = AESGCM(cek).encrypt(nonce, plaintext, None)
    header = salt + struct.pack("!I", 4096) + bytes([len(as_pub_bytes)]) + as_pub_bytes
    return header + ciphertext


def send_web_push(
    endpoint: str,
    p256dh: str,
    auth: str,
    payload: dict,
    settings: Settings,
) -> Literal["sent", "gone", "failed"]:
    try:
        safe_endpoint = validate_push_endpoint(endpoint, require_dns=True)
        body = encrypt_web_push_payload(payload, p256dh, auth)
        auth_header = build_vapid_auth_header(
            safe_endpoint,
            settings.vapid_public_key,
            settings.vapid_private_key,
            settings.vapid_subject,
        )
    except ValueError:
        return "failed"

    headers = {
        "Authorization": auth_header,
        "Content-Type": "application/octet-stream",
        "Content-Encoding": "aes128gcm",
        "TTL": "86400",
        "Urgency": "normal",
    }
    try:
        with httpx.Client(timeout=8.0, follow_redirects=False) as client:
            response = client.post(safe_endpoint, content=body, headers=headers)
    except httpx.HTTPError:
        return "failed"

    if 200 <= response.status_code < 300:
        return "sent"
    if response.status_code in (404, 410):
        return "gone"
    return "failed"


def notify_users_push(
    db_factory: Callable[[], AbstractContextManager[DbConnection]],
    user_ids: Iterable[str],
    payload: dict,
) -> int:
    settings = get_settings()
    if not settings.web_push_enabled:
        return 0

    unique_users = sorted({uid for uid in user_ids if uid})
    if not unique_users:
        return 0

    with db_factory() as db:
        with db.cursor() as cur:
            cur.execute(
                """
                SELECT endpoint, p256dh, auth
                FROM public.push_subscriptions
                WHERE user_id = ANY(%s)
                """,
                (unique_users,),
            )
            subscriptions = cur.fetchall()

    if not subscriptions:
        return 0

    sent_count = 0
    gone_endpoints: list[str] = []
    for sub in subscriptions:
        outcome = send_web_push(
            sub["endpoint"],
            sub["p256dh"],
            sub["auth"],
            payload,
            settings,
        )
        if outcome == "sent":
            sent_count += 1
        elif outcome == "gone":
            gone_endpoints.append(sub["endpoint"])

    if gone_endpoints:
        with db_factory() as db:
            with db.transaction():
                with db.cursor() as cur:
                    cur.execute(
                        "DELETE FROM public.push_subscriptions WHERE endpoint = ANY(%s)",
                        (gone_endpoints,),
                    )

    return sent_count


def dispatch_exchange_date_reminders(
    db_factory: Callable[[], AbstractContextManager[DbConnection]],
) -> int:
    settings = get_settings()
    if not settings.web_push_enabled:
        return 0

    with db_factory() as db:
        with db.transaction():
            with db.cursor() as cur:
                cur.execute(
                    """
                    UPDATE public.exchanges
                    SET date_reminder_sent_on = CURRENT_DATE
                    WHERE exchange_date = CURRENT_DATE
                      AND status IN ('open', 'drawn')
                      AND (date_reminder_sent_on IS NULL OR date_reminder_sent_on < CURRENT_DATE)
                    RETURNING id, title, organizer_id
                    """
                )
                due_exchanges = cur.fetchall()

                exchange_targets: list[tuple[str, str, set[str]]] = []
                for ex in due_exchanges:
                    cur.execute(
                        "SELECT user_id FROM public.participants WHERE exchange_id = %s",
                        (ex["id"],),
                    )
                    participant_rows = cur.fetchall()
                    recipients = {row["user_id"] for row in participant_rows if row.get("user_id")}
                    if ex.get("organizer_id"):
                        recipients.add(ex["organizer_id"])
                    exchange_targets.append((str(ex["id"]), ex["title"], recipients))

    total_sent = 0
    for ex_id, title, recipients in exchange_targets:
        total_sent += notify_users_push(
            db_factory,
            recipients,
            {
                "title": "Exchange day is today!",
                "body": f"{title} is happening today.",
                "url": f"/exchanges/{ex_id}",
                "tag": f"exchange-date-{ex_id}",
            },
        )
    return total_sent


if __name__ == "__main__":
    pub, priv = generate_vapid_keys()
    print(f"VAPID_PUBLIC_KEY={pub}")
    print(f"VAPID_PRIVATE_KEY={priv}")
