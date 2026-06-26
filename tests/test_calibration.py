"""Calibration tests — do the scores separate the way we intend?

Run directly (`python tests/test_calibration.py`) for a readable table, or under
pytest. These assertions use the *direction* of the score (AI-leaning vs human-leaning
vs uncertain band), not exact values, so they hold whether the LLM signal is the real
Groq model or the deterministic fallback.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from provenance.scoring import AI_THRESHOLD, HUMAN_THRESHOLD, classify  # noqa: E402

CLEARLY_AI = (
    "Artificial intelligence represents a transformative paradigm shift in modern "
    "society. It is important to note that while the benefits of AI are numerous, it is "
    "equally essential to consider the ethical implications. Furthermore, stakeholders "
    "across various sectors must collaborate to ensure responsible deployment."
)

CLEARLY_HUMAN = (
    "ok so i finally tried that new ramen place downtown and honestly? underwhelming. "
    "the broth was fine but they put WAY too much sodium in it and i was thirsty for "
    "like three hours after. my friend got the spicy version and said it was better. "
    "probably won't go back unless someone drags me there"
)

BORDERLINE_FORMAL_HUMAN = (
    "The relationship between monetary policy and asset price inflation has been "
    "extensively studied in the literature. Central banks face a fundamental tension "
    "between their mandate for price stability and the unintended consequences of "
    "prolonged low interest rates on equity and real estate valuations."
)

BORDERLINE_EDITED_AI = (
    "I've been thinking a lot about remote work lately. There are genuine tradeoffs — "
    "flexibility and no commute on one side, isolation and blurred work-life boundaries "
    "on the other. Studies show productivity varies widely by individual and role type."
)

CASES = [
    ("clearly AI", CLEARLY_AI),
    ("clearly human", CLEARLY_HUMAN),
    ("borderline formal human", BORDERLINE_FORMAL_HUMAN),
    ("borderline edited AI", BORDERLINE_EDITED_AI),
]


def run_table():
    print(f"{'case':26} {'p_ai':>6} {'conf':>6} {'llm':>6} {'style':>6}  verdict")
    print("-" * 72)
    results = {}
    for name, text in CASES:
        r = classify(text)
        results[name] = r
        print(
            f"{name:26} {r['ai_likelihood']:>6.2f} {r['confidence']:>6.2f} "
            f"{r['signals']['llm']['score']:>6.2f} "
            f"{r['signals']['stylometry']['score']:>6.2f}  {r['attribution']}"
        )
    return results


def test_ai_scores_higher_than_human():
    ai = classify(CLEARLY_AI)["ai_likelihood"]
    human = classify(CLEARLY_HUMAN)["ai_likelihood"]
    assert ai > human, f"expected AI ({ai}) > human ({human})"


def test_clear_human_not_accused():
    # The cardinal rule: clearly human text must never be called AI.
    assert classify(CLEARLY_HUMAN)["attribution"] != "likely_ai"


def test_scores_in_range():
    for _, text in CASES:
        r = classify(text)
        assert 0.0 <= r["ai_likelihood"] <= 1.0
        assert 0.0 <= r["confidence"] <= 1.0


def test_thresholds_sane():
    assert HUMAN_THRESHOLD < 0.5 < AI_THRESHOLD


if __name__ == "__main__":
    run_table()
