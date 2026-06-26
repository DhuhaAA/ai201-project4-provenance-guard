"""Structured audit log + content store (SQLite, stdlib only).

Two tables:

  content    — one row per submission; mutable `status` (classified -> under_review).
  audit_log  — append-only event stream. Each event is self-contained (denormalized
               JSON payload) so a single /log entry shows the full picture: timestamp,
               content_id, creator, verdict, both signal scores, combined score, status,
               and appeal reasoning when present.

Every attribution decision and every appeal writes an audit_log event, satisfying the
requirement that confidence, signals used, and appeals are all captured.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Dict, List, Optional

_DB_PATH = os.environ.get("PROVENANCE_DB", "provenance.db")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS content (
                content_id   TEXT PRIMARY KEY,
                creator_id   TEXT NOT NULL,
                text_excerpt TEXT NOT NULL,
                attribution  TEXT NOT NULL,
                ai_likelihood REAL NOT NULL,
                confidence   REAL NOT NULL,
                llm_score    REAL NOT NULL,
                stylometry_score REAL NOT NULL,
                status       TEXT NOT NULL,
                created_at   TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                content_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                timestamp  TEXT NOT NULL,
                payload    TEXT NOT NULL
            );
            """
        )


def record_classification(content_id: str, creator_id: str, text: str, scored: Dict) -> Dict:
    """Persist a content row + a `classified` audit event. Returns the audit payload."""
    ts = _now_iso()
    excerpt = (text[:160] + "…") if len(text) > 160 else text
    llm_score = scored["signals"]["llm"]["score"]
    style_score = scored["signals"]["stylometry"]["score"]

    payload = {
        "content_id": content_id,
        "creator_id": creator_id,
        "timestamp": ts,
        "event_type": "classified",
        "attribution": scored["attribution"],
        "confidence": scored["confidence"],
        "ai_likelihood": scored["ai_likelihood"],
        "llm_score": llm_score,
        "llm_mode": scored["signals"]["llm"]["mode"],
        "stylometry_score": style_score,
        "signals_used": ["llm", "stylometry"],
        "status": "classified",
    }

    with _connect() as conn:
        conn.execute(
            """INSERT INTO content (content_id, creator_id, text_excerpt, attribution,
                   ai_likelihood, confidence, llm_score, stylometry_score, status, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                content_id, creator_id, excerpt, scored["attribution"],
                scored["ai_likelihood"], scored["confidence"], llm_score, style_score,
                "classified", ts,
            ),
        )
        conn.execute(
            "INSERT INTO audit_log (content_id, event_type, timestamp, payload) VALUES (?,?,?,?)",
            (content_id, "classified", ts, json.dumps(payload)),
        )
    return payload


def get_content(content_id: str) -> Optional[sqlite3.Row]:
    with _connect() as conn:
        cur = conn.execute("SELECT * FROM content WHERE content_id = ?", (content_id,))
        return cur.fetchone()


def record_appeal(content_id: str, creator_reasoning: str) -> Optional[Dict]:
    """Flip status -> under_review and append an `appeal_filed` event.

    Returns the audit payload, or None if content_id is unknown.
    """
    row = get_content(content_id)
    if row is None:
        return None

    ts = _now_iso()
    payload = {
        "content_id": content_id,
        "creator_id": row["creator_id"],
        "timestamp": ts,
        "event_type": "appeal_filed",
        "original_attribution": row["attribution"],
        "original_confidence": row["confidence"],
        "original_llm_score": row["llm_score"],
        "original_stylometry_score": row["stylometry_score"],
        "appeal_reasoning": creator_reasoning,
        "status": "under_review",
    }

    with _connect() as conn:
        conn.execute(
            "UPDATE content SET status = ? WHERE content_id = ?",
            ("under_review", content_id),
        )
        conn.execute(
            "INSERT INTO audit_log (content_id, event_type, timestamp, payload) VALUES (?,?,?,?)",
            (content_id, "appeal_filed", ts, json.dumps(payload)),
        )
    return payload


def get_log(limit: int = 50) -> List[Dict]:
    """Return the most recent audit events (newest first) as parsed dicts."""
    with _connect() as conn:
        cur = conn.execute(
            "SELECT payload FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
        )
        return [json.loads(r["payload"]) for r in cur.fetchall()]


def get_review_queue() -> List[Dict]:
    """Rows a human reviewer would see: everything currently under review."""
    with _connect() as conn:
        cur = conn.execute(
            "SELECT * FROM content WHERE status = 'under_review' ORDER BY created_at DESC"
        )
        return [dict(r) for r in cur.fetchall()]
