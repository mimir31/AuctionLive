import React from "react";

export default function Header({
  backendStatus,
  lastSyncMs,
  onOpenCreate,
  onRefresh,
}) {
  const statusConfig = {
    connected: {
      label: "Backend Connected",
      dotClass: "dot-emerald",
      pillClass: "status-pill-emerald",
    },
    reconnecting: {
      label: "Reconnecting",
      dotClass: "dot-amber",
      pillClass: "status-pill-amber",
    },
    offline: {
      label: "Backend Offline",
      dotClass: "dot-red",
      pillClass: "status-pill-red",
    },
  }[backendStatus] || {
    label: "Checking Backend...",
    dotClass: "dot-amber",
    pillClass: "status-pill-amber",
  };

  return (
    <header className="app-header">
      <div className="header-inner">
        <div className="brand-group">
          <div className="brand-mark" aria-hidden="true">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
              <path
                d="M14.5 5.5L18.5 9.5M9 11L13 15M4 20L10.5 13.5M12.5 3.5L20.5 11.5L17.5 14.5L9.5 6.5L12.5 3.5Z"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </div>
          <div>
            <div className="brand-name">AuctionLive</div>
            <div className="brand-subtitle">Real-Time Bidding Desk</div>
          </div>
        </div>

        <div className="header-actions">
          <div
            className={`status-pill ${statusConfig.pillClass}`}
            title={
              lastSyncMs
                ? `Last server sync: ${new Date(lastSyncMs).toLocaleTimeString()}`
                : "Checking backend health"
            }
          >
            <span className={`status-dot ${statusConfig.dotClass}`} />
            <span>{statusConfig.label}</span>
          </div>

          <button
            type="button"
            className="btn btn-secondary btn-icon"
            onClick={onRefresh}
            title="Refresh auctions"
            aria-label="Refresh auctions"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none">
              <path
                d="M21 12a9 9 0 1 1-2.64-6.36M21 3v6h-6"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </button>

          <button
            type="button"
            className="btn btn-primary"
            onClick={onOpenCreate}
          >
            + Create Auction
          </button>
        </div>
      </div>
    </header>
  );
}
