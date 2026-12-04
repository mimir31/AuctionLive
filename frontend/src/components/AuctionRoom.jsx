import React, { useEffect, useRef, useState } from "react";
import { ApiError, placeBid } from "../api/auctionApi.js";
import {
  createIdempotencyKey,
  formatCountdown,
  formatINR,
  formatTimestamp,
  paiseToRupeeString,
  rupeesToPaise,
} from "../utils/format.js";

const BIDDER_STORAGE_KEY = "auctionlive_bidder_name";

export default function AuctionRoom({
  auction,
  serverNowMs,
  extensionAlert,
  onDismissExtension,
  onAuctionStateReceived,
  onRefreshAuction,
  onOpenCreate,
}) {
  const [bidder, setBidder] = useState(() => {
    try {
      return localStorage.getItem(BIDDER_STORAGE_KEY) || "";
    } catch {
      return "";
    }
  });
  const [amountRupees, setAmountRupees] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [retryAvailable, setRetryAvailable] = useState(false);

  // Holds { key, auctionId, bidder, amount } for safe idempotent network retries
  const pendingBidRef = useRef(null);
  const amountInputDirtyRef = useRef(false);
  const prevAuctionIdRef = useRef(null);

  useEffect(() => {
    try {
      localStorage.setItem(BIDDER_STORAGE_KEY, bidder);
    } catch {
      // Ignore storage failures
    }
  }, [bidder]);

  // Reset form feedback & dirty state when switching auctions
  useEffect(() => {
    if (!auction) {
      prevAuctionIdRef.current = null;
      pendingBidRef.current = null;
      setFeedback(null);
      setRetryAvailable(false);
      setAmountRupees("");
      return;
    }

    if (prevAuctionIdRef.current !== auction.id) {
      prevAuctionIdRef.current = auction.id;
      pendingBidRef.current = null;
      amountInputDirtyRef.current = false;
      setFeedback(null);
      setRetryAvailable(false);
      setAmountRupees(paiseToRupeeString(auction.min_next_bid));
    } else if (!amountInputDirtyRef.current) {
      setAmountRupees(paiseToRupeeString(auction.min_next_bid));
    }
  }, [auction?.id, auction?.min_next_bid]);

  if (!auction) {
    return (
      <section className="room-panel card room-empty">
        <div className="empty-hero">
          <div className="empty-hero-icon" aria-hidden="true">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none">
              <path
                d="M14.5 5.5L18.5 9.5M9 11L13 15M4 20L10.5 13.5M12.5 3.5L20.5 11.5L17.5 14.5L9.5 6.5L12.5 3.5Z"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </div>
          <h2>Select or Create an Auction</h2>
          <p>
            Choose an open or completed auction from the sidebar, or launch a
            new real-time auction to begin live bidding.
          </p>
          <button
            type="button"
            className="btn btn-primary"
            onClick={onOpenCreate}
          >
            + Create Auction
          </button>
        </div>
      </section>
    );
  }

  const isClosed = auction.status === "closed";
  const remainingMs = isClosed ? 0 : Math.max(0, auction.end_time_ms - serverNowMs);
  const countdown = formatCountdown(remainingMs);
  const isFinalWarning = !isClosed && countdown.isFinalWindow;
  const isAwaitingServerClose = !isClosed && countdown.isExpired;

  const submitLogicalBid = async ({ reusePendingKey = false } = {}) => {
    if (submitting || isClosed) return;

    const cleanBidder = bidder.trim();
    const amountPaise = rupeesToPaise(amountRupees);

    if (!cleanBidder) {
      setFeedback({
        type: "error",
        title: "Bidder Name Required",
        message: "Enter your bidder name before placing a bid.",
      });
      return;
    }

    if (!amountPaise) {
      setFeedback({
        type: "error",
        title: "Invalid Bid Amount",
        message: "Enter a valid positive amount in ₹ (INR).",
      });
      return;
    }

    const existing = pendingBidRef.current;
    const isSameLogicalBid =
      existing &&
      existing.auctionId === auction.id &&
      existing.bidder === cleanBidder &&
      existing.amount === amountPaise;

    const idempotencyKey =
      (reusePendingKey || isSameLogicalBid) && existing
        ? existing.key
        : createIdempotencyKey();

    pendingBidRef.current = {
      key: idempotencyKey,
      auctionId: auction.id,
      bidder: cleanBidder,
      amount: amountPaise,
    };

    setSubmitting(true);
    setRetryAvailable(false);

    try {
      const { outcome } = await placeBid(auction.id, {
        bidder: cleanBidder,
        amount: amountPaise,
        idempotency_key: idempotencyKey,
      });

      // Server gave a definitive outcome -> clear pending retry key
      pendingBidRef.current = null;

      if (outcome.auction) {
        onAuctionStateReceived(outcome.auction, {
          extended: Boolean(outcome.extended),
        });
      }

      if (outcome.accepted) {
        amountInputDirtyRef.current = false;
        if (outcome.auction) {
          setAmountRupees(paiseToRupeeString(outcome.auction.min_next_bid));
        }
        setFeedback({
          type: "success",
          title: outcome.replayed
            ? "Bid Already Processed (Idempotent Replay)"
            : `Bid Accepted (#${outcome.seq})`,
          message: outcome.extended
            ? `${outcome.message} — Anti-sniping +30 seconds applied.`
            : outcome.message,
          meta: `Key ${idempotencyKey.slice(0, 8)}`,
        });
      } else {
        setFeedback({
          type: "error",
          title: `Bid Rejected (${outcome.reason})`,
          message: outcome.message,
          meta: `Key ${idempotencyKey.slice(0, 8)}`,
        });
        // Refresh authoritative state after any conflict so UI catches up immediately
        onRefreshAuction(auction.id);
      }
    } catch (err) {
      if (err instanceof ApiError && err.isNetworkError) {
        setRetryAvailable(true);
        setFeedback({
          type: "error",
          title: "Network Interrupted",
          message:
            "Connection dropped before confirmation. Retry safely using the preserved idempotency key to prevent duplicate bids.",
          meta: `Preserved key ${idempotencyKey.slice(0, 8)}`,
        });
      } else {
        pendingBidRef.current = null;
        setFeedback({
          type: "error",
          title: "Submission Failed",
          message: err instanceof Error ? err.message : "Unable to place bid.",
        });
        onRefreshAuction(auction.id);
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    submitLogicalBid({ reusePendingKey: false });
  };

  const handleQuickFill = (targetPaise) => {
    amountInputDirtyRef.current = true;
    setAmountRupees(paiseToRupeeString(targetPaise));
    setRetryAvailable(false);
  };

  const displayPrice = isClosed
    ? auction.final_price ?? auction.current_price
    : auction.current_price;

  return (
    <section className="room-panel">
      {/* Prominent +30 SECONDS Anti-Sniping Notification */}
      {extensionAlert && extensionAlert.auctionId === auction.id && (
        <div
          key={extensionAlert.id}
          className="extension-banner"
          role="status"
          aria-live="polite"
        >
          <div className="extension-banner-main">
            <span className="extension-pill">+30 SECONDS</span>
            <div>
              <div className="extension-title">
                Anti-Sniping Extension Confirmed
              </div>
              <div className="extension-copy">
                Deadline extended by the server (Total extensions:{" "}
                {extensionAlert.extensionCount}).
              </div>
            </div>
          </div>
          <button
            type="button"
            className="btn-close-subtle"
            onClick={onDismissExtension}
            aria-label="Dismiss extension notification"
          >
            ✕
          </button>
        </div>
      )}

      {/* Final 30-second Amber Warning */}
      {isFinalWarning && (
        <div className="final-warning-banner" role="status">
          <span className="warning-dot" />
          <span>
            <strong>Final 30 seconds:</strong> Accepted bids inside this window
            trigger an automatic +30 seconds server extension.
          </span>
        </div>
      )}

      {/* Closed Winner Announcement */}
      {isClosed && (
        <div className="winner-banner card">
          <div className="winner-banner-left">
            <span className="badge badge-slate">AUCTION COMPLETED</span>
            <h2 className="winner-headline">
              {auction.winner
                ? `Winner Confirmed: ${auction.winner}`
                : "Auction Closed — No Winning Bids"}
            </h2>
            <p className="winner-meta">
              {auction.winner
                ? `Final winning price ${formatINR(
                    auction.final_price
                  )} confirmed by server across ${auction.bid_count} accepted bid${
                    auction.bid_count === 1 ? "" : "s"
                  } and ${auction.extension_count} extension${
                    auction.extension_count === 1 ? "" : "s"
                  }.`
                : `Closed at ${formatTimestamp(
                    auction.closed_at_ms ?? auction.end_time_ms
                  )} with 0 accepted bids.`}
            </p>
          </div>
          {auction.final_price !== null && (
            <div className="winner-price-box">
              <span className="metric-label">Final Price</span>
              <span className="winner-price mono">
                {formatINR(auction.final_price)}
              </span>
            </div>
          )}
        </div>
      )}

      {/* Main Auction Info Card */}
      <div className="card room-header-card">
        <div className="room-header-top">
          <div className="room-badges">
            <span className="lot-tag mono">ID: {auction.id}</span>
            {isClosed ? (
              <span className="badge badge-slate">CLOSED</span>
            ) : isFinalWarning ? (
              <span className="badge badge-amber">FINAL 30s</span>
            ) : (
              <span className="badge badge-emerald">OPEN</span>
            )}
          </div>
          <div className="room-submeta mono">
            Start: {formatINR(auction.starting_price)} • Min Step:{" "}
            {formatINR(auction.min_increment)}
          </div>
        </div>

        <h1 className="room-title">{auction.title}</h1>
        {auction.description ? (
          <p className="room-description">{auction.description}</p>
        ) : (
          <p className="room-description muted">No description provided.</p>
        )}
      </div>

      {/* Metrics Row: Price, Highest Bidder, Server Countdown */}
      <div className="metrics-grid">
        <div className="card metric-card">
          <span className="metric-label">
            {isClosed ? "Final Price" : "Current Highest Bid"}
          </span>
          <div className="metric-price mono">{formatINR(displayPrice)}</div>
          <div className="metric-foot">
            {isClosed ? (
              <span>Settlement finalized</span>
            ) : (
              <span>
                Minimum next bid:{" "}
                <strong className="mono">{formatINR(auction.min_next_bid)}</strong>
              </span>
            )}
          </div>
        </div>

        <div className="card metric-card">
          <span className="metric-label">
            {isClosed ? "Confirmed Winner" : "Highest Bidder"}
          </span>
          <div className="metric-bidder">
            {isClosed
              ? auction.winner || "No Winner"
              : auction.highest_bidder || "No bids yet"}
          </div>
          <div className="metric-foot">
            {auction.bid_count === 0
              ? `Opening bid is ${formatINR(auction.starting_price)}`
              : `${auction.bid_count} accepted bid${
                  auction.bid_count === 1 ? "" : "s"
                }`}
          </div>
        </div>

        <div
          className={`card metric-card ${
            isFinalWarning ? "metric-card-amber" : ""
          }`}
        >
          <span className="metric-label">
            {isClosed ? "Closed At" : "Time Remaining"}
          </span>
          <div
            className={`metric-countdown mono ${
              isClosed
                ? "countdown-closed"
                : isFinalWarning
                ? "countdown-amber"
                : "countdown-normal"
            }`}
          >
            {isClosed
              ? formatTimestamp(auction.closed_at_ms ?? auction.end_time_ms)
              : isAwaitingServerClose
              ? "00:00"
              : countdown.text}
          </div>
          <div className="metric-foot">
            {isClosed ? (
              <span>Bidding closed</span>
            ) : isAwaitingServerClose ? (
              <span className="text-amber">Awaiting server close...</span>
            ) : isFinalWarning ? (
              <span className="text-amber">Anti-sniping window active</span>
            ) : (
              <span>Server-authoritative clock</span>
            )}
          </div>
        </div>
      </div>

      {/* Bidding Control Panel */}
      <div className={`card bid-card ${isClosed ? "bid-card-disabled" : ""}`}>
        <div className="bid-card-header">
          <div>
            <h2 className="section-title">
              {isClosed ? "Bidding Closed" : "Place a Bid"}
            </h2>
            <p className="bid-card-subtitle">
              {isClosed
                ? "This auction has closed. Bidding controls are disabled."
                : `Minimum acceptable bid: ${formatINR(auction.min_next_bid)}`}
            </p>
          </div>
          {!isClosed && (
            <span className="idempotency-chip" title="Each logical bid carries a unique idempotency key">
              Idempotent Submit
            </span>
          )}
        </div>

        <form onSubmit={handleSubmit} className="bid-form">
          <div className="bid-inputs-grid">
            <div className="form-field">
              <label htmlFor="bidder-name">Bidder Name</label>
              <input
                id="bidder-name"
                type="text"
                maxLength={120}
                placeholder="e.g., Alice"
                value={bidder}
                onChange={(e) => {
                  setBidder(e.target.value);
                  setRetryAvailable(false);
                }}
                disabled={isClosed || submitting}
              />
            </div>

            <div className="form-field">
              <label htmlFor="bid-amount">Bid Amount (₹)</label>
              <div className="input-prefix-wrap">
                <span className="input-prefix">₹</span>
                <input
                  id="bid-amount"
                  type="number"
                  step="0.01"
                  min="0.01"
                  className="mono bid-amount-input"
                  placeholder={paiseToRupeeString(auction.min_next_bid)}
                  value={amountRupees}
                  onChange={(e) => {
                    amountInputDirtyRef.current = true;
                    setAmountRupees(e.target.value);
                    setRetryAvailable(false);
                  }}
                  disabled={isClosed || submitting}
                />
              </div>
            </div>
          </div>

          {!isClosed && (
            <div className="quick-bids">
              <span className="quick-bids-label">Quick fill:</span>
              <button
                type="button"
                className="chip-btn mono"
                disabled={submitting}
                onClick={() => handleQuickFill(auction.min_next_bid)}
              >
                Min ({formatINR(auction.min_next_bid)})
              </button>
              <button
                type="button"
                className="chip-btn mono"
                disabled={submitting}
                onClick={() =>
                  handleQuickFill(auction.min_next_bid + auction.min_increment)
                }
              >
                +{formatINR(auction.min_increment)}
              </button>
              <button
                type="button"
                className="chip-btn mono"
                disabled={submitting}
                onClick={() =>
                  handleQuickFill(
                    auction.min_next_bid + auction.min_increment * 2
                  )
                }
              >
                +{formatINR(auction.min_increment * 2)}
              </button>
            </div>
          )}

          <div className="bid-submit-row">
            <button
              type="submit"
              className="btn btn-primary btn-lg"
              disabled={isClosed || submitting}
            >
              {isClosed
                ? "Auction Closed"
                : submitting
                ? "Submitting Bid..."
                : "Place Bid"}
            </button>

            {retryAvailable && !isClosed && (
              <button
                type="button"
                className="btn btn-secondary"
                disabled={submitting}
                onClick={() => submitLogicalBid({ reusePendingKey: true })}
              >
                Retry Same Bid
              </button>
            )}
          </div>
        </form>

        {feedback && (
          <div
            className={`alert ${
              feedback.type === "success" ? "alert-emerald" : "alert-red"
            }`}
            role="status"
            aria-live="polite"
          >
            <div className="alert-content">
              <div className="alert-title">{feedback.title}</div>
              <div className="alert-message">{feedback.message}</div>
            </div>
            {feedback.meta && (
              <span className="alert-meta mono">{feedback.meta}</span>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
