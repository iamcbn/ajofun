from collections.abc import Callable
from contextlib import AbstractContextManager
import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.auth import AuthenticatedUser, get_current_user
from app.config import get_settings
from app.db import DbConnection, get_db, get_db_session_factory
from app.schemas import (
    PushSubscribeRequest,
    PushUnsubscribeRequest,
    VapidPublicKeyResponse,
)
from app.web_push import (
    dispatch_exchange_date_reminders,
    validate_push_endpoint,
    validate_subscription_keys,
)

router = APIRouter(prefix="/api/push", tags=["push"])


@router.get("/vapid-public-key", response_model=VapidPublicKeyResponse)
def get_vapid_public_key() -> VapidPublicKeyResponse:
    """Return the VAPID public key when Web Push is configured."""
    settings = get_settings()
    if not settings.web_push_enabled:
        return VapidPublicKeyResponse(enabled=False, public_key=None)
    return VapidPublicKeyResponse(
        enabled=True,
        public_key=settings.vapid_public_key.strip(),
    )


@router.post("/subscribe")
def subscribe_push(
    payload: PushSubscribeRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: DbConnection = Depends(get_db),
) -> dict[str, str]:
    """Validate and save a browser PushSubscription endpoint for the authenticated user."""
    try:
        safe_endpoint = validate_push_endpoint(payload.endpoint)
        validate_subscription_keys(payload.keys.p256dh, payload.keys.auth)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    with db.transaction():
        with db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.push_subscriptions (user_id, endpoint, p256dh, auth)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (endpoint) DO UPDATE
                  SET user_id = EXCLUDED.user_id,
                      p256dh = EXCLUDED.p256dh,
                      auth = EXCLUDED.auth
                """,
                (
                    user.user_id,
                    safe_endpoint,
                    payload.keys.p256dh.strip(),
                    payload.keys.auth.strip(),
                ),
            )

    return {"status": "subscribed"}


@router.post("/unsubscribe")
def unsubscribe_push(
    payload: PushUnsubscribeRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: DbConnection = Depends(get_db),
) -> dict[str, str]:
    """Remove a browser PushSubscription endpoint owned by the authenticated user."""
    with db.transaction():
        with db.cursor() as cur:
            cur.execute(
                "DELETE FROM public.push_subscriptions WHERE user_id = %s AND endpoint = %s",
                (user.user_id, payload.endpoint.strip()),
            )

    return {"status": "unsubscribed"}


@router.post("/run-date-reminders")
def run_date_reminders(
    x_cron_secret: str | None = Header(default=None, alias="X-Cron-Secret"),
    db_factory: Callable[[], AbstractContextManager[DbConnection]] = Depends(
        get_db_session_factory
    ),
) -> dict[str, int]:
    """Trigger today's exchange-date push notifications (guarded by PUSH_CRON_SECRET)."""
    expected = get_settings().push_cron_secret.strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Push reminder cron secret is not configured.",
        )
    if not x_cron_secret or not hmac.compare_digest(x_cron_secret, expected):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid cron secret.",
        )

    notified = dispatch_exchange_date_reminders(db_factory)
    return {"notified": notified}
