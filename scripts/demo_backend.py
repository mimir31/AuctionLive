"""Live demonstration script against a running Live Auction FastAPI server."""
from __future__ import annotations

import concurrent.futures
import os
import sys
import threading
import uuid
from typing import Any

import httpx


class DemoRunner:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.results: list[tuple[str, bool, str]] = []

    def record(self, step: str, passed: bool, detail: str) -> None:
        status = "PASS" if passed else "FAIL"
        self.results.append((step, passed, detail))
        print(f"[{status}] {step}: {detail}")

    def run(self) -> int:
        run_tag = uuid.uuid4().hex[:8]
        timeout = httpx.Timeout(10.0)

        with httpx.Client(base_url=self.base_url, timeout=timeout) as client:
            # Verify server health first
            health = client.get("/health")
            if health.status_code != 200:
                print(f"[FAIL] Health check failed: {health.status_code} {health.text}")
                return 1
            print(f"Connected to {self.base_url} -> /health: {health.status_code} {health.json()}")

            # 1. Create a fresh auction
            r_create = client.post(
                "/auctions",
                json={
                    "title": f"Demo Watch {run_tag}",
                    "description": "Verification item",
                    "starting_price": 10_000,
                    "min_increment": 500,
                    "duration_seconds": 120,
                },
            )
            a1 = r_create.json()
            ok1 = (
                r_create.status_code == 201
                and a1.get("status") == "open"
                and a1.get("current_price") == 10_000
                and a1.get("version") == 1
            )
            self.record(
                "1. Create fresh auction",
                ok1,
                f"status={r_create.status_code}, id={a1.get('id')}, "
                f"current_price={a1.get('current_price')}, end_time_ms={a1.get('end_time_ms')}, version={a1.get('version')}",
            )
            aid1 = a1["id"]

            # 2. Accept a valid bid
            idem_key = f"demo-k1-{run_tag}"
            r_bid1 = client.post(
                f"/auctions/{aid1}/bids",
                json={"bidder": "alice", "amount": 10_000, "idempotency_key": idem_key},
            )
            b1 = r_bid1.json()
            ok2 = (
                r_bid1.status_code == 200
                and b1.get("accepted") is True
                and b1.get("seq") == 1
                and b1.get("auction", {}).get("current_price") == 10_000
                and b1.get("auction", {}).get("highest_bidder") == "alice"
            )
            self.record(
                "2. Accept valid bid",
                ok2,
                f"status={r_bid1.status_code}, accepted={b1.get('accepted')}, seq={b1.get('seq')}, "
                f"current_price={b1.get('auction', {}).get('current_price')}, bidder={b1.get('auction', {}).get('highest_bidder')}",
            )

            # 3. Reject an invalid bid (below minimum increment + invalid negative amount)
            r_low = client.post(
                f"/auctions/{aid1}/bids",
                json={"bidder": "bob", "amount": 10_200},
            )
            b_low = r_low.json()
            r_neg = client.post(
                f"/auctions/{aid1}/bids",
                json={"bidder": "bob", "amount": -50},
            )
            ok3 = (
                r_low.status_code == 409
                and b_low.get("accepted") is False
                and b_low.get("reason") == "bid_too_low"
                and r_neg.status_code == 422
            )
            self.record(
                "3. Reject invalid bids",
                ok3,
                f"below_increment=(status={r_low.status_code}, accepted={b_low.get('accepted')}, reason={b_low.get('reason')}), "
                f"negative_amount_status={r_neg.status_code}",
            )

            # 4. Replay identical idempotency key and verify no duplicate bid is inserted
            r_replay = client.post(
                f"/auctions/{aid1}/bids",
                json={"bidder": "alice", "amount": 10_000, "idempotency_key": idem_key},
            )
            b_replay = r_replay.json()
            r_hist = client.get(f"/auctions/{aid1}/bids")
            bids_after_replay = r_hist.json().get("bids", [])
            ok4 = (
                r_replay.status_code == 200
                and b_replay.get("accepted") is True
                and b_replay.get("replayed") is True
                and b_replay.get("seq") == 1
                and len(bids_after_replay) == 1
            )
            self.record(
                "4. Idempotency replay (no duplicate)",
                ok4,
                f"status={r_replay.status_code}, replayed={b_replay.get('replayed')}, seq={b_replay.get('seq')}, "
                f"stored_bid_count={len(bids_after_replay)}",
            )

            # 5. Reject conflicting reuse of idempotency key
            r_conflict = client.post(
                f"/auctions/{aid1}/bids",
                json={"bidder": "alice", "amount": 12_000, "idempotency_key": idem_key},
            )
            b_conflict = r_conflict.json()
            ok5 = (
                r_conflict.status_code == 409
                and b_conflict.get("accepted") is False
                and b_conflict.get("reason") == "idempotency_conflict"
            )
            self.record(
                "5. Reject conflicting idempotency reuse",
                ok5,
                f"status={r_conflict.status_code}, accepted={b_conflict.get('accepted')}, "
                f"reason={b_conflict.get('reason')}, message={b_conflict.get('message')!r}",
            )

            # 6. Submit 20 concurrent equal-value bids and verify exactly one is accepted
            n_concurrent = 20
            barrier = threading.Barrier(n_concurrent)

            def submit_equal_bid(idx: int) -> tuple[int, dict[str, Any]]:
                with httpx.Client(base_url=self.base_url, timeout=timeout) as c:
                    barrier.wait()
                    resp = c.post(
                        f"/auctions/{aid1}/bids",
                        json={"bidder": f"racer_{idx}", "amount": 10_500},
                    )
                    return resp.status_code, resp.json()

            with concurrent.futures.ThreadPoolExecutor(max_workers=n_concurrent) as pool:
                futures = [pool.submit(submit_equal_bid, i) for i in range(n_concurrent)]
                concurrent_outcomes = [f.result() for f in futures]

            accepted_list = [
                body for st, body in concurrent_outcomes if st == 200 and body.get("accepted") is True
            ]
            rejected_list = [
                body for st, body in concurrent_outcomes if st == 409 and body.get("accepted") is False
            ]
            a1_after_race = client.get(f"/auctions/{aid1}").json()
            ok6 = (
                len(accepted_list) == 1
                and len(rejected_list) == n_concurrent - 1
                and all(b.get("reason") == "bid_too_low" for b in rejected_list)
                and a1_after_race.get("bid_count") == 2
                and a1_after_race.get("current_price") == 10_500
            )
            winner_bidder = accepted_list[0]["auction"]["highest_bidder"] if accepted_list else None
            self.record(
                "6. 20 concurrent equal-value bids",
                ok6,
                f"accepted={len(accepted_list)}, rejected={len(rejected_list)}, "
                f"winner={winner_bidder}, bid_count={a1_after_race.get('bid_count')}, "
                f"current_price={a1_after_race.get('current_price')}",
            )

            # 7. Separate 20s auction: accepted bid extends deadline by exactly 30,000 ms
            r_create2 = client.post(
                "/auctions",
                json={
                    "title": f"Anti-Snipe Item {run_tag}",
                    "description": "20-second duration test",
                    "starting_price": 5_000,
                    "min_increment": 250,
                    "duration_seconds": 20,
                },
            )
            a2 = r_create2.json()
            aid2 = a2["id"]
            initial_end = a2["end_time_ms"]

            r_ext = client.post(
                f"/auctions/{aid2}/bids",
                json={"bidder": "snipe_tester", "amount": 5_000},
            )
            b_ext = r_ext.json()
            extended_end = b_ext.get("auction", {}).get("end_time_ms", 0)
            delta_ms = extended_end - initial_end
            ok7 = (
                r_create2.status_code == 201
                and r_ext.status_code == 200
                and b_ext.get("accepted") is True
                and b_ext.get("extended") is True
                and delta_ms == 30_000
                and b_ext.get("auction", {}).get("extension_count") == 1
            )
            self.record(
                "7. 20s auction extends by exactly 30,000 ms",
                ok7,
                f"id={aid2}, initial_end_ms={initial_end}, extended_end_ms={extended_end}, "
                f"delta_ms={delta_ms}, extension_count={b_ext.get('auction', {}).get('extension_count')}",
            )

            # 8. Rejected bids do not extend the deadline
            # Note: after 20s + 30s = 50s total, auction has ~50s left; test both low bid and self-outbid
            # Wait - let's also create a fresh 20s auction with 1 bid? No, even simpler: on aid2, let's check
            # AND create/reuse a 10s auction inside the 30s window? Wait: on aid2 remaining is ~50s, which is > 30s,
            # so let's ALSO verify on a fresh 20s auction (where remaining <= 20s is GUARANTEED inside 30s window)
            # with a rejected low bid before any accepted bid!
            r_create3 = client.post(
                "/auctions",
                json={
                    "title": f"Rejected No-Extend Item {run_tag}",
                    "description": "Verify rejected bid inside final 30s never extends",
                    "starting_price": 5_000,
                    "min_increment": 250,
                    "duration_seconds": 20,
                },
            )
            a3 = r_create3.json()
            aid3 = a3["id"]
            end3_before = a3["end_time_ms"]

            r_rej_inside_window = client.post(
                f"/auctions/{aid3}/bids",
                json={"bidder": "low_ball", "amount": 4_000},
            )
            b_rej = r_rej_inside_window.json()
            end3_after = b_rej.get("auction", {}).get("end_time_ms")
            ext3_after = b_rej.get("auction", {}).get("extension_count")

            # Also verify self-outbid rejection on aid2 does not change aid2's deadline
            r_self_rej = client.post(
                f"/auctions/{aid2}/bids",
                json={"bidder": "snipe_tester", "amount": 6_000},
            )
            b_self = r_self_rej.json()

            ok8 = (
                r_rej_inside_window.status_code == 409
                and b_rej.get("accepted") is False
                and b_rej.get("reason") == "bid_too_low"
                and b_rej.get("extended") is False
                and end3_after == end3_before
                and ext3_after == 0
                and r_self_rej.status_code == 409
                and b_self.get("reason") == "already_highest_bidder"
                and b_self.get("auction", {}).get("end_time_ms") == extended_end
                and b_self.get("auction", {}).get("extension_count") == 1
            )
            self.record(
                "8. Rejected bids do not extend deadline",
                ok8,
                f"in_window_low_bid=(status={r_rej_inside_window.status_code}, reason={b_rej.get('reason')}, "
                f"end_unchanged={end3_after == end3_before}, extension_count={ext3_after}), "
                f"self_outbid=(status={r_self_rej.status_code}, reason={b_self.get('reason')}, "
                f"end_unchanged={b_self.get('auction', {}).get('end_time_ms') == extended_end})",
            )

        passed_count = sum(1 for _, ok, _ in self.results if ok)
        total = len(self.results)
        print(f"\nSummary: {passed_count}/{total} checks passed.")
        return 0 if passed_count == total else 1


def main() -> int:
    base_url = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("AUCTION_BASE_URL", "http://127.0.0.1:8000")
    return DemoRunner(base_url).run()


if __name__ == "__main__":
    raise SystemExit(main())
