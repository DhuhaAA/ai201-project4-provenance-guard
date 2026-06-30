"""Provenance Guard — Flask API.

Endpoints:
  POST /submit   classify a piece of text (rate-limited)
  POST /appeal   contest a classification -> status under_review
  GET  /log      recent audit-log entries (transparency / grading)
  GET  /reviews  the human reviewer's appeal queue
  GET  /health   liveness probe
"""

from __future__ import annotations

import os
import uuid

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from provenance import audit
from provenance.labels import make_label
from provenance.scoring import classify

load_dotenv()

app = Flask(__name__)

# Rate limiting. See README "Rate limiting" for the reasoning behind these numbers.
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)

audit.init_db()


@app.errorhandler(429)
def ratelimit_handler(e):
    return (
        jsonify(
            {
                "error": "rate_limit_exceeded",
                "message": (
                    "You're submitting too quickly. The limit is 10 per minute / 100 "
                    "per day. Please slow down and try again shortly."
                ),
                "detail": str(e.description),
            }
        ),
        429,
    )


@app.route("/", methods=["GET"])
def index():
    return render_template("index.html")


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "service": "provenance-guard"})


@app.route("/submit", methods=["POST"])
@limiter.limit("10 per minute;100 per day")
def submit():
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    creator_id = (data.get("creator_id") or "").strip()

    if not text:
        return jsonify({"error": "missing_field", "message": "`text` is required."}), 400
    if not creator_id:
        return jsonify({"error": "missing_field", "message": "`creator_id` is required."}), 400

    content_id = str(uuid.uuid4())
    scored = classify(text)
    label = make_label(scored["attribution"], scored["confidence"])

    audit_payload = audit.record_classification(content_id, creator_id, text, scored)

    return jsonify(
        {
            "content_id": content_id,
            "creator_id": creator_id,
            "attribution": scored["attribution"],
            "confidence": scored["confidence"],
            "confidence_band": scored["confidence_band"],
            "ai_likelihood": scored["ai_likelihood"],
            "signals": scored["signals"],
            "label": label,
            "status": "classified",
            "timestamp": audit_payload["timestamp"],
        }
    )


@app.route("/appeal", methods=["POST"])
def appeal():
    data = request.get_json(silent=True) or {}
    content_id = (data.get("content_id") or "").strip()
    reasoning = (data.get("creator_reasoning") or "").strip()

    if not content_id:
        return jsonify({"error": "missing_field", "message": "`content_id` is required."}), 400
    if not reasoning:
        return (
            jsonify({"error": "missing_field", "message": "`creator_reasoning` is required."}),
            400,
        )

    payload = audit.record_appeal(content_id, reasoning)
    if payload is None:
        return (
            jsonify(
                {"error": "not_found", "message": f"No content found for id {content_id!r}."}
            ),
            404,
        )

    return jsonify(
        {
            "content_id": content_id,
            "status": "under_review",
            "message": (
                "Your appeal has been received and logged alongside the original "
                "decision. A human reviewer will take it from here — no automated "
                "re-classification has been performed."
            ),
            "timestamp": payload["timestamp"],
        }
    )


@app.route("/log", methods=["GET"])
def log():
    limit = request.args.get("limit", default=50, type=int)
    return jsonify({"entries": audit.get_log(limit)})


@app.route("/reviews", methods=["GET"])
def reviews():
    return jsonify({"queue": audit.get_review_queue()})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
