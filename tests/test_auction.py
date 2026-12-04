"""Unit, boundary, concurrency, idempotency, and persistence tests for AuctionService."""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from backend.auction_service import (
    AuctionNotFoundError,
    AuctionService,
    IdempotencyConflictError,
    InvalidAuctionRequestError,
)
from backend.database import Database


class FakeClock:
    def __init__(self, initial_ms: int = 1_000_000) -> None:
        self._lock = threading.Lock()
        self._now_ms = initial_ms

    def __call__(self) -> int:
        with self._lock:
            return self._now_ms

    def advance(self, delta_ms: int) -> int:
        with self._lock:
            self._now_ms += delta_ms
            return self._now_ms


@pytest.fixture
def env(tmp_path: Path):
    db = Database(str(tmp_path / "auction_test.db"))
    clock = FakeClock()
    events: list[tuple[str, dict]] = []
    events_lock = threading.Lock()

    def on_event(aid: str, ev: dict) -> None:
        with events_lock:
            events.append((aid, ev))

    service = AuctionService(db=db, clock_ms=clock, on_event=on_event)
    auction = service.create_auction(
        title="Vintage Watch",
        description="1960s mechanical chronograph",
        starting_price=10_000,
        min_increment=500,
        duration_seconds=120,
    )
    yield service, db, clock, auction["id"], events
    db.close()


def test_accepts_first_bid_at_starting_price(env):
    service, _, _, aid, _ = env
    res = service.place_bid(aid, "alice", 10_000)
    assert res.accepted is True
    assert res.reason == "ok"
    assert res.seq == 1
    assert res.auction["current_price"] == 10_000
    assert res.auction["highest_bidder"] == "alice"
    assert res.auction["bid_count"] == 1
    assert res.auction["version"] == 2


def test_rejects_invalid_amounts_and_below_minimum_increment(env):
    service, _, _, aid, _ = env

    below_start = service.place_bid(aid, "alice", 9_999)
    assert below_start.accepted is False
    assert below_start.reason == "bid_too_low"
    assert below_start.auction["bid_count"] == 0

    first = service.place_bid(aid, "alice", 10_000)
    assert first.accepted is True

    below_inc = service.place_bid(aid, "bob", 10_499)
    assert below_inc.accepted is False
    assert below_inc.reason == "bid_too_low"

    exact_inc = service.place_bid(aid, "bob", 10_500)
    assert exact_inc.accepted is True
    assert exact_inc.seq == 2
    assert exact_inc.auction["current_price"] == 10_500
    assert exact_inc.auction["highest_bidder"] == "bob"

    with pytest.raises(InvalidAuctionRequestError):
        service.place_bid(aid, "", 12_000)
    with pytest.raises(InvalidAuctionRequestError):
        service.place_bid(aid, "carol", 0)
    with pytest.raises(InvalidAuctionRequestError):
        service.place_bid(aid, "carol", -500)
    with pytest.raises(InvalidAuctionRequestError):
        service.place_bid(aid, "carol", 120.5)  # type: ignore[arg-type]
    with pytest.raises(InvalidAuctionRequestError):
        service.place_bid(aid, "carol", True)  # type: ignore[arg-type]
    with pytest.raises(AuctionNotFoundError):
        service.place_bid("nonexistent", "carol", 12_000)


def test_rejects_self_outbid(env):
    service, _, _, aid, _ = env
    assert service.place_bid(aid, "alice", 10_000).accepted is True
    res = service.place_bid(aid, "alice", 15_000)
    assert res.accepted is False
    assert res.reason == "already_highest_bidder"
    assert res.auction["bid_count"] == 1
    assert res.auction["current_price"] == 10_000


def test_no_extension_outside_final_30_seconds(env):
    service, _, clock, aid, _ = env
    initial_end = service.get_auction(aid)["end_time_ms"]
    clock.advance(120_000 - 30_001)  # 30.001 seconds remaining
    res = service.place_bid(aid, "alice", 10_000)
    assert res.accepted is True
    assert res.extended is False
    assert res.auction["end_time_ms"] == initial_end
    assert res.auction["extension_count"] == 0


