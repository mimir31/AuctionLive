import React, { useEffect, useState } from "react";
import { rupeesToPaise } from "../utils/format.js";

const INITIAL_FORM = {
  title: "",
  description: "",
  startingPriceRupees: "100",
  minIncrementRupees: "10",
  durationSeconds: "60",
};

export default function CreateAuctionModal({ isOpen, onClose, onCreate }) {
  const [form, setForm] = useState(INITIAL_FORM);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!isOpen) return;
    setError("");
    const onKeyDown = (e) => {
      if (e.key === "Escape" && !submitting) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen, submitting, onClose]);

  if (!isOpen) return null;

  const updateField = (key, value) => {
    setForm((prev) => ({ ...prev, [key]: value }));
    if (error) setError("");
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (submitting) return;

    const title = form.title.trim();
    const description = form.description.trim();
    const starting_price = rupeesToPaise(form.startingPriceRupees);
    const min_increment = rupeesToPaise(form.minIncrementRupees);
    const duration = Number(form.durationSeconds);

    if (!title) {
      setError("Please enter an auction title.");
      return;
    }
    if (!starting_price) {
      setError("Starting price must be a positive amount in ₹.");
      return;
    }
    if (!min_increment) {
      setError("Minimum increment must be a positive amount in ₹.");
      return;
    }
    if (!Number.isInteger(duration) || duration <= 0) {
      setError("Duration must be a positive whole number of seconds.");
      return;
    }

    setSubmitting(true);
    setError("");
    try {
      await onCreate({
        title,
        description,
        starting_price,
        min_increment,
        duration_seconds: duration,
      });
      setForm(INITIAL_FORM);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create auction.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="create-auction-title"
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
    >
      <div className="modal-card card">
        <div className="modal-header">
          <div>
            <h2 id="create-auction-title" className="modal-title">
              Create Live Auction
            </h2>
            <p className="modal-subtitle">
              All amounts are entered in INR (₹) and stored in integer paise.
            </p>
          </div>
          <button
            type="button"
            className="btn-close"
            onClick={onClose}
            disabled={submitting}
            aria-label="Close modal"
          >
            ✕
          </button>
        </div>

        <form onSubmit={handleSubmit} className="modal-form">
          <div className="form-field">
            <label htmlFor="auction-title">Title</label>
            <input
              id="auction-title"
              type="text"
              maxLength={200}
              placeholder="e.g., Vintage Mechanical Chronograph"
              value={form.title}
              onChange={(e) => updateField("title", e.target.value)}
              autoFocus
              required
            />
          </div>

          <div className="form-field">
            <label htmlFor="auction-description">Description</label>
            <textarea
              id="auction-description"
              rows={3}
              maxLength={2000}
              placeholder="Condition, provenance, or lot highlights..."
              value={form.description}
              onChange={(e) => updateField("description", e.target.value)}
            />
          </div>

          <div className="form-grid-2">
            <div className="form-field">
              <label htmlFor="auction-start-price">Starting Price (₹)</label>
              <div className="input-prefix-wrap">
                <span className="input-prefix">₹</span>
                <input
                  id="auction-start-price"
                  type="number"
                  step="0.01"
                  min="0.01"
                  className="mono"
                  value={form.startingPriceRupees}
                  onChange={(e) =>
                    updateField("startingPriceRupees", e.target.value)
                  }
                  required
                />
              </div>
            </div>

            <div className="form-field">
              <label htmlFor="auction-min-increment">Minimum Increment (₹)</label>
              <div className="input-prefix-wrap">
                <span className="input-prefix">₹</span>
                <input
                  id="auction-min-increment"
                  type="number"
                  step="0.01"
                  min="0.01"
                  className="mono"
                  value={form.minIncrementRupees}
                  onChange={(e) =>
                    updateField("minIncrementRupees", e.target.value)
                  }
                  required
                />
              </div>
            </div>
          </div>

          <div className="form-field">
            <label htmlFor="auction-duration">Duration (Seconds)</label>
            <div className="duration-row">
              <input
                id="auction-duration"
                type="number"
                min="1"
                step="1"
                className="mono"
                value={form.durationSeconds}
                onChange={(e) => updateField("durationSeconds", e.target.value)}
                required
              />
              <div className="preset-group">
                {[30, 60, 120, 300].map((sec) => (
                  <button
                    key={sec}
                    type="button"
                    className={`preset-btn ${
                      Number(form.durationSeconds) === sec
                        ? "preset-btn-active"
                        : ""
                    }`}
                    onClick={() => updateField("durationSeconds", String(sec))}
                  >
                    {sec}s
                  </button>
                ))}
              </div>
            </div>
          </div>

          {error && <div className="alert alert-red">{error}</div>}

          <div className="modal-actions">
            <button
              type="button"
              className="btn btn-secondary"
              onClick={onClose}
              disabled={submitting}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={submitting}
            >
              {submitting ? "Creating..." : "Launch Auction"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
