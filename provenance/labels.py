"""Transparency label generation.

Turns a (verdict, confidence) pair into plain-language label text a non-technical
reader can act on. The exact wording of all three variants is the canonical copy
referenced in the README. Two principles drive the wording:

  1. Honesty about uncertainty — every label says "estimate, not proof".
  2. The false-positive asymmetry — the AI label leads with the appeal path, because
     the people most harmed by a wrong AI label are humans who wrote their own work.
"""

from __future__ import annotations

from typing import Dict

from .scoring import confidence_band


def make_label(verdict: str, confidence: float) -> Dict:
    pct = round(confidence * 100)
    band = confidence_band(confidence)

    if verdict == "likely_ai":
        return {
            "variant": "high_confidence_ai",
            "headline": "⚠️ Likely AI-generated",
            "body": (
                f"Our analysis suggests this text was probably produced with an AI "
                f"writing tool ({band} confidence, {pct}%). This is an automated "
                f"estimate, not proof — AI detection is an unsolved problem and we can "
                f"be wrong. If you wrote this yourself, you can appeal and a human will "
                f"review it."
            ),
            "confidence_pct": pct,
            "confidence_band": band,
        }

    if verdict == "likely_human":
        return {
            "variant": "high_confidence_human",
            "headline": "✓ Likely human-written",
            "body": (
                f"Our analysis found no strong signs of AI generation in this text "
                f"({band} confidence, {pct}%). It reads as human-written. Like any "
                f"automated check this is an estimate, not a guarantee."
            ),
            "confidence_pct": pct,
            "confidence_band": band,
        }

    # uncertain
    return {
        "variant": "uncertain",
        "headline": "❓ Authorship uncertain",
        "body": (
            "We couldn't confidently tell whether this was written by a person or an "
            "AI tool — the signals we measured disagreed or were weak. We've "
            "deliberately chosen not to label it either way rather than risk an unfair "
            "call. The creator can add context via an appeal."
        ),
        "confidence_pct": pct,
        "confidence_band": band,
    }
