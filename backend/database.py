"""SQLite persistence layer with WAL mode and explicit BEGIN IMMEDIATE transactions."""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Iterator

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS auctions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    starting_price INTEGER NOT NULL CHECK (starting_price > 0),
    current_price INTEGER NOT NULL CHECK (current_price > 0),
    min_increment INTEGER NOT NULL CHECK (min_increment > 0),
    highest_bidder TEXT,
    created_at_ms INTEGER NOT NULL,
    end_time_ms INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'closed')),
    winner TEXT,
    final_price INTEGER,
    bid_count INTEGER NOT NULL DEFAULT 0,
    extension_count INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1,
    closed_at_ms INTEGER
);

CREATE TABLE IF NOT EXISTS bids (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    auction_id TEXT NOT NULL REFERENCES auctions(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    bidder TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK (amount > 0),
    created_at_ms INTEGER NOT NULL,
    extended INTEGER NOT NULL CHECK (extended IN (0, 1)),
    UNIQUE (auction_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_bids_auction_seq ON bids(auction_id, seq);
CREATE INDEX IF NOT EXISTS idx_auctions_status_end ON auctions(status, end_time_ms);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    auction_id TEXT NOT NULL REFERENCES auctions(id) ON DELETE CASCADE,
    idempotency_key TEXT NOT NULL,
    bidder TEXT NOT NULL,
    amount INTEGER NOT NULL,
    accepted INTEGER NOT NULL CHECK (accepted IN (0, 1)),
    reason TEXT NOT NULL,
    message TEXT NOT NULL,
    seq INTEGER,
    extended INTEGER NOT NULL CHECK (extended IN (0, 1)),
    created_at_ms INTEGER NOT NULL,
    PRIMARY KEY (auction_id, idempotency_key)
);
"""


class Database:
    """Thread-safe SQLite database manager using per-thread connections and WAL mode."""

    def __init__(self, db_path: str = "auction.db") -> None:
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._local = threading.local()
        self._connections: set[sqlite3.Connection] = set()
        self._conn_lock = threading.Lock()
        self._init_lock = threading.Lock()
        self._initialized = False

    def ensure_initialized(self) -> None:
        if self._initialized:
            return
        with self._init_lock:
            if self._initialized:
                return
            parent = os.path.dirname(os.path.abspath(self.db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            conn = self._create_connection()
            self._local.conn = conn
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.executescript(SCHEMA_SQL)
                if conn.in_transaction:
                    conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            self._initialized = True

    def _create_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.db_path,
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        with self._conn_lock:
            self._connections.add(conn)
        return conn

    def get_connection(self) -> sqlite3.Connection:
        self.ensure_initialized()
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._create_connection()
            self._local.conn = conn
        return conn

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        """Acquire an immediate SQLite write lock for an atomic read-modify-write."""
        conn = self.get_connection()
        max_attempts = 10
        for attempt in range(max_attempts):
            try:
                conn.execute("BEGIN IMMEDIATE")
                break
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if ("locked" in msg or "busy" in msg) and attempt < max_attempts - 1:
                    time.sleep(0.005 * (attempt + 1))
                    continue
                raise

        try:
            yield conn
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    def health_check(self) -> bool:
        conn = self.get_connection()
        row = conn.execute("SELECT 1").fetchone()
        return row is not None and row[0] == 1

    def close(self) -> None:
        with self._conn_lock:
            conns = list(self._connections)
            self._connections.clear()
        for conn in conns:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        self._local = threading.local()
