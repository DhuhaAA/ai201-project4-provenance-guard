"""Confidence scoring — combine the two signals into one calibrated verdict.

Design (see planning.md Q2). The combined probability the text is AI:

    p_ai = w_llm * p_ai_llm + w_style * p_ai_style

Default weights 0.65 / 0.35 (LLM trusted more; stylometry is noisier). On short text
stylometry is unreliable, so its weight is halved and the remainder shifts to the LLM.

Confidence is *direction-agnostic* decisiveness:

    confidence = 2 * |p_ai - 0.5|         # 0.5 -> 0.0 (coin flip), 0.95/0.05 -> 0.90

Verdict thresholds are ASYMMETRIC on purpose. A false positive (accusing a human) is
the worst outcome, so the bar to call something AI (0.72) is higher than the bar to
call it human (0.35); doubt resolves toward *not accusing*.
"""

from __future__ import annotations

from typing import Dict

from .llm_signal import llm_signal
from .stylometry import stylometry_signal

# Ensemble weights
W_LLM = 0.65
W_STYLE = 0.35

# Asymmetric verdict thresholds (on p_ai)
AI_THRESHOLD = 0.72
HUMAN_THRESHOLD = 0.35

# Confidence bands (on confidence)
BAND_HIGH = 0.60
BAND_MODERATE = 0.30


def _verdict(p_ai: float) -> str:
    if p_ai >= AI_THRESHOLD:
        return "likely_ai"
    if p_ai <= HUMAN_THRESHOLD:
        return "likely_human"
    return "uncertain"


def confidence_band(confidence: float) -> str:
    if confidence >= BAND_HIGH:
        return "High"
    if confidence >= BAND_MODERATE:
        return "Moderate"
    return "Low"


def classify(text: str) -> Dict:
    """Run both signals and produce the full scored result for `text`."""
    llm = llm_signal(text)
    style = stylometry_signal(text)

    # Adjust weights when stylometry flagged itself unreliable on short text.
    w_llm, w_style = W_LLM, W_STYLE
    if style.get("note") == "short_text_unreliable":
        w_style = W_STYLE / 2
        w_llm = 1.0 - w_style

    p_ai = w_llm * llm["p_ai"] + w_style * style["p_ai"]
    p_ai = round(max(0.0, min(1.0, p_ai)), 4)

    confidence = round(2 * abs(p_ai - 0.5), 4)
    verdict = _verdict(p_ai)

    return {
        "attribution": verdict,
        "ai_likelihood": p_ai,
        "confidence": confidence,
        "confidence_band": confidence_band(confidence),
        "signals": {
            "llm": {
                "score": llm["p_ai"],
                "weight": round(w_llm, 4),
                "mode": llm["mode"],
                "reasoning": llm["reasoning"],
            },
            "stylometry": {
                "score": style["p_ai"],
                "weight": round(w_style, 4),
                "metrics": style["metrics"],
                "note": style["note"],
            },
        },
    }
