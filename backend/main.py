"""FastAPI application, HTTP endpoints, and SSE streaming for Live Auction."""
from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from typing import Any, Callable, Optional

from fastapi import FastAPI, Header, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from backend.auction_service import (
    AuctionError,
    AuctionService,
    IdempotencyConflictError,
)
from backend.database import Database
from backend.pubsub import PubSub
from backend.schemas import (
    AuctionCreateRequest,
    AuctionListResponse,
    AuctionResponse,
    BidCreateRequest,
    BidListResponse,
    BidOutcomeResponse,
    ErrorResponse,
    HealthResponse,
)


def _format_sse(event_type: str, version: int, payload: dict[str, Any]) -> str:
    return f"id: {version}\nevent: {event_type}\ndata: {json.dumps(payload)}\n\n"


def create_app(
    db_path: Optional[str] = None,
    clock_ms: Optional[Callable[[], int]] = None,
    reaper_interval_s: float = 0.25,
    max_subscriber_queue: int = 32,
) -> FastAPI:
    resolved_db_path = db_path or os.environ.get("AUCTION_DB_PATH", "auction.db")
    db = Database(resolved_db_path)
    pubsub = PubSub(max_queue=max_subscriber_queue)
    service = AuctionService(
        db=db,
        clock_ms=clock_ms,
        on_event=lambda aid, ev: pubsub.publish(aid, ev),
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        stop_event = asyncio.Event()
        await asyncio.to_thread(service.reap_expired)

        async def _reap_loop() -> None:
            while not stop_event.is_set():
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=reaper_interval_s)
                except asyncio.TimeoutError:
                    await asyncio.to_thread(service.reap_expired)

        reaper_task = asyncio.create_task(_reap_loop())
        try:
            yield
        finally:
            stop_event.set()
            await reaper_task
            db.close()

    app = FastAPI(
        title="Live Auction API",
        version="1.0.0",
        description="SQLite-backed live auction bidding API with anti-sniping extensions and SSE updates.",
        lifespan=lifespan,
    )

    app.state.db = db
    app.state.pubsub = pubsub
    app.state.service = service

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AuctionError)
    async def auction_error_handler(request: Request, exc: AuctionError) -> JSONResponse:
        if isinstance(exc, IdempotencyConflictError):
            return JSONResponse(
                status_code=exc.status_code,
                content=BidOutcomeResponse(
                    accepted=False,
                    reason=exc.code,
                    message=exc.message,
                ).model_dump(),
            )
        return JSONResponse(
            status_code=exc.status_code,
            content=ErrorResponse(error=exc.code, message=exc.message).model_dump(),
        )

    @app.get("/health", response_model=HealthResponse, tags=["System"])
    def health() -> HealthResponse:
        db.health_check()
        return HealthResponse(status="ok", db="ok", server_time_ms=service.now_ms())

    @app.post(
        "/auctions",
        response_model=AuctionResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["Auctions"],
    )
    def create_auction(payload: AuctionCreateRequest) -> dict[str, Any]:
        return service.create_auction(
            title=payload.title,
            description=payload.description,
            starting_price=payload.starting_price,
            min_increment=payload.min_increment,
            duration_seconds=payload.duration_seconds,
        )

    @app.get("/auctions", response_model=AuctionListResponse, tags=["Auctions"])
    def list_auctions() -> dict[str, Any]:
        auctions = service.list_auctions()
        return {"auctions": auctions, "server_time_ms": service.now_ms()}

    @app.get(
        "/auctions/{auction_id}",
        response_model=AuctionResponse,
        responses={404: {"model": ErrorResponse}},
        tags=["Auctions"],
    )
    def get_auction(auction_id: str) -> dict[str, Any]:
        return service.get_auction(auction_id)

    @app.post(
        "/auctions/{auction_id}/bids",
        response_model=BidOutcomeResponse,
        responses={
            404: {"model": ErrorResponse},
            409: {"model": BidOutcomeResponse},
        },
        tags=["Bids"],
    )
    def place_bid(auction_id: str, payload: BidCreateRequest) -> JSONResponse:
        res = service.place_bid(
            auction_id=auction_id,
            bidder=payload.bidder,
            amount=payload.amount,
            idempotency_key=payload.idempotency_key,
        )
        http_status = status.HTTP_200_OK if res.accepted else status.HTTP_409_CONFLICT
        return JSONResponse(status_code=http_status, content=res.to_dict())

    @app.get(
        "/auctions/{auction_id}/bids",
        response_model=BidListResponse,
        responses={404: {"model": ErrorResponse}},
        tags=["Bids"],
    )
    def get_bids(auction_id: str) -> dict[str, Any]:
        return {"bids": service.get_bids(auction_id)}

    @app.get(
        "/auctions/{auction_id}/stream",
        responses={404: {"model": ErrorResponse}},
        tags=["Streaming"],
    )
    async def stream_auction(
        auction_id: str,
        request: Request,
        last_version: Optional[int] = Query(default=None, ge=0),
        last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        resume_version: Optional[int] = last_version
        if resume_version is None and last_event_id is not None:
            try:
                parsed = int(last_event_id.strip())
                if parsed >= 0:
                    resume_version = parsed
            except ValueError:
                resume_version = None

        # Subscribe BEFORE reading initial snapshot so no update between read and subscribe is missed
        sub = pubsub.subscribe(auction_id)
        try:
            snap = await asyncio.to_thread(service.get_auction, auction_id)
        except Exception:
            pubsub.unsubscribe(auction_id, sub)
            raise

        async def event_generator():
            highest_sent_version = resume_version if resume_version is not None else 0
            try:
                snap_version = int(snap["version"])
                if snap_version > highest_sent_version:
                    snapshot_payload = {
                        "type": "snapshot",
                        "version": snap_version,
                        "server_time_ms": snap["server_time_ms"],
                        "auction": snap,
                    }
                    highest_sent_version = snap_version
                    yield _format_sse("snapshot", snap_version, snapshot_payload)

                if snap["status"] == "closed":
                    closed_payload = {
                        "type": "closed",
                        "version": snap_version,
                        "server_time_ms": snap["server_time_ms"],
                        "auction": snap,
                    }
                    yield _format_sse("closed", snap_version, closed_payload)
                    return

                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(sub.queue.get(), timeout=15.0)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue

                    ev_version = int(ev.get("version", 0))
                    if ev_version <= highest_sent_version:
                        continue
                    highest_sent_version = ev_version
                    ev_type = ev.get("type", "bid")
                    yield _format_sse(ev_type, ev_version, ev)
                    if ev_type == "closed":
                        break
            except asyncio.CancelledError:
                pass
            finally:
                pubsub.unsubscribe(auction_id, sub)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return app


app = create_app()