def test_extension_at_exact_30_second_boundary_and_repeated_extensions(env):
    service, _, clock, aid, _ = env
    initial_end = service.get_auction(aid)["end_time_ms"]
    clock.advance(120_000 - 30_000)  # exactly 30,000 ms remaining
    r1 = service.place_bid(aid, "alice", 10_000)
    assert r1.accepted is True
    assert r1.extended is True
    assert r1.auction["end_time_ms"] == initial_end + 30_000
    assert r1.auction["extension_count"] == 1

    # Advance 40s: now 20s left on extended deadline -> extends again by 30s
    clock.advance(40_000)
    r2 = service.place_bid(aid, "bob", 10_500)
    assert r2.accepted is True
    assert r2.extended is True
    assert r2.auction["end_time_ms"] == initial_end + 60_000
    assert r2.auction["extension_count"] == 2


def test_rejected_bids_never_extend_auction(env):
    service, _, clock, aid, _ = env
    assert service.place_bid(aid, "alice", 10_000).accepted is True
    end_before = service.get_auction(aid)["end_time_ms"]
    version_before = service.get_auction(aid)["version"]

    clock.advance(105_000)  # 15 seconds left (inside extension window)

    # Low bid rejected -> no extension
    low = service.place_bid(aid, "bob", 10_100)
    assert low.accepted is False
    assert low.extended is False
    assert low.auction["end_time_ms"] == end_before
    assert low.auction["extension_count"] == 0
    assert low.auction["version"] == version_before

    # Self-outbid rejected -> no extension
    self_bid = service.place_bid(aid, "alice", 20_000)
    assert self_bid.accepted is False
    assert self_bid.extended is False
    assert self_bid.auction["end_time_ms"] == end_before
    assert self_bid.auction["extension_count"] == 0
    assert self_bid.auction["version"] == version_before

    # Advance past deadline -> closed bid rejected -> no extension
    clock.advance(15_000)
    late = service.place_bid(aid, "bob", 50_000)
    assert late.accepted is False
    assert late.reason == "auction_closed"
    assert late.extended is False
    assert late.auction["end_time_ms"] == end_before
    assert late.auction["extension_count"] == 0


def test_exact_deadline_boundary(env):
    service, _, clock, aid, _ = env
    # 1ms before deadline is accepted (and extends)
    clock.advance(119_999)
    r1 = service.place_bid(aid, "alice", 10_000)
    assert r1.accepted is True
    assert r1.extended is True

    # Advance to exact new deadline -> rejected
    new_end = r1.auction["end_time_ms"]
    clock.advance(new_end - clock())
    assert clock() == new_end
    r2 = service.place_bid(aid, "bob", 20_000)
    assert r2.accepted is False
    assert r2.reason == "auction_closed"
    assert r2.auction["status"] == "closed"
    assert r2.auction["winner"] == "alice"
    assert r2.auction["final_price"] == 10_000


def test_single_winner_and_no_bids_no_winner(env):
    service, _, clock, aid, events = env
    empty = service.create_auction("Empty Item", "", 1000, 100, 30)

    service.place_bid(aid, "alice", 10_000)
    service.place_bid(aid, "bob", 11_000)

    clock.advance(200_000)
    for _ in range(4):
        service.reap_expired()
        service.get_auction(aid)
        service.place_bid(aid, "carol", 99_999)

    snap = service.get_auction(aid)
    assert snap["status"] == "closed"
    assert snap["winner"] == "bob"
    assert snap["final_price"] == 11_000

    empty_snap = service.get_auction(empty["id"])
    assert empty_snap["status"] == "closed"
    assert empty_snap["winner"] is None
    assert empty_snap["final_price"] is None

    closed_events_aid = [ev for a, ev in events if a == aid and ev["type"] == "closed"]
    assert len(closed_events_aid) == 1


