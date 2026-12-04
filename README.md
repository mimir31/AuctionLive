# AuctionLive — Real-Time Auction Platform

AuctionLive is a real-time auction platform designed to handle competitive bidding with transactional consistency, live price synchronization, automatic deadline extensions and deterministic winner selection.

The platform focuses on solving the core engineering challenges of live auctions: concurrent bidding, duplicate requests, real-time communication and fair auction closure.

## Features

- Create and manage multiple independent auctions.
- Real-time bidding and price synchronization using Server-Sent Events (SSE).
- Concurrency-safe bid processing using atomic database transactions.
- Automatic validation of bid amounts and minimum increments.
- Idempotent bid requests to prevent duplicate processing.
- Automatic 30-second deadline extension for accepted bids placed within the final 30 seconds.
- Prevention of consecutive bids by the current highest bidder.
- Server-authoritative auction deadlines.
- Automatic auction closure and single-winner determination.
- Persistent auction and bid history.
- React-based auction dashboard with countdown, bid history and bidding controls.
- REST API documentation through FastAPI Swagger UI.

## Technology Stack

| Component | Technology |
|---|---|
| Frontend | React, Vite, CSS |
| Backend | Python, FastAPI |
| API Validation | Pydantic |
| Database | SQLite with WAL mode |
| Real-Time Communication | Server-Sent Events (SSE) |
| Application Server | Uvicorn |
| Testing | Pytest, HTTPX |
| Version Control | Git, GitHub |

## System Architecture

```text
Browser A          Browser B          Browser C
    |                  |                  |
    +------------------+------------------+
                       |
              React Frontend
                       |
              REST API + SSE
                       |
                FastAPI Server
                       |
               Auction Service
              /               \
     Atomic Transactions    Event Publisher
              |                   |
       SQLite Database       SSE Subscribers
```

The frontend communicates with the backend through REST APIs for auction creation, bid submission and state retrieval.

Server-Sent Events deliver auction state changes to connected clients without requiring continuous manual refreshes.

The backend acts as the authoritative source of truth for auction prices, deadlines, accepted bids and winners.

## Core Engineering Decisions

### 1. Concurrency-Safe Bidding

Multiple users may attempt to place bids simultaneously.

AuctionLive uses SQLite transactions with `BEGIN IMMEDIATE` to serialize conflicting write operations.

Within the transaction, the backend:

1. Retrieves the latest auction state.
2. Checks whether the auction is still open.
3. Validates the bidder and bid amount.
4. Checks the idempotency key.
5. Updates the highest bid and bidder if valid.
6. Applies the deadline extension if required.
7. Stores the accepted bid and commits the transaction.

Only after a successful transaction is the updated state published to connected subscribers.

This prevents competing requests from independently accepting bids against outdated auction state.

### 2. Idempotency

Every logical bid request can include a unique idempotency key.

If a client retries an identical request with the same key, the backend returns the previously recorded result instead of processing the bid again.

If the same key is reused with different bid parameters, the backend rejects the request with an idempotency conflict.

This protects against duplicate submissions caused by network failures, retries or repeated user actions.

### 3. Anti-Sniping Mechanism

An accepted bid placed within the final 30 seconds of an auction extends the existing deadline by exactly 30 seconds.

```text
Remaining time: 20 seconds
Valid bid received
Deadline extension: +30 seconds
New remaining time: approximately 50 seconds
```

Important rules:

- Only accepted bids can extend the deadline.
- Rejected bids do not modify the deadline.
- Multiple qualifying bids can extend the auction repeatedly.
- The backend determines whether a bid qualifies for an extension.
- The frontend displays the server-confirmed deadline.

This provides competing bidders with additional time to respond to last-minute bids.

### 4. Real-Time Synchronization

AuctionLive uses Server-Sent Events to distribute auction updates to connected clients.

Supported event types:

- `snapshot` — Current authoritative auction state.
- `bid` — Updated state following an accepted bid.
- `closed` — Final auction state after closure.

Auction state versions help identify outdated updates.

The backend uses bounded subscriber queues to prevent slow clients from accumulating an unlimited number of pending events.

Reconnecting clients can retrieve the latest auction state.

### 5. Winner Determination

Auction closure is coordinated with bid processing through database transactions.

Once an auction closes:

- Additional bids are rejected.
- The final highest bidder becomes the winner.
- The final accepted price is recorded.
- The closed auction state is published to connected clients.

