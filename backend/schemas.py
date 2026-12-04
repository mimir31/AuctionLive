"""Pydantic request and response schemas for the Live Auction API."""
from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator


def _require_non_empty_str(value: str, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must not be empty")
    return stripped


class AuctionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=200, description="Auction title")
    description: str = Field(default="", max_length=2000, description="Auction description")
    starting_price: StrictInt = Field(..., gt=0, description="Starting price in integer minor units")
    min_increment: StrictInt = Field(..., gt=0, description="Minimum bid increment in integer minor units")
    duration_seconds: StrictInt = Field(..., gt=0, description="Auction duration in seconds")

    @field_validator("title")
    @classmethod
    def validate_title(cls, v: str) -> str:
        return _require_non_empty_str(v, "title")

    @field_validator("description")
    @classmethod
    def validate_description(cls, v: str) -> str:
        return v.strip()


class BidCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bidder: str = Field(..., min_length=1, max_length=120, description="Bidder identifier")
    amount: StrictInt = Field(..., gt=0, description="Bid amount in integer minor units")
    idempotency_key: Optional[str] = Field(
        default=None,
        max_length=200,
        description="Optional idempotency key to safely retry a bid",
    )

    @field_validator("bidder")
    @classmethod
    def validate_bidder(cls, v: str) -> str:
        return _require_non_empty_str(v, "bidder")

    @field_validator("idempotency_key")
    @classmethod
    def validate_idempotency_key(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return _require_non_empty_str(v, "idempotency_key")


class AuctionResponse(BaseModel):
    id: str
    title: str
    description: str
    starting_price: int
    current_price: int
    min_increment: int
    min_next_bid: int
    highest_bidder: Optional[str] = None
    created_at_ms: int
    end_time_ms: int
    server_time_ms: int
    status: Literal["open", "closed"]
    winner: Optional[str] = None
    final_price: Optional[int] = None
    bid_count: int
    extension_count: int
    version: int
    closed_at_ms: Optional[int] = None


class AuctionListResponse(BaseModel):
    auctions: list[AuctionResponse]
    server_time_ms: int


class BidRecordResponse(BaseModel):
    seq: int
    auction_id: str
    bidder: str
    amount: int
    created_at_ms: int
    extended: bool


class BidListResponse(BaseModel):
    bids: list[BidRecordResponse]


class BidOutcomeResponse(BaseModel):
    accepted: bool
    reason: str
    message: str
    seq: Optional[int] = None
    extended: bool = False
    replayed: bool = False
    auction: Optional[AuctionResponse] = None


class ErrorResponse(BaseModel):
    error: str
    message: str
    detail: Optional[Any] = None


class HealthResponse(BaseModel):
    status: Literal["ok"]
    db: Literal["ok"]
    server_time_ms: int