def test_simultaneous_equal_value_bids_exactly_one_accepted(env):
    service, _, _, aid, _ = env
    num_threads = 60
    barrier = threading.Barrier(num_threads)
    results = []
    res_lock = threading.Lock()

    def bid_worker(idx: int) -> None:
        barrier.wait()
        r = service.place_bid(aid, f"user_{idx}", 10_000)
        with res_lock:
            results.append(r)

    threads = [threading.Thread(target=bid_worker, args=(i,)) for i in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    accepted = [r for r in results if r.accepted]
    rejected = [r for r in results if not r.accepted]
    assert len(accepted) == 1
    assert len(rejected) == num_threads - 1
    assert all(r.reason == "bid_too_low" for r in rejected)

    snap = service.get_auction(aid)
    assert snap["bid_count"] == 1
    assert snap["highest_bidder"] == accepted[0].auction["highest_bidder"]


def test_concurrent_different_value_bids_preserve_invariants(env):
    service, _, clock, aid, _ = env
    clock.advance(100_000)  # inside extension window (20s remaining)
    initial_end = service.get_auction(aid)["end_time_ms"]

    num_threads = 25
    bids_per_thread = 15
    barrier = threading.Barrier(num_threads)

    def bid_worker(tid: int) -> None:
        barrier.wait()
        for j in range(bids_per_thread):
            amount = 10_000 + ((tid * bids_per_thread + j) % 200) * 500
            service.place_bid(aid, f"bidder_{tid}", amount)

    threads = [threading.Thread(target=bid_worker, args=(i,)) for i in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    log = service.get_bids(aid)
    assert len(log) >= 1
    amounts = [b["amount"] for b in log]
    assert amounts == sorted(amounts)
    assert len(set(amounts)) == len(amounts)
    assert [b["seq"] for b in log] == list(range(1, len(log) + 1))
    assert all(b2["amount"] - b1["amount"] >= 500 for b1, b2 in zip(log, log[1:]))
    assert all(b2["bidder"] != b1["bidder"] for b1, b2 in zip(log, log[1:]))

    snap = service.get_auction(aid)
    assert snap["bid_count"] == len(log)
    assert snap["current_price"] == amounts[-1]
    assert snap["highest_bidder"] == log[-1]["bidder"]
    assert snap["end_time_ms"] == initial_end + 30_000 * snap["extension_count"]

    clock.advance(10_000_000)
    closed_snap = service.get_auction(aid)
    assert closed_snap["status"] == "closed"
    assert closed_snap["winner"] == log[-1]["bidder"]
    assert closed_snap["final_price"] == amounts[-1]


def test_bid_versus_closure_race_single_authoritative_outcome(env):
    service, _, clock, aid, _ = env
    clock.advance(119_990)  # 10ms before close
    stop = threading.Event()

    def ticker() -> None:
        for _ in range(30):
            clock.advance(1)
            service.reap_expired()
            time.sleep(0.0005)
        stop.set()

    def bidder(tid: int) -> None:
        step = 0
        while not stop.is_set():
            step += 1
            service.place_bid(aid, f"racer_{tid}", 10_000 + tid * 500 + step * 5000)

    threads = [threading.Thread(target=bidder, args=(i,)) for i in range(6)] + [
        threading.Thread(target=ticker)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    clock.advance(1_000_000)
    snap = service.get_auction(aid)
    log = service.get_bids(aid)
    assert snap["status"] == "closed"
    assert len(log) >= 1
    assert snap["winner"] == log[-1]["bidder"]
    assert snap["final_price"] == log[-1]["amount"]
    assert all(b["created_at_ms"] < snap["end_time_ms"] for b in log)


def test_idempotency_replay_and_conflict_rejection(env):
    service, _, _, aid, _ = env

    r1 = service.place_bid(aid, "alice", 10_000, idempotency_key="idem-1")
    r2 = service.place_bid(aid, "alice", 10_000, idempotency_key="idem-1")
    assert r1.accepted is True and r1.replayed is False
    assert r2.accepted is True and r2.replayed is True
    assert r2.seq == 1
    assert service.get_auction(aid)["bid_count"] == 1

    # Conflicting amount on same key must raise IdempotencyConflictError
    with pytest.raises(IdempotencyConflictError):
        service.place_bid(aid, "alice", 12_000, idempotency_key="idem-1")

    # Conflicting bidder on same key must raise IdempotencyConflictError
    with pytest.raises(IdempotencyConflictError):
        service.place_bid(aid, "bob", 10_000, idempotency_key="idem-1")

    # Rejected bid with idempotency key also replays deterministically
    rej1 = service.place_bid(aid, "bob", 10_100, idempotency_key="idem-low")
    rej2 = service.place_bid(aid, "bob", 10_100, idempotency_key="idem-low")
    assert rej1.accepted is False and rej1.reason == "bid_too_low" and rej1.replayed is False
    assert rej2.accepted is False and rej2.reason == "bid_too_low" and rej2.replayed is True


def test_multiple_independent_auctions(env):
    service, _, clock, aid1, _ = env
    a2 = service.create_auction("Art Print", "Signed", 5_000, 250, 60)
    aid2 = a2["id"]

    assert service.place_bid(aid1, "alice", 10_000).accepted is True
    assert service.place_bid(aid2, "bob", 5_000).accepted is True

    # Advance past aid2 deadline (60s) while aid1 (120s) remains open
    clock.advance(60_000)
    s1 = service.get_auction(aid1)
    s2 = service.get_auction(aid2)
    assert s1["status"] == "open" and s1["winner"] is None
    assert s2["status"] == "closed" and s2["winner"] == "bob"

    assert service.place_bid(aid1, "carol", 10_500).accepted is True
    assert service.place_bid(aid2, "carol", 6_000).reason == "auction_closed"


def test_sqlite_persistence_across_restart(tmp_path: Path):
    db_file = str(tmp_path / "persistent.db")
    clock1 = FakeClock(2_000_000)
    db1 = Database(db_file)
    svc1 = AuctionService(db=db1, clock_ms=clock1)

    created = svc1.create_auction("Rare Coin", "Gold sovereign", 20_000, 1_000, 90)
    aid = created["id"]
    clock1.advance(70_000)  # 20s remaining -> triggers extension
    r1 = svc1.place_bid(aid, "alice", 20_000, idempotency_key="k-a")
    clock1.advance(30_000)  # 20s remaining on extended deadline -> triggers 2nd extension
    r2 = svc1.place_bid(aid, "bob", 22_000, idempotency_key="k-b")
    assert r1.extended is True
    assert r2.extended is True
    before_restart = svc1.get_auction(aid)
    db1.close()

    # Simulate server restart with new Database and AuctionService instance
    clock2 = FakeClock(clock1())
    db2 = Database(db_file)
    svc2 = AuctionService(db=db2, clock_ms=clock2)
    after_restart = svc2.get_auction(aid)

    assert after_restart == before_restart
    assert after_restart["current_price"] == 22_000
    assert after_restart["highest_bidder"] == "bob"
    assert after_restart["bid_count"] == 2
    assert after_restart["extension_count"] == 2
    assert after_restart["version"] == 3

    bids = svc2.get_bids(aid)
    assert len(bids) == 2
    assert [b["bidder"] for b in bids] == ["alice", "bob"]

    # Idempotency survives restart too
    replay = svc2.place_bid(aid, "bob", 22_000, idempotency_key="k-b")
    assert replay.accepted is True and replay.replayed is True and replay.seq == 2
    with pytest.raises(IdempotencyConflictError):
        svc2.place_bid(aid, "bob", 25_000, idempotency_key="k-b")

    # Advancing clock past extended deadline closes cleanly on new instance
    clock2.advance(200_000)
    closed = svc2.get_auction(aid)
    assert closed["status"] == "closed"
    assert closed["winner"] == "bob"
    assert closed["final_price"] == 22_000
    db2.close()