An auction with no accepted bids closes without a winner.

This ensures that a completed auction has at most one authoritative winner.

### 6. Persistent Storage

SQLite stores auction information, accepted bids and idempotency records.

Write-Ahead Logging (WAL) mode improves concurrent read access while database writes are coordinated transactionally.

Auction state remains available after application restarts.

Monetary values are represented as integer paise to avoid floating-point rounding errors during bid validation.

## Project Structure

```text
AuctionLive/
├── backend/
│   ├── __init__.py
│   ├── main.py
│   ├── auction_service.py
│   ├── database.py
│   ├── pubsub.py
│   ├── schemas.py
│   └── requirements.txt
│
├── frontend/
│   ├── src/
│   │   ├── api/
│   │   ├── components/
│   │   ├── styles/
│   │   ├── utils/
│   │   ├── App.jsx
│   │   └── main.jsx
│   ├── index.html
│   ├── package.json
│   ├── package-lock.json
│   └── vite.config.js
│
├── scripts/
│   └── demo_backend.py
│
├── tests/
│   ├── test_api.py
│   └── test_auction.py
│
├── .gitignore
└── README.md
```

## Installation and Setup

### Prerequisites

- Python 3.11 or compatible version
- Node.js and npm
- Git

### 1. Clone the Repository

```bash
git clone https://github.com/Pray1503/AuctionLive.git
cd AuctionLive
```

### 2. Set Up the Backend

Create a Python virtual environment:

```bash
python -m venv .venv
```

Activate the environment on Windows:

```powershell
.\.venv\Scripts\Activate.ps1
```

On Linux or macOS:

```bash
source .venv/bin/activate
```

Install backend dependencies:

```bash
pip install -r backend/requirements.txt
```

Start the backend from the project root:

