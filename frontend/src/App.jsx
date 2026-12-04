import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  checkHealth,
  createAuction,
  getAuction,
  getBids,
  listAuctions,
  subscribeAuctionStream,
} from "./api/auctionApi.js";
import AuctionRoom from "./components/AuctionRoom.jsx";
import AuctionSidebar from "./components/AuctionSidebar.jsx";
import BidHistoryPanel from "./components/BidHistoryPanel.jsx";
import CreateAuctionModal from "./components/CreateAuctionModal.jsx";
import Header from "./components/Header.jsx";

export default function App() {
  const [auctions, setAuctions] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [selectedAuction, setSelectedAuction] = useState(null);
  const [bids, setBids] = useState([]);

  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState("");
  const [bidsLoading, setBidsLoading] = useState(false);

  const [backendStatus, setBackendStatus] = useState("reconnecting");
  const [sseStatus, setSseStatus] = useState("idle");
  const [lastSyncMs, setLastSyncMs] = useState(null);

  // Server-authoritative clock offset = server_time_ms - Date.now()
  const [clockOffsetMs, setClockOffsetMs] = useState(0);
  const [nowTickMs, setNowTickMs] = useState(() => Date.now());

  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [extensionAlert, setExtensionAlert] = useState(null);

  const selectedIdRef = useRef(selectedId);
  selectedIdRef.current = selectedId;

  const selectedAuctionRef = useRef(selectedAuction);
  selectedAuctionRef.current = selectedAuction;

  const extensionTimerRef = useRef(null);

  const syncServerClock = useCallback((serverTimeMs) => {
    if (typeof serverTimeMs === "number" && Number.isFinite(serverTimeMs)) {
      setClockOffsetMs(serverTimeMs - Date.now());
      setLastSyncMs(Date.now());
    }
  }, []);

  const showExtensionBanner = useCallback((auctionId, extensionCount) => {
    if (extensionTimerRef.current) {
      clearTimeout(extensionTimerRef.current);
    }
    setExtensionAlert({
      id: `${auctionId}-${extensionCount}-${Date.now()}`,
      auctionId,
      extensionCount,
    });
    extensionTimerRef.current = setTimeout(() => {
      setExtensionAlert(null);
    }, 8000);
  }, []);

  useEffect(() => {
    return () => {
      if (extensionTimerRef.current) clearTimeout(extensionTimerRef.current);
    };
  }, []);

  // 250ms UI tick for smooth server-authoritative countdown display
  useEffect(() => {
    const interval = setInterval(() => {
      setNowTickMs(Date.now());
    }, 250);
    return () => clearInterval(interval);
  }, []);

  const serverNowMs = nowTickMs + clockOffsetMs;

  // Apply an authoritative Auction object while ignoring stale state versions
  const applyAuthoritativeAuction = useCallback(
    (incoming, { extended = false } = {}) => {
      if (!incoming || !incoming.id) return;
      syncServerClock(incoming.server_time_ms);

      // Update sidebar list entry monotonically
      setAuctions((prev) => {
        const index = prev.findIndex((item) => item.id === incoming.id);
        if (index === -1) {
          return [incoming, ...prev];
        }
        if (incoming.version < prev[index].version) {
          return prev;
        }
        const next = [...prev];
        next[index] = incoming;
        return next;
      });

      if (selectedIdRef.current === incoming.id) {
        setSelectedAuction((prev) => {
          if (prev && prev.id === incoming.id && incoming.version < prev.version) {
            return prev;
          }
          if (
            prev &&
            prev.id === incoming.id &&
            (extended || incoming.extension_count > prev.extension_count)
          ) {
            showExtensionBanner(incoming.id, incoming.extension_count);
          } else if (!prev && extended) {
            showExtensionBanner(incoming.id, incoming.extension_count);
          }
          return incoming;
        });
      }
    },
    [showExtensionBanner, syncServerClock]
  );

  const fetchAuctionsList = useCallback(async () => {
    try {
      const data = await listAuctions();
      syncServerClock(data.server_time_ms);
      setBackendStatus("connected");
      setListError("");

      const fetched = data.auctions || [];
      setAuctions((prev) => {
        const prevMap = new Map(prev.map((a) => [a.id, a]));
        return fetched.map((item) => {
          const existing = prevMap.get(item.id);
          if (existing && existing.version > item.version) {
            return existing;
          }
          return item;
        });
      });

      // Auto-select first open auction (or first auction overall) on initial load
      if (!selectedIdRef.current && fetched.length > 0) {
        const firstOpen = fetched.find((a) => a.status === "open") || fetched[0];
        setSelectedId(firstOpen.id);
        setSelectedAuction(firstOpen);
      } else if (selectedIdRef.current) {
        const match = fetched.find((a) => a.id === selectedIdRef.current);
        if (match) {
          applyAuthoritativeAuction(match);
        }
      }
    } catch (err) {
      setBackendStatus("offline");
      setListError(
        err instanceof Error ? err.message : "Failed to load auctions"
      );
    } finally {
      setListLoading(false);
    }
  }, [applyAuthoritativeAuction, syncServerClock]);

  const fetchAuctionDetailAndBids = useCallback(
    async (auctionId, { showSpinner = false } = {}) => {
      if (!auctionId) return;
      if (showSpinner) setBidsLoading(true);
      try {
        const [auctionData, bidsData] = await Promise.all([
          getAuction(auctionId),
          getBids(auctionId),
        ]);
        if (selectedIdRef.current !== auctionId) return;
        setBackendStatus("connected");
        applyAuthoritativeAuction(auctionData);
        setBids(bidsData.bids || []);
      } catch {
        // Keep current view; health/SSE tracks connectivity
      } finally {
        if (showSpinner && selectedIdRef.current === auctionId) {
          setBidsLoading(false);
        }
      }
    },
    [applyAuthoritativeAuction]
  );

  // Initial load + periodic background list & health refresh
  useEffect(() => {
    let active = true;
    const init = async () => {
      try {
        const health = await checkHealth();
        if (!active) return;
        syncServerClock(health.server_time_ms);
        setBackendStatus("connected");
      } catch {
        if (active) setBackendStatus("offline");
      }
      if (active) {
        await fetchAuctionsList();
      }
    };
    init();

    const listInterval = setInterval(() => {
      fetchAuctionsList();
    }, 4000);

    return () => {
      active = false;
      clearInterval(listInterval);
    };
  }, [fetchAuctionsList, syncServerClock]);

  // Selection handler
  const handleSelectAuction = useCallback(
    (auctionId) => {
      if (auctionId === selectedIdRef.current) return;
      setSelectedId(auctionId);
      setExtensionAlert(null);
      setBids([]);
      const cached = auctions.find((a) => a.id === auctionId) || null;
      setSelectedAuction(cached);
    },
    [auctions]
  );

  // SSE subscription + polling fallback for the active auction
  useEffect(() => {
    if (!selectedId) {
      setSseStatus("idle");
      return;
    }

    let disposed = false;
    let streamHandle = null;
    let pollInterval = null;

    const startPollingFallback = () => {
      if (pollInterval) return;
      pollInterval = setInterval(() => {
        if (!disposed) {
          fetchAuctionDetailAndBids(selectedId, { showSpinner: false });
        }
      }, 1500);
    };

    const stopPollingFallback = () => {
      if (pollInterval) {
        clearInterval(pollInterval);
        pollInterval = null;
      }
    };

    // Fetch authoritative detail + full bid history immediately on selection
    fetchAuctionDetailAndBids(selectedId, { showSpinner: true });

    const currentStatus = selectedAuctionRef.current?.status;
    if (currentStatus === "closed") {
      setSseStatus("closed");
      return () => {
        disposed = true;
      };
    }

    setSseStatus("connecting");
    const lastKnownVersion =
      selectedAuctionRef.current?.id === selectedId
        ? selectedAuctionRef.current.version
        : undefined;

    streamHandle = subscribeAuctionStream(selectedId, {
      lastVersion: lastKnownVersion,
      onOpen: () => {
        if (disposed) return;
        setBackendStatus("connected");
        setSseStatus("connected");
        stopPollingFallback();
      },
      onSnapshot: (payload) => {
        if (disposed) return;
        setSseStatus("connected");
        stopPollingFallback();
        if (payload.auction) {
          applyAuthoritativeAuction(payload.auction);
        }
      },
      onBid: (payload) => {
        if (disposed) return;
        setSseStatus("connected");
        stopPollingFallback();
        const wasExtended = Boolean(payload.bid?.extended);
        if (payload.auction) {
          applyAuthoritativeAuction(payload.auction, { extended: wasExtended });
        }
        if (payload.bid) {
          setBids((prev) => {
            if (prev.some((b) => b.seq === payload.bid.seq)) return prev;
            return [...prev, payload.bid];
          });
        }
        // Sync authoritative bid list so no gaps ever persist
        getBids(selectedId)
          .then((res) => {
            if (!disposed && selectedIdRef.current === selectedId) {
              setBids(res.bids || []);
            }
          })
          .catch(() => {});
      },
      onClosed: (payload) => {
        if (disposed) return;
        if (payload.auction) {
          applyAuthoritativeAuction(payload.auction);
        }
        setSseStatus("closed");
        stopPollingFallback();
        streamHandle?.close();
        getBids(selectedId)
          .then((res) => {
            if (!disposed && selectedIdRef.current === selectedId) {
              setBids(res.bids || []);
            }
          })
          .catch(() => {});
      },
      onError: () => {
        if (disposed) return;
        if (selectedAuctionRef.current?.status === "closed") {
          setSseStatus("closed");
          streamHandle?.close();
          stopPollingFallback();
          return;
        }
        setSseStatus("polling");
        startPollingFallback();
      },
    });

    return () => {
      disposed = true;
      stopPollingFallback();
      streamHandle?.close();
    };
  }, [selectedId, applyAuthoritativeAuction, fetchAuctionDetailAndBids]);

  // If local server-synced clock reaches 00:00 while still marked open,
  // poll once quickly so the UI catches the backend reaper's closure promptly
  // even if an SSE frame was delayed.
  useEffect(() => {
    if (!selectedAuction || selectedAuction.status !== "open") return;
    if (selectedAuction.end_time_ms - serverNowMs > 0) return;

    const timer = setTimeout(() => {
      fetchAuctionDetailAndBids(selectedAuction.id, { showSpinner: false });
    }, 400);
    return () => clearTimeout(timer);
  }, [
    selectedAuction,
    serverNowMs,
    fetchAuctionDetailAndBids,
  ]);

  const handleCreateAuction = async (payload) => {
    const created = await createAuction(payload);
    syncServerClock(created.server_time_ms);
    setBackendStatus("connected");
    setAuctions((prev) => [created, ...prev.filter((a) => a.id !== created.id)]);
    setSelectedId(created.id);
    setSelectedAuction(created);
    setBids([]);
    setExtensionAlert(null);
  };

  const handleManualRefresh = async () => {
    await fetchAuctionsList();
    if (selectedIdRef.current) {
      await fetchAuctionDetailAndBids(selectedIdRef.current, {
        showSpinner: false,
      });
    }
  };

  return (
    <div className="app-shell">
      <Header
        backendStatus={backendStatus}
        lastSyncMs={lastSyncMs}
        onOpenCreate={() => setIsCreateOpen(true)}
        onRefresh={handleManualRefresh}
      />

      <main className="workspace-grid">
        <AuctionSidebar
          auctions={auctions}
          selectedId={selectedId}
          serverNowMs={serverNowMs}
          loading={listLoading}
          error={listError}
          onSelect={handleSelectAuction}
          onOpenCreate={() => setIsCreateOpen(true)}
        />

        <AuctionRoom
          auction={selectedAuction}
          serverNowMs={serverNowMs}
          extensionAlert={extensionAlert}
          onDismissExtension={() => setExtensionAlert(null)}
          onAuctionStateReceived={applyAuthoritativeAuction}
          onRefreshAuction={(id) =>
            fetchAuctionDetailAndBids(id, { showSpinner: false })
          }
          onOpenCreate={() => setIsCreateOpen(true)}
        />

        <BidHistoryPanel
          auction={selectedAuction}
          bids={bids}
          bidsLoading={bidsLoading}
          sseStatus={sseStatus}
        />
      </main>

      <CreateAuctionModal
        isOpen={isCreateOpen}
        onClose={() => setIsCreateOpen(false)}
        onCreate={handleCreateAuction}
      />
    </div>
  );
}
