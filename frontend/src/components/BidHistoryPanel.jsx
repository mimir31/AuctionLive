import React from "react";
import { formatINR, formatTimestamp } from "../utils/format.js";

export default function BidHistoryPanel({
  auction,
  bids,
  bidsLoading,
  sseStatus,
}) {
  const sseBadge = {
    connected: {
      label: "SSE Live",
      pillClass: "status-pill-emerald",
      dotClass: "dot-emerald",
    },
    connecting: {
      label: "SSE Connecting",
      pillClass: "status-pill-amber",
      dotClass: "dot-amber",
    },
    polling: {
      label: "Polling Fallback",
      pillClass: "status-pill-amber",
      dotClass: "dot-amber",
    },
    closed: {
      label: "Stream Closed",
      pillClass: "status-pill-slate",
      dotClass: "dot-slate",
    },
  }[sseStatus] || {
    label: "Idle",
    pillClass: "status-pill-slate",
    dotClass: "dot-slate",
  };

  const sortedBids = [...bids].sort((a, b) => b.seq - a.seq);

  return (
    <aside className="history-panel card">
      <div className="history-header">
        <div>
          <h2 className="section-title">Live Bid History</h2>
          <p className="history-subtitle">
            Authoritative ledger ordered by sequence
          </p>
        </div>
        <div className={`status-pill ${sseBadge.pillClass}`}>
          <span className={`status-dot ${sseBadge.dotClass}`} />
          <span>{sseBadge.label}</span>
        </div>
      </div>

      {auction && (
        <div className="telemetry-strip">
          <div className="telemetry-cell">
            <span className="telemetry-label">Extensions</span>
            <span
              className={`telemetry-value mono ${
                auction.extension_count > 0 ? "text-amber" : ""
              }`}
            >
              {auction.extension_count}
            </span>
          </div>
          <div className="telemetry-cell">
            <span className="telemetry-label">State Version</span>
            <span className="telemetry-value mono">v{auction.version}</span>
          </div>
          <div className="telemetry-cell">
            <span className="telemetry-label">Total Bids</span>
            <span className="telemetry-value mono">{auction.bid_count}</span>
          </div>
        </div>
      )}

      <div className="history-list-wrap">
        {!auction ? (
          <div className="empty-box">
            <p className="empty-copy">Select an auction to inspect its bids.</p>
          </div>
        ) : bidsLoading && sortedBids.length === 0 ? (
          <div className="skeleton-stack">
            <div className="skeleton-box" />
            <div className="skeleton-box" />
            <div className="skeleton-box" />
          </div>
        ) : sortedBids.length === 0 ? (
          <div className="empty-box">
            <p className="empty-title">No accepted bids yet</p>
            <p className="empty-copy">
              Submitted bids will stream here in real time.
            </p>
          </div>
        ) : (
          <ul className="bid-list">
            {sortedBids.map((bid, index) => (
              <li
                key={`${bid.auction_id}-${bid.seq}`}
                className={`bid-row ${index === 0 ? "bid-row-latest" : ""}`}
              >
                <div className="bid-row-left">
                  <div className="bid-row-top">
                    <span className="bid-seq mono">#{bid.seq}</span>
                    <span className="bid-bidder">{bid.bidder}</span>
                    {bid.extended && (
                      <span className="badge badge-amber">+30s</span>
                    )}
                  </div>
                  <div className="bid-time mono">
                    {formatTimestamp(bid.created_at_ms)}
                  </div>
                </div>
                <div className="bid-amount mono">{formatINR(bid.amount)}</div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </aside>
  );
}