```bash
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

The backend will be available at:

- API: http://localhost:8000
- Swagger UI: http://localhost:8000/docs
- Health Check: http://localhost:8000/health

The SQLite database is initialized automatically.

### 3. Set Up the Frontend

Open a separate terminal:

```bash
cd frontend
npm install
npm run dev -- --port 5173 --strictPort
```

Open the application:

http://localhost:5173

Keep both the backend and frontend servers running.

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | Check application and database health |
| GET | `/auctions` | Retrieve all auctions |
| POST | `/auctions` | Create a new auction |
| GET | `/auctions/{id}` | Retrieve current auction state |
| POST | `/auctions/{id}/bids` | Submit a bid |
| GET | `/auctions/{id}/bids` | Retrieve accepted bid history |
| GET | `/auctions/{id}/stream` | Subscribe to live auction updates |

### Create an Auction

**POST `/auctions`**

```json
{
  "title": "Premium Watch",
  "description": "Limited edition watch",
  "starting_price": 10000,
  "min_increment": 500,
  "duration_seconds": 120
}
```

All monetary API values are expressed in paise.

In this example, the starting price is ₹100 and the minimum increment is ₹5.

### Submit a Bid

**POST `/auctions/{id}/bids`**

```json
{
  "bidder": "Alice",
  "amount": 10500,
  "idempotency_key": "unique-bid-request-001"
}
```

The backend validates the request against the latest authoritative auction state.

### Bid Rejection Reasons

| Reason | Description |
|---|---|
| `bid_too_low` | Bid does not satisfy the minimum required amount |
| `already_highest_bidder` | Current highest bidder attempts another bid |
| `auction_closed` | Auction is no longer accepting bids |
| `idempotency_conflict` | Existing idempotency key reused with different parameters |

Business-rule rejections return HTTP 409. Invalid request payloads can return HTTP 422.

## Testing and Verification

### Automated Test Suite

Run the automated tests from the project root:

```bash
python -m pytest -v tests
```

Verified result:

```text
18 passed, 1 warning
```

The test suite covers:

- Auction creation and retrieval.
- Valid and invalid bid handling.
- Minimum bid increment validation.
- Concurrent equal-value bids.
- Concurrent different-value bids.
- Exact deadline boundary conditions.
- Automatic deadline extensions.
- Repeated extensions.
- Rejected bids not extending deadlines.
- Bid-versus-closure race conditions.
- Single-winner determination.
- Idempotency replay and conflict handling.
- SSE updates and reconnection.
- Subscriber queue management.
- Multiple independent auctions.
- Database persistence across restarts.

### Live Backend Demonstration

Start the backend and run:

```bash
python scripts/demo_backend.py
```

Verified result:

```text
Summary: 8/8 checks passed.
```

| Live Test | Result |
|---|---|
| Create fresh auction | Passed |
| Accept valid bid | Passed |
| Reject invalid bids | Passed |
| Idempotency replay | Passed |
| Conflicting idempotency key | Passed |
| 20 concurrent equal-value bids | Passed |
| Exact 30-second deadline extension | Passed |
| Rejected bids preserve deadline | Passed |

### Concurrent Bidding Demonstration

The live HTTP demonstration submitted 20 equal-value competing bids concurrently against the same auction.

```text
Concurrent requests: 20
Accepted: 1
Rejected: 19
Final current price: 10500 paise
```

Exactly one competing bid was accepted. The remaining requests were rejected because they no longer satisfied the minimum bid requirement.

### Anti-Sniping Demonstration

```text
Original auction duration: 20 seconds
Deadline extension: 30000 milliseconds
Extension count: 1
Result: Passed
```

Rejected bids were also verified to leave the deadline unchanged.

## Manual Frontend Demonstration

To demonstrate the intended end-to-end workflow:

1. Start the backend and frontend.
2. Create an auction with a 60-second duration.
3. Open the application in two separate browser windows.
4. Select the same auction in both windows.
5. Submit a valid bid as Alice.
6. Observe the updated price in the second window.
7. Submit a higher bid as Bob.
8. Attempt an invalid lower bid.
9. Submit a valid bid during the final 30 seconds.
10. Observe the server-confirmed deadline extension.
11. Allow the auction to close and inspect the final winner.

## Scalability Design

### Target: 50,000 Simultaneous Auctions and 200,000 Watchers on a Single Auction

The current implementation is a functional prototype focused on bidding correctness, transactional consistency and real-time communication.

The following six architectural improvements describe how the platform could be scaled for production.

1. **Partition auctions by auction ID:** Distribute auctions across independent processing partitions using consistent hashing. Each auction is assigned an authoritative processing partition, allowing unrelated auctions to process bids in parallel while preserving ordering within an individual auction.

2. **Separate bid processing from watcher connections:** Introduce independently scalable bidding services and real-time connection gateways. Large numbers of passive watchers should not consume resources required for bid validation and transactional processing.

3. **Hierarchical event fan-out:** Publish each committed auction update once to a distributed event layer. Multiple regional or horizontally scaled connection gateways can distribute the update to their respective subscribers, avoiding direct broadcasting from a single bidding process to 200,000 watchers.

4. **Durable distributed state and transactional consistency:** Replace the single-node storage bottleneck with partitioned, replicated transactional storage. Preserve atomic bid validation, durable idempotency records, authoritative state versions and reliable event publication. Use replication and recovery mechanisms to prevent conflicting auction ownership during failures.

5. **Distributed deadline scheduling:** Assign auction deadlines to partition-aware scheduling workers instead of relying on a single application process. Deadline extensions and auction closure must be coordinated with the same authoritative auction state to prevent bid-versus-closure races and duplicate winners.

6. **Backpressure, observability and load testing:** Apply bounded connection queues, update coalescing, rate limiting, reconnect backoff and horizontal autoscaling. Monitor bid latency, event delivery latency, active connections, queue depth and transaction conflicts. Validate the target workload through staged load tests before claiming production capacity.

These are proposed architectural improvements, not features implemented or capacity demonstrated by the current prototype.

## Current Limitations

- The backend currently uses a single-node SQLite database.
- SQLite coordinates writes at the database level, which limits write scalability.
- Real-time subscriber management is currently process-local.
- The current deployment is intended for a single backend worker.
- Bidder names are supplied by clients; production authentication and authorization are not implemented.
- Payment processing is outside the current project scope.
- Production-scale load testing has not been performed.
- Frontend source code is included, but its production build and complete end-to-end browser integration have not yet been independently verified.

## Conclusion

AuctionLive demonstrates a correctness-first approach to building real-time auction systems.

The implementation addresses simultaneous bidding, duplicate requests, deadline manipulation, real-time state synchronization and consistent winner determination.

The backend has been validated through 18 passing automated tests and 8 passing live HTTP checks, including a 20-request concurrent bidding demonstration and exact 30-second deadline extension verification.

The proposed scalability architecture provides a path toward supporting substantially larger auction workloads while preserving bidding correctness and consistency.# AuctionLive
