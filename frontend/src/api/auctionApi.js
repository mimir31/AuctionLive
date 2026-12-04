export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

export class ApiError extends Error {
  constructor(message, { status = 0, code = "api_error", payload = null, isNetworkError = false } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.payload = payload;
    this.isNetworkError = isNetworkError;
  }
}

async function requestJson(path, options = {}) {
  let response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
    });
  } catch (err) {
    throw new ApiError(
      err instanceof Error ? err.message : "Unable to reach AuctionLive server",
      { status: 0, code: "network_error", isNetworkError: true }
    );
  }

  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }

  if (!response.ok) {
    const message =
      data?.message ||
      (Array.isArray(data?.detail)
        ? data.detail.map((d) => d.msg).join(", ")
        : data?.detail) ||
      `Request failed (${response.status})`;
    throw new ApiError(message, {
      status: response.status,
      code: data?.error || data?.reason || "http_error",
      payload: data,
      isNetworkError: false,
    });
  }

  return data;
}

export async function checkHealth() {
  return requestJson("/health", { method: "GET" });
}

export async function listAuctions() {
  return requestJson("/auctions", { method: "GET" });
}

export async function getAuction(auctionId) {
  return requestJson(`/auctions/${encodeURIComponent(auctionId)}`, {
    method: "GET",
  });
}

export async function createAuction(payload) {
  return requestJson("/auctions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getBids(auctionId) {
  return requestJson(`/auctions/${encodeURIComponent(auctionId)}/bids`, {
    method: "GET",
  });
}

/**
 * Submit a bid. Both HTTP 200 (accepted) and HTTP 409 (business rejection)
 * return the structured BidOutcomeResponse body.
 */
export async function placeBid(auctionId, { bidder, amount, idempotency_key }) {
  let response;
  try {
    response = await fetch(
      `${API_BASE_URL}/auctions/${encodeURIComponent(auctionId)}/bids`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ bidder, amount, idempotency_key }),
      }
    );
  } catch (err) {
    throw new ApiError(
      err instanceof Error
        ? `Network error: ${err.message}`
        : "Network connection lost while submitting bid",
      { status: 0, code: "network_error", isNetworkError: true }
    );
  }

  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }

  if (response.status === 200 || response.status === 409) {
    return {
      httpStatus: response.status,
      outcome: data,
    };
  }

  const message =
    data?.message ||
    (Array.isArray(data?.detail)
      ? data.detail.map((d) => d.msg).join(", ")
      : data?.detail) ||
    `Bid request failed (${response.status})`;

  throw new ApiError(message, {
    status: response.status,
    code: data?.error || "http_error",
    payload: data,
    isNetworkError: false,
  });
}

/**
 * Subscribe to real-time SSE updates for an auction using named events.
 */
export function subscribeAuctionStream(
  auctionId,
  { lastVersion, onSnapshot, onBid, onClosed, onOpen, onError }
) {
  const params = new URLSearchParams();
  if (typeof lastVersion === "number" && lastVersion > 0) {
    params.set("last_version", String(lastVersion));
  }
  const query = params.toString();
  const url = `${API_BASE_URL}/auctions/${encodeURIComponent(auctionId)}/stream${
    query ? `?${query}` : ""
  }`;

  const source = new EventSource(url);

  const safeParse = (event) => {
    try {
      return JSON.parse(event.data);
    } catch {
      return null;
    }
  };

  source.onopen = () => {
    onOpen?.();
  };

  source.addEventListener("snapshot", (event) => {
    const payload = safeParse(event);
    if (payload) onSnapshot?.(payload);
  });

  source.addEventListener("bid", (event) => {
    const payload = safeParse(event);
    if (payload) onBid?.(payload);
  });

  source.addEventListener("closed", (event) => {
    const payload = safeParse(event);
    if (payload) onClosed?.(payload);
  });

  source.onerror = (err) => {
    onError?.(err);
  };

  return {
    close: () => {
      source.close();
    },
  };
}
