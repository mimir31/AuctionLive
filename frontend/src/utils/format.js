const inrWholeFormatter = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  minimumFractionDigits: 0,
  maximumFractionDigits: 0,
});

const inrPaiseFormatter = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

/**
 * Format integer paise into INR currency display.
 */
export function formatINR(paise) {
  if (typeof paise !== "number" || !Number.isFinite(paise)) {
    return "—";
  }
  const rupees = paise / 100;
  return paise % 100 === 0
    ? inrWholeFormatter.format(rupees)
    : inrPaiseFormatter.format(rupees);
}

/**
 * Convert a rupee string/number input into integer paise.
 * Returns null if invalid or <= 0.
 */
export function rupeesToPaise(value) {
  if (value === null || value === undefined) return null;
  const normalized = String(value).replace(/,/g, "").trim();
  if (!normalized) return null;
  const num = Number(normalized);
  if (!Number.isFinite(num) || num <= 0) return null;
  const paise = Math.round(num * 100);
  if (!Number.isSafeInteger(paise) || paise <= 0) return null;
  return paise;
}

/**
 * Convert integer paise into an editable rupee string.
 */
export function paiseToRupeeString(paise) {
  if (typeof paise !== "number" || !Number.isFinite(paise)) return "";
  if (paise % 100 === 0) return String(paise / 100);
  return (paise / 100).toFixed(2);
}

/**
 * Format remaining milliseconds into a clean countdown object.
 */
export function formatCountdown(remainingMs) {
  const clamped = Math.max(0, Math.floor(remainingMs));
  const totalSeconds = Math.ceil(clamped / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;

  const pad = (n) => String(n).padStart(2, "0");
  const text =
    hours > 0
      ? `${pad(hours)}:${pad(minutes)}:${pad(seconds)}`
      : `${pad(minutes)}:${pad(seconds)}`;

  return {
    text,
    totalSeconds,
    isFinalWindow: clamped > 0 && totalSeconds <= 30,
    isExpired: clamped <= 0,
  };
}

/**
 * Format epoch milliseconds as a crisp local timestamp (HH:MM:SS).
 */
export function formatTimestamp(ms) {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return "—";
  const date = new Date(ms);
  return date.toLocaleTimeString("en-IN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

/**
 * Generate a unique idempotency key for a logical bid.
 */
export function createIdempotencyKey() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `bid-${Date.now()}-${Math.random().toString(36).slice(2, 11)}`;
}
