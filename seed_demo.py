"""Seed the audit log with demo submissions + one appeal, then print /log JSON.

Run with the Flask app NOT required — it talks to the pipeline + audit log directly.
Used to generate the audit-log evidence pasted into the README.

    python seed_demo.py
"""

from __future__ import annotations

import json
import uuid

from provenance import audit
from provenance.scoring import classify
from tests.test_calibration import (
    BORDERLINE_EDITED_AI,
    CLEARLY_AI,
    CLEARLY_HUMAN,
)

audit.init_db()

DEMO = [
    ("creator-anita", CLEARLY_AI),
    ("creator-ben", CLEARLY_HUMAN),
    ("creator-chen", BORDERLINE_EDITED_AI),
]

ids = []
for creator_id, text in DEMO:
    cid = str(uuid.uuid4())
    scored = classify(text)
    audit.record_classification(cid, creator_id, text, scored)
    ids.append((cid, creator_id, scored["attribution"]))
    print(f"submitted {cid}  {creator_id:16} -> {scored['attribution']} "
          f"(conf {scored['confidence']})")

# File an appeal on the first (clearly-AI) submission to demonstrate the flow.
appeal_cid = ids[0][0]
audit.record_appeal(
    appeal_cid,
    "I wrote this for a university ethics assignment. I'm a non-native English speaker "
    "and tend to write formally; please have a human review it.",
)
print(f"\nappeal filed on {appeal_cid}")

print("\n=== GET /log output ===")
print(json.dumps({"entries": audit.get_log()}, indent=2))
