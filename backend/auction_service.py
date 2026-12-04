"""Authoritative SQLite-backed auction service with atomic bidding and anti-sniping."""
from __future__ import annotations

import sqlite3
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Optional

from backend.database import Database

EXTENSION_WINDOW_MS = 30_000
EXTENSION_MS = 30_000


class AuctionError(Exception):
    code = "error"
    status_code = 400

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class AuctionNotFoundError(AuctionError):
    code = "not_found"
    status_code = 404


class InvalidAuctionRequestError(AuctionError):
    code = "invalid_request"
    status_code = 422


class IdempotencyConflictError(AuctionError):
    code = "idempotency_conflict"
    status_code = 409


@dataclass
class BidResult:
    accepted: bool
    reason: str
    message: str
    auction: dict[str, Any]
    seq: Optional[int] = None
    extended: bool = False
    replayed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "reason": self.reason,
            "message": self.message,
            "seq": self.seq,
            "extended": self.extended,
            "replayed": self.replayed,
            "auction": self.auction,
        }


def _validate_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise InvalidAuctionRequestError(f"{name} must be a positive integer")
    return value


def _validate_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidAuctionRequestError(f"{name} must be a non-empty string")
    return value.strip()


class AuctionService:
    """Core auction domain service backed atomically by SQLite."""

    def __init__(
        self,
        db: Database,
        clock_ms: Optional[Callable[[], int]] = None,
        on_event: Optional[Callable[[str, dict[str, Any]], None]] = None,
    ) -> None:
        self._db = db
        self._clock_ms = clock_ms or (lambda: time.time_ns() // 1_000_000)
        self._on_event = on_event or (lambda auction_id, event: None)

    def now_ms(self) -> int:
        return int(self._clock_ms())

    @staticmethod
    def _row_to_snapshot(row: sqlite3.Row, server_time_ms: int) -> dict[str, Any]:
        bid_count = row["bid_count"]
        current_price = row["current_price"]
        min_increment = row["min_increment"]
        min_next_bid = row["starting_price"] if bid_count == 0 else current_price + min_increment
        return {
            "id": row["id"],
            "title": row["title"],
            "description": row["description"],
            "starting_price": row["starting_price"],
            "current_price": current_price,
            "min_increment": min_increment,
            "min_next_bid": min_next_bid,
            "highest_bidder": row["highest_bidder"],
            "created_at_ms": row["created_at_ms"],
            "end_time_ms": row["end_time_ms"],
            "server_time_ms": server_time_ms,
            "status": row["status"],
            "winner": row["winner"],
            "final_price": row["final_price"],
            "bid_count": bid_count,
            "extension_count": row["extension_count"],
            "version": row["version"],
            "closed_at_ms": row["closed_at_ms"],
        }

    def _emit_event(
        self,
        event_type: str,
        snapshot: dict[str, Any],
        bid: Optional[dict[str, Any]] = None,
    ) -> None:
        payload: dict[str, Any] = {
            "type": event_type,
            "version": snapshot["version"],
            "server_time_ms": snapshot["server_time_ms"],
            "auction": snapshot,
        }
        if bid is not None:
            payload["bid"] = bid
        self._on_event(snapshot["id"], payload)

    @staticmethod
    def _settle_row_in_tx(
        conn: sqlite3.Connection, row: sqlite3.Row, now: int
    ) -> tuple[sqlite3.Row, bool]:
        """Transition an expired open auction to closed inside an active write transaction."""
        if row["status"] == "open" and now >= row["end_time_ms"]:
            winner = row["highest_bidder"]
            final_price = row["current_price"] if row["bid_count"] > 0 else None
            closed_at_ms = row["end_time_ms"]
            conn.execute(
                """
                UPDATE auctions
                SET status = 'closed',
                    winner = ?,
                    final_price = ?,
                    closed_at_ms = ?,
                    version = version + 1
                WHERE id = ? AND status = 'open'
                """,
                (winner, final_price, closed_at_ms, row["id"]),
            )
            updated = conn.execute(
                "SELECT * FROM auctions WHERE id = ?", (row["id"],)
            ).fetchone()
            return updated, True
        return row, False

    def _settle_if_expired(self, auction_id: str) -> Optional[dict[str, Any]]:
        """Atomically settle a single auction if its deadline has passed."""
        closed_snapshot: Optional[dict[str, Any]] = None
        with self._db.write_transaction() as conn:
            now = self.now_ms()
            row = conn.execute(
                "SELECT * FROM auctions WHERE id = ?", (auction_id,)
            ).fetchone()
            if row is None:
                return None
            updated, closed_now = self._settle_row_in_tx(conn, row, now)
            if closed_now:
                closed_snapshot = self._row_to_snapshot(updated, now)
        if closed_snapshot is not None:
            self._emit_event("closed", closed_snapshot)
        return closed_snapshot

    def create_auction(
        self,
        title: str,
        description: str,
        starting_price: int,
        min_increment: int,
        duration_seconds: int,
    ) -> dict[str, Any]:
        clean_title = _validate_non_empty_str(title, "title")
        if not isinstance(description, str):
            raise InvalidAuctionRequestError("description must be a string")
        clean_desc = description.strip()
        start_p = _validate_positive_int(starting_price, "starting_price")
        min_inc = _validate_positive_int(min_increment, "min_increment")
        dur_s = _validate_positive_int(duration_seconds, "duration_seconds")

        auction_id = uuid.uuid4().hex[:12]
        with self._db.write_transaction() as conn:
            now = self.now_ms()
            end_time_ms = now + dur_s * 1000
            conn.execute(
                """
                INSERT INTO auctions (
                    id, title, description, starting_price, current_price,
                    min_increment, highest_bidder, created_at_ms, end_time_ms,
                    status, winner, final_price, bid_count, extension_count,
                    version, closed_at_ms
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, 'open', NULL, NULL, 0, 0, 1, NULL)
                """,
                (auction_id, clean_title, clean_desc, start_p, start_p, min_inc, now, end_time_ms),
            )
            row = conn.execute(
                "SELECT * FROM auctions WHERE id = ?", (auction_id,)
            ).fetchone()
            return self._row_to_snapshot(row, now)

    def get_auction(self, auction_id: str) -> dict[str, Any]:
        conn = self._db.get_connection()
        now = self.now_ms()
        row = conn.execute(
            "SELECT * FROM auctions WHERE id = ?", (auction_id,)
        ).fetchone()
        if row is None:
            raise AuctionNotFoundError(f"Auction '{auction_id}' not found")

        if row["status"] == "open" and now >= row["end_time_ms"]:
            settled = self._settle_if_expired(auction_id)
            if settled is not None:
                return settled
            now = self.now_ms()
            row = conn.execute(
                "SELECT * FROM auctions WHERE id = ?", (auction_id,)
            ).fetchone()
        return self._row_to_snapshot(row, now)

    def list_auctions(self) -> list[dict[str, Any]]:
        self.reap_expired()
        conn = self._db.get_connection()
        now = self.now_ms()
        rows = conn.execute(
            "SELECT * FROM auctions ORDER BY created_at_ms DESC, rowid DESC"
        ).fetchall()
        return [self._row_to_snapshot(row, now) for row in rows]

    def get_bids(self, auction_id: str) -> list[dict[str, Any]]:
        conn = self._db.get_connection()
        exists = conn.execute(
            "SELECT 1 FROM auctions WHERE id = ?", (auction_id,)
        ).fetchone()
        if exists is None:
            raise AuctionNotFoundError(f"Auction '{auction_id}' not found")
        rows = conn.execute(
            """
            SELECT seq, auction_id, bidder, amount, created_at_ms, extended
            FROM bids
            WHERE auction_id = ?
            ORDER BY seq ASC
            """,
            (auction_id,),
        ).fetchall()
        return [
            {
                "seq": r["seq"],
                "auction_id": r["auction_id"],
                "bidder": r["bidder"],
                "amount": r["amount"],
                "created_at_ms": r["created_at_ms"],
                "extended": bool(r["extended"]),
            }
            for r in rows
        ]

    def place_bid(
        self,
        auction_id: str,
        bidder: str,
        amount: int,
        idempotency_key: Optional[str] = None,
    ) -> BidResult:
        clean_bidder = _validate_non_empty_str(bidder, "bidder")
        valid_amount = _validate_positive_int(amount, "amount")
        clean_idem: Optional[str] = None
        if idempotency_key is not None:
            clean_idem = _validate_non_empty_str(idempotency_key, "idempotency_key")

        closed_snapshot: Optional[dict[str, Any]] = None
        bid_snapshot: Optional[dict[str, Any]] = None
        bid_event_record: Optional[dict[str, Any]] = None
        result: Optional[BidResult] = None

        with self._db.write_transaction() as conn:
            now = self.now_ms()
            row = conn.execute(
                "SELECT * FROM auctions WHERE id = ?", (auction_id,)
            ).fetchone()
            if row is None:
                raise AuctionNotFoundError(f"Auction '{auction_id}' not found")

            # Check idempotency key before mutating bid state
            if clean_idem is not None:
                idem_row = conn.execute(
                    """
                    SELECT bidder, amount, accepted, reason, message, seq, extended
                    FROM idempotency_keys
                    WHERE auction_id = ? AND idempotency_key = ?
                    """,
                    (auction_id, clean_idem),
                ).fetchone()
                if idem_row is not None:
                    if idem_row["bidder"] != clean_bidder or idem_row["amount"] != valid_amount:
                        raise IdempotencyConflictError(
                            f"Idempotency key '{clean_idem}' was already used with different bid parameters"
                        )
                    row, closed_now = self._settle_row_in_tx(conn, row, now)
                    snap = self._row_to_snapshot(row, now)
                    if closed_now:
                        closed_snapshot = snap
                    result = BidResult(
                        accepted=bool(idem_row["accepted"]),
                        reason=idem_row["reason"],
                        message=idem_row["message"],
                        auction=snap,
                        seq=idem_row["seq"],
                        extended=bool(idem_row["extended"]),
                        replayed=True,
                    )

            if result is None:
                row, closed_now = self._settle_row_in_tx(conn, row, now)
                if closed_now:
                    closed_snapshot = self._row_to_snapshot(row, now)

                if row["status"] != "open":
                    snap = closed_snapshot or self._row_to_snapshot(row, now)
                    result = BidResult(
                        accepted=False,
                        reason="auction_closed",
                        message="Auction is closed",
                        auction=snap,
                    )
                else:
                    min_next = (
                        row["starting_price"]
                        if row["bid_count"] == 0
                        else row["current_price"] + row["min_increment"]
                    )
                    if valid_amount < min_next:
                        snap = self._row_to_snapshot(row, now)
                        result = BidResult(
                            accepted=False,
                            reason="bid_too_low",
                            message=f"Bid amount {valid_amount} is below minimum required bid {min_next}",
                            auction=snap,
                        )
                    elif row["highest_bidder"] is not None and clean_bidder == row["highest_bidder"]:
                        snap = self._row_to_snapshot(row, now)
                        result = BidResult(
                            accepted=False,
                            reason="already_highest_bidder",
                            message=f"Bidder '{clean_bidder}' is already the highest bidder",
                            auction=snap,
                        )
                    else:
                        extended = (row["end_time_ms"] - now) <= EXTENSION_WINDOW_MS
                        new_end_time_ms = (
                            row["end_time_ms"] + EXTENSION_MS if extended else row["end_time_ms"]
                        )
                        new_ext_count = row["extension_count"] + (1 if extended else 0)
                        new_bid_count = row["bid_count"] + 1
                        new_version = row["version"] + 1

                        conn.execute(
                            """
                            INSERT INTO bids (auction_id, seq, bidder, amount, created_at_ms, extended)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (
                                auction_id,
                                new_bid_count,
                                clean_bidder,
                                valid_amount,
                                now,
                                1 if extended else 0,
                            ),
                        )
                        conn.execute(
                            """
                            UPDATE auctions
                            SET current_price = ?,
                                highest_bidder = ?,
                                end_time_ms = ?,
                                bid_count = ?,
                                extension_count = ?,
                                version = ?
                            WHERE id = ?
                            """,
                            (
                                valid_amount,
                                clean_bidder,
                                new_end_time_ms,
                                new_bid_count,
                                new_ext_count,
                                new_version,
                                auction_id,
                            ),
                        )
                        updated_row = conn.execute(
                            "SELECT * FROM auctions WHERE id = ?", (auction_id,)
                        ).fetchone()
                        bid_snapshot = self._row_to_snapshot(updated_row, now)
                        bid_event_record = {
                            "seq": new_bid_count,
                            "auction_id": auction_id,
                            "bidder": clean_bidder,
                            "amount": valid_amount,
                            "created_at_ms": now,
                            "extended": extended,
                        }
                        result = BidResult(
                            accepted=True,
                            reason="ok",
                            message="Bid accepted",
                            auction=bid_snapshot,
                            seq=new_bid_count,
                            extended=extended,
                            replayed=False,
                        )

                if clean_idem is not None:
                    conn.execute(
                        """
                        INSERT INTO idempotency_keys (
                            auction_id, idempotency_key, bidder, amount,
                            accepted, reason, message, seq, extended, created_at_ms
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            auction_id,
                            clean_idem,
                            clean_bidder,
                            valid_amount,
                            1 if result.accepted else 0,
                            result.reason,
                            result.message,
                            result.seq,
                            1 if result.extended else 0,
                            now,
                        ),
                    )

        # Publish events outside the SQLite write transaction so slow subscribers cannot block writes
        if closed_snapshot is not None:
            self._emit_event("closed", closed_snapshot)
        if bid_snapshot is not None:
            self._emit_event("bid", bid_snapshot, bid=bid_event_record)

        assert result is not None
        return result

    def reap_expired(self) -> list[str]:
        """Settle all open auctions whose end_time_ms has been reached."""
        conn = self._db.get_connection()
        now = self.now_ms()
        rows = conn.execute(
            "SELECT id FROM auctions WHERE status = 'open' AND end_time_ms <= ?",
            (now,),
        ).fetchall()
        closed_ids: list[str] = []
        for r in rows:
            settled = self._settle_if_expired(r["id"])
            if settled is not None:
                closed_ids.append(r["id"])
        return closed_ids
