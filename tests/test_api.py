"""API endpoint, CORS, validation, and SSE streaming tests."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.main import create_app


class FakeClock:
    def __init__(self, initial_ms: int = 5_000_000) -> None:
        self.t = initial_ms

    def __call__(self) -> int:
        return self.t

    def advance(self, ms: int) -> None:
        self.t += ms


def _parse_sse_frames(raw_lines: list[str]) -> list[dict]:
    frames: list[dict] = []
    cur: dict[str, str] = {}
    for line in raw_lines:
        if line == "":
            if "data" in cur:
                frames.append(
                    {
                        "id": cur.get("id"),
                        "event": cur.get("event"),
                        "data": json.loads(cur["data"]),
                    }
                )
            cur = {}
        elif line.startswith(":"):
            continue
        elif ":" in line:
            k, v = line.split(":", 1)
            cur[k.strip()] = v.lstrip()
    return frames


def test_health_and_auction_crud_and_bidding_endpoints(tmp_path: Path):
    clock = FakeClock()
    app = create_app(db_path=str(tmp_path / "api.db"), clock_ms=clock, reaper_interval_s=0.05)

    with TestClient(app) as client:
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json() == {"status": "ok", "db": "ok", "server_time_ms": 5_000_000}

        # Create auction
        create_resp = client.post(
            "/auctions",
            json={
                "title": "Mechanical Keyboard",
                "description": "Custom aluminum chassis",
                "starting_price": 15_000,
                "min_increment": 500,
                "duration_seconds": 60,
            },
        )
        assert create_resp.status_code == 201
        created = create_resp.json()
        aid = created["id"]
        expected_fields = {
            "id",
            "title",
            "description",
            "starting_price",
            "current_price",
            "min_increment",
            "highest_bidder",
            "end_time_ms",
            "server_time_ms",
            "status",
            "winner",
            "bid_count",
            "extension_count",
            "version",
        }
        assert expected_fields.issubset(created.keys())
        assert created["current_price"] == 15_000
        assert created["status"] == "open"
        assert created["version"] == 1

        # List & Get
        list_resp = client.get("/auctions")
        assert list_resp.status_code == 200
        assert len(list_resp.json()["auctions"]) == 1

        get_resp = client.get(f"/auctions/{aid}")
        assert get_resp.status_code == 200
        assert get_resp.json()["id"] == aid

        assert client.get("/auctions/missing-id").status_code == 404
        assert client.get("/auctions/missing-id/bids").status_code == 404
        assert client.post("/auctions/missing-id/bids", json={"bidder": "alice", "amount": 100}).status_code == 404
        assert client.get("/auctions/missing-id/stream").status_code == 404

        docs = client.get("/docs")
        assert docs.status_code == 200
        openapi = client.get("/openapi.json")
        assert openapi.status_code == 200
        assert "/auctions/{auction_id}/bids" in openapi.json()["paths"]

        # Validation errors (float amount, <= 0, empty title)
        assert client.post(f"/auctions/{aid}/bids", json={"bidder": "al", "amount": 150.5}).status_code == 422
        assert client.post(f"/auctions/{aid}/bids", json={"bidder": "", "amount": 15000}).status_code == 422
        assert client.post("/auctions", json={"title": " ", "starting_price": 100, "min_increment": 10, "duration_seconds": 30}).status_code == 422

        # Valid first bid
        b1 = client.post(
            f"/auctions/{aid}/bids",
            json={"bidder": "alice", "amount": 15_000, "idempotency_key": "req-1"},
        )
        assert b1.status_code == 200
        assert b1.json()["accepted"] is True
        assert b1.json()["seq"] == 1

        # Idempotent replay
        b1_retry = client.post(
            f"/auctions/{aid}/bids",
            json={"bidder": "alice", "amount": 15_000, "idempotency_key": "req-1"},
        )
        assert b1_retry.status_code == 200
        assert b1_retry.json()["replayed"] is True

        # Idempotency conflict -> 409
        b1_conflict = client.post(
            f"/auctions/{aid}/bids",
            json={"bidder": "alice", "amount": 16_000, "idempotency_key": "req-1"},
        )
        assert b1_conflict.status_code == 409
        assert b1_conflict.json()["reason"] == "idempotency_conflict"

        # Bid too low -> 409
        b_low = client.post(f"/auctions/{aid}/bids", json={"bidder": "bob", "amount": 15_200})
        assert b_low.status_code == 409
        assert b_low.json()["reason"] == "bid_too_low"

        # Bid in final 30s extends deadline
        clock.advance(45_000)
        b2 = client.post(f"/auctions/{aid}/bids", json={"bidder": "bob", "amount": 15_500})
        assert b2.status_code == 200
        assert b2.json()["extended"] is True
        assert b2.json()["auction"]["extension_count"] == 1

        # Bid history
        hist = client.get(f"/auctions/{aid}/bids")
        assert hist.status_code == 200
        assert [x["bidder"] for x in hist.json()["bids"]] == ["alice", "bob"]


def test_cors_configured_for_vite_origins(tmp_path: Path):
    app = create_app(db_path=str(tmp_path / "cors.db"))
    with TestClient(app) as client:
        for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
            r = client.get("/health", headers={"Origin": origin})
            assert r.status_code == 200
            assert r.headers.get("access-control-allow-origin") == origin

        disallowed = client.get("/health", headers={"Origin": "http://evil.example.com"})
        assert disallowed.status_code == 200
        assert "access-control-allow-origin" not in disallowed.headers


def test_sse_live_updates_reconnect_and_cleanup(tmp_path: Path):
    async def run() -> None:
        clock = FakeClock()
        app = create_app(
            db_path=str(tmp_path / "sse.db"),
            clock_ms=clock,
            reaper_interval_s=0.05,
            max_subscriber_queue=4,
        )

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                create_resp = await client.post(
                    "/auctions",
                    json={
                        "title": "Camera Lens",
                        "description": "50mm f/1.4",
                        "starting_price": 5_000,
                        "min_increment": 500,
                        "duration_seconds": 60,
                    },
                )
                assert create_resp.status_code == 201
                aid = create_resp.json()["id"]

                collected: list[dict] = []

                async def consume_stream() -> None:
                    async with client.stream("GET", f"/auctions/{aid}/stream") as resp:
                        assert resp.status_code == 200
                        buf: list[str] = []
                        async for line in resp.aiter_lines():
                            buf.append(line)
                            if line == "":
                                collected.extend(_parse_sse_frames(buf))
                                buf = []
                                if collected and collected[-1]["event"] == "closed":
                                    break

                stream_task = asyncio.create_task(consume_stream())
                # Wait briefly until subscriber is registered
                for _ in range(50):
                    if app.state.pubsub.subscriber_count(aid) == 1:
                        break
                    await asyncio.sleep(0.01)
                assert app.state.pubsub.subscriber_count(aid) == 1

                r1 = await client.post(
                    f"/auctions/{aid}/bids", json={"bidder": "alice", "amount": 5_000}
                )
                assert r1.status_code == 200
                r2 = await client.post(
                    f"/auctions/{aid}/bids", json={"bidder": "bob", "amount": 5_500}
                )
                assert r2.status_code == 200

                # Advance past deadline so background reaper closes and emits closed event
                clock.advance(65_000)
                await asyncio.wait_for(stream_task, timeout=3.0)

                # Subscriber must be cleaned up after stream ends
                assert app.state.pubsub.subscriber_count(aid) == 0

                event_types = [f["event"] for f in collected]
                versions = [f["data"]["version"] for f in collected]
                assert event_types == ["snapshot", "bid", "bid", "closed"]
                assert versions == [1, 2, 3, 4]
                assert collected[-1]["data"]["auction"]["winner"] == "bob"

                # Reconnect test with Last-Event-ID=2 should skip v1 & v2 and deliver v4 closed snapshot
                reconn_frames: list[dict] = []
                async with client.stream(
                    "GET",
                    f"/auctions/{aid}/stream",
                    headers={"Last-Event-ID": "2"},
                ) as resp2:
                    assert resp2.status_code == 200
                    buf2: list[str] = []
                    async for line in resp2.aiter_lines():
                        buf2.append(line)
                        if line == "":
                            reconn_frames.extend(_parse_sse_frames(buf2))
                            buf2 = []
                assert [f["data"]["version"] for f in reconn_frames] == [4, 4]
                assert [f["event"] for f in reconn_frames] == ["snapshot", "closed"]

                # Stale version suppression on PubSub directly
                app.state.pubsub.publish(
                    aid,
                    {"type": "bid", "version": 2, "auction": {"id": aid, "version": 2}},
                )
                assert app.state.pubsub._latest_version[aid] == 4

    asyncio.run(run())


def test_pubsub_bounded_queue_drops_oldest_and_cleans_up():
    from backend.pubsub import PubSub

    async def run() -> None:
        ps = PubSub(max_queue=2)
        sub = ps.subscribe("a1")
        for v in (1, 2, 3, 4):
            ps.publish("a1", {"type": "bid", "version": v, "auction": {"id": "a1", "version": v}})
        assert sub.queue.qsize() == 2
        e1 = sub.queue.get_nowait()
        e2 = sub.queue.get_nowait()
        assert (e1["version"], e2["version"]) == (3, 4)

        # Stale version ignored
        ps.publish("a1", {"type": "bid", "version": 2, "auction": {"id": "a1", "version": 2}})
        assert sub.queue.empty()

        ps.unsubscribe("a1", sub)
        assert ps.subscriber_count("a1") == 0

    asyncio.run(run())
