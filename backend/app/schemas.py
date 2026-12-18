from datetime import date, datetime
from typing import Literal
from urllib.parse import urlparse
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class WishlistItem(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    url: str | None = Field(default=None, max_length=500)
    notes: str = Field(default="", max_length=280)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Wishlist item title cannot be empty.")
        return cleaned

    @field_validator("url")
    @classmethod
    def validate_safe_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Item links must begin with http:// or https://.")
        return cleaned

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, value: str) -> str:
        return value.strip()


class InvitePreviewResponse(BaseModel):
    exchange_id: UUID
    title: str
    description: str
    budget_amount: float | None
    currency: str
    exchange_date: date | None
    status: str
    participant_count: int
    target_participants: int | None = None


class JoinExchangeRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)
    alias: str = Field(default="", max_length=40)
    wishlist_items: list[WishlistItem] = Field(default_factory=list, max_length=20)
    dislikes: str = Field(default="", max_length=500)
    delivery_notes: str = Field(default="", max_length=500)

    @field_validator("display_name")
    @classmethod
    def clean_display_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Display name cannot be empty.")
        return cleaned

    @field_validator("alias", "dislikes", "delivery_notes")
    @classmethod
    def clean_optional_text(cls, value: str) -> str:
        return value.strip()


class JoinExchangeResponse(BaseModel):
    exchange_id: UUID
    participant_id: UUID
    already_joined: bool


class DrawResponse(BaseModel):
    exchange_id: UUID
    status: str
    participant_count: int
    drawn_at: datetime


class ReceiptStatusResponse(BaseModel):
    exchange_id: UUID
    status: str
    confirmed_count: int
    total_count: int
    received: bool


class ResetDrawResponse(BaseModel):
    exchange_id: UUID
    status: str


class AnonymousMessageCreateRequest(BaseModel):
    assignment_id: UUID
    sender_role: Literal["santa", "recipient"]
    body: str = Field(min_length=1, max_length=1000)

    @field_validator("body")
    @classmethod
    def clean_body(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty.")
        return cleaned


class AnonymousMessageResponse(BaseModel):
    id: UUID
    exchange_id: UUID
    assignment_id: UUID
    sender_role: Literal["santa", "recipient"]
    body: str
    created_at: datetime


class QaWebhookEventRequest(BaseModel):
    event: str = Field(default="message_created", min_length=1, max_length=64)
    assignment_id: UUID | None = None


class QaWebhookResponse(BaseModel):
    status: str
    delivered: int


class PushSubscriptionKeys(BaseModel):
    p256dh: str = Field(min_length=16, max_length=256)
    auth: str = Field(min_length=8, max_length=128)


class PushSubscribeRequest(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2048)
    keys: PushSubscriptionKeys


class PushUnsubscribeRequest(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2048)


class VapidPublicKeyResponse(BaseModel):
    enabled: bool
    public_key: str | None = None


class ThankYouCreateRequest(BaseModel):
    reaction: Literal[
        "nailed_it",
        "total_surprise",
        "wishlist_hit",
        "made_my_day",
        "so_thoughtful",
    ]
    note: str = Field(default="", max_length=200)

    @field_validator("note")
    @classmethod
    def clean_note(cls, value: str) -> str:
        return value.strip()


class ThankYouResponse(BaseModel):
    id: UUID
    exchange_id: UUID
    assignment_id: UUID
    reaction: str
    note: str
    created_at: datetime


class FunRatingCreateRequest(BaseModel):
    stars: int = Field(ge=1, le=5)
    banter: str = Field(min_length=1, max_length=200)
    vote_compile: bool

    @field_validator("banter")
    @classmethod
    def clean_banter(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Banter note cannot be empty.")
        return cleaned


class FunRatingResponse(BaseModel):
    id: UUID
    exchange_id: UUID
    stars: int
    banter: str
    vote_compile: bool
    created_at: datetime


class FunRatingEntry(BaseModel):
    rank: int
    recipient_name: str
    stars: int
    banter: str
    created_at: datetime


class FunRatingSummaryResponse(BaseModel):
    exchange_id: UUID
    total_participants: int
    submitted_count: int
    yes_count: int
    no_count: int
    unlocked: bool
    entries: list[FunRatingEntry]
