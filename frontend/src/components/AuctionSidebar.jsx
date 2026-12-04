import React from "react";
import { formatCountdown, formatINR } from "../utils/format.js";

function AuctionCard({ auction, isSelected, serverNowMs, onSelect }) {
  const isOpen = auction.status === "open";
  const remainingMs = isOpen ? Math.max(0, auction.end_time_ms - serverNowMs) : 0;
  const countdown = formatCountdown(remainingMs);

  const displayPrice = isOpen
    ? auction.current_price
    : auction.final_price ?? auction.current_price;

  return (
    <button
      type="button"
      onClick={() => onSelect(auction.id)}
      className={`sidebar-card ${isSelected ? "sidebar-card-active" : ""}`}
    >
      <div className="sidebar-card-top">
        <span className="sidebar-card-title">{auction.title}</span>
        {isOpen ? (
          <span
            className={`badge ${
              countdown.isFinalWindow ? "badge-amber" : "badge-emerald"
            }`}
          >
            {countdown.isFinalWindow ? "FINAL 30s" : "OPEN"}
          </span>
        ) : (
          <span className="badge badge-slate">CLOSED</span>
        )}
      </div>

      <div className="sidebar-card-bottom">
        <div className="sidebar-card-price mono">{formatINR(displayPrice)}</div>
        <div className="sidebar-card-meta mono">
          {isOpen ? (
            <span className={countdown.isFinalWindow ? "text-amber" : ""}>
              {countdown.text}
            </span>
          ) : (
            <span>{auction.winner ? `Winner: ${auction.winner}` : "No bids"}</span>
          )}
        </div>
      </div>
    </button>
  );
}

export default function AuctionSidebar({
  auctions,
  selectedId,
  serverNowMs,
  loading,
  error,
  onSelect,
  onOpenCreate,
}) {
  const openAuctions = auctions.filter((a) => a.status === "open");
  const closedAuctions = auctions.filter((a) => a.status === "closed");

  return (
    <aside className="sidebar card">
      <div className="sidebar-section">
        <div className="section-header">
          <h2 className="section-title">Open Auctions</h2>
          <span className="count-pill">{openAuctions.length}</span>
        </div>

        {loading && auctions.length === 0 ? (
          <div className="skeleton-stack">
            <div className="skeleton-box" />
            <div className="skeleton-box" />
          </div>
        ) : error && auctions.length === 0 ? (
          <div className="empty-box empty-box-error">
            <p>{error}</p>
          </div>
        ) : openAuctions.length === 0 ? (
          <div className="empty-box">
            <p className="empty-title">No live auctions</p>
            <p className="empty-copy">
              Launch a new auction to start real-time bidding.
            </p>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={onOpenCreate}
            >
              + Create Auction
            </button>
          </div>
        ) : (
          <div className="sidebar-list">
            {openAuctions.map((auction) => (
              <AuctionCard
                key={auction.id}
                auction={auction}
                isSelected={auction.id === selectedId}
                serverNowMs={serverNowMs}
                onSelect={onSelect}
              />
            ))}
          </div>
        )}
      </div>

      <div className="sidebar-divider" />

      <div className="sidebar-section">
        <div className="section-header">
          <h2 className="section-title">Completed Auctions</h2>
          <span className="count-pill">{closedAuctions.length}</span>
        </div>

        {closedAuctions.length === 0 ? (
          <div className="empty-box">
            <p className="empty-copy">Completed auctions will appear here.</p>
          </div>
        ) : (
          <div className="sidebar-list sidebar-list-scroll">
            {closedAuctions.map((auction) => (
              <AuctionCard
                key={auction.id}
                auction={auction}
                isSelected={auction.id === selectedId}
                serverNowMs={serverNowMs}
                onSelect={onSelect}
              />
            ))}
          </div>
        )}
      </div>
    </aside>
  );
}
