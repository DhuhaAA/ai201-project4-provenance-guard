"""Signal 2 — Stylometric heuristics (pure Python, stdlib only).

This signal never looks at *meaning*. It only counts structural properties of the
text and folds them into a single AI-likelihood score in [0, 1]. The thesis it
encodes: **AI prose is statistically uniform; human prose is bursty and varied.**

Sub-features, each mapped to its own AI-likelihood in [0, 1]:

  burstiness  — coefficient of variation of sentence lengths. LLMs emit sentences
                of similar length; humans mix a 3-word sentence with a 40-word one.
                LOW variation  -> AI-like.
  vocab_ttr   — type-token ratio (unique words / total words). Human casual writing
                repeats words; very even, "safe-but-varied" vocab reads AI-like.
  punct_var   — variety of punctuation actually used (does it reach for ; : — ? ! ...
                or just commas and periods?). Few distinct marks -> AI-like.
  mean_len    — average sentence length. AI tends toward longer, even sentences.

These are combined with fixed weights. The blind spots are real and documented in
planning.md: it is meaningless on very short text and misreads deliberately uniform
human styles (poetry, lists, legal prose) as AI — which is why this signal is given
the smaller weight in the final ensemble.
"""

from __future__ import annotations

import re
import statistics
from typing import Dict

# Sub-feature weights (sum to 1.0). Burstiness is the strongest stylometric tell.
_W_BURST = 0.40
_W_TTR = 0.20
_W_PUNCT = 0.20
_W_MEANLEN = 0.20

_SENTENCE_SPLIT = re.compile(r"[.!?]+(?:\s+|$)")
_WORD = re.compile(r"[A-Za-z']+")
_PUNCT_MARKS = set(";:—–-?!…\"'()")


def _split_sentences(text: str) -> list[str]:
    parts = [s.strip() for s in _SENTENCE_SPLIT.split(text) if s.strip()]
    return parts


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def stylometry_signal(text: str) -> Dict:
    """Return {p_ai, metrics, note} for `text`.

    p_ai is the structural AI-likelihood in [0, 1]; metrics exposes the raw numbers
    so the audit log and the README can show *why*.
    """
    words = _WORD.findall(text.lower())
    sentences = _split_sentences(text)
    word_count = len(words)
    sent_count = max(len(sentences), 1)

    sentence_lengths = [len(_WORD.findall(s)) for s in sentences] or [word_count]

    # --- burstiness: coefficient of variation of sentence lengths ---
    if len(sentence_lengths) >= 2 and statistics.mean(sentence_lengths) > 0:
        cv = statistics.pstdev(sentence_lengths) / statistics.mean(sentence_lengths)
    else:
        cv = 0.0
    # Human writing typically has CV ~0.5+. Low CV -> AI-like.
    # Map: cv >= 0.6 -> 0.0 (very human), cv <= 0.1 -> 1.0 (very AI).
    burst_ai = _clamp((0.6 - cv) / 0.5)

    # --- type-token ratio ---
    ttr = len(set(words)) / word_count if word_count else 0.0
    # Very low TTR (heavy repetition) reads human/casual; mid-high even TTR reads AI.
    # Map the "AI sweet spot" ~0.55-0.75 to high score, extremes to low.
    if ttr <= 0.45:
        ttr_ai = 0.2  # lots of repetition -> looks human/poetic
    elif ttr >= 0.85:
        ttr_ai = 0.3  # extremely diverse -> often human/idiosyncratic
    else:
        ttr_ai = _clamp((ttr - 0.45) / 0.30)  # ramps toward 1.0 near 0.75

    # --- punctuation variety ---
    distinct_punct = len({c for c in text if c in _PUNCT_MARKS})
    # 0-1 distinct "rich" marks -> AI-like; 3+ -> human-like.
    punct_ai = _clamp((2 - distinct_punct) / 2)

    # --- mean sentence length ---
    mean_len = statistics.mean(sentence_lengths) if sentence_lengths else 0.0
    # Short, choppy (<12) -> human; long, even (>24) -> AI-like.
    meanlen_ai = _clamp((mean_len - 12) / 12)

    raw = (
        _W_BURST * burst_ai
        + _W_TTR * ttr_ai
        + _W_PUNCT * punct_ai
        + _W_MEANLEN * meanlen_ai
    )

    note = None
    if word_count < 40:
        # Too little text for variance to mean anything — pull toward 0.5 (uncertain)
        # and flag it so the scorer can downweight this signal.
        raw = 0.5 + (raw - 0.5) * 0.4
        note = "short_text_unreliable"

    return {
        "p_ai": round(_clamp(raw), 4),
        "metrics": {
            "word_count": word_count,
            "sentence_count": sent_count,
            "burstiness_cv": round(cv, 4),
            "type_token_ratio": round(ttr, 4),
            "distinct_punctuation": distinct_punct,
            "mean_sentence_length": round(mean_len, 2),
            "sub_scores": {
                "burstiness_ai": round(burst_ai, 4),
                "ttr_ai": round(ttr_ai, 4),
                "punctuation_ai": round(punct_ai, 4),
                "mean_length_ai": round(meanlen_ai, 4),
            },
        },
        "note": note,
    }
