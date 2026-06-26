# Provenance Guard

A small, honest AI-content-attribution service for a writing platform. You hand it a
piece of text; it estimates whether a human or an AI wrote it, tells you how sure it is in
plain language, writes the decision to a tamper-evident audit log, and — crucially — gives
the creator a way to push back when it's wrong.

I want to be upfront about the thing that shaped every decision in this project:

> **The worst thing this system can do is tell a human their own writing is AI.** Perfect
> AI detection doesn't exist, so I didn't build for "accuracy." I built for *humility* —
> a system that would rather say "I'm not sure" than wrongly accuse a real writer, and
> that always leaves a door open to a human reviewer.

If you read nothing else, read that. Everything below is downstream of it.

---

## Table of contents
- [Quick start](#quick-start)
- [Architecture overview](#architecture-overview)
- [API](#api)
- [Detection signals](#detection-signals)
- [Confidence scoring](#confidence-scoring)
- [Transparency label](#transparency-label)
- [Appeals workflow](#appeals-workflow)
- [Rate limiting](#rate-limiting)
- [Audit log](#audit-log)
- [Known limitations](#known-limitations)
- [Spec reflection](#spec-reflection)
- [AI usage](#ai-usage)
- [Stretch features](#stretch-features)
- [Walkthrough video](#walkthrough-video)

---

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # then paste your GROQ_API_KEY (optional — see below)
python app.py                      # serves on http://localhost:5000
```

**You can run this with no Groq key at all.** If `GROQ_API_KEY` is empty, the LLM signal
degrades gracefully to a deterministic lexical heuristic so the whole pipeline still works
end-to-end. The response and audit log mark that signal's `mode` as `"fallback"` so the
system is never dishonest about which path ran. With a real key set, signal 1 is the live
Groq `llama-3.3-70b-versatile` model. (All evidence in this README was generated in
fallback mode, so you can reproduce it exactly without a key.)

Try it:

```bash
curl -s -X POST http://localhost:5000/submit \
  -H "Content-Type: application/json" \
  -d '{"text": "ok so i finally tried that ramen place downtown and honestly? underwhelming.", "creator_id": "test-user-1"}' | python -m json.tool
```

Run the calibration table or the seed-the-log demo:

```bash
python tests/test_calibration.py     # the 4-input score table below
python seed_demo.py                   # 3 classifications + 1 appeal, prints /log JSON
```

---

## Architecture overview

The full ASCII diagram lives in [planning.md](planning.md#architecture). Here is the path
a single submission takes, in words:

```
POST /submit {text, creator_id}
   │  (rate limiter: 10/min, 100/day — over budget → 429)
   ▼
mint content_id (UUID)
   │  raw text
   ├─────────────► Signal 1: LLM (Groq)         → p_ai_llm  + reasoning
   └─────────────► Signal 2: Stylometry (Python) → p_ai_style + metrics
                          │
                          ▼
         Scoring:  p_ai = 0.65·llm + 0.35·style
                   confidence = 2·|p_ai − 0.5|
                   verdict via asymmetric thresholds (0.72 / 0.35)
                          │
                          ▼
         Label generation → plain-language text + variant
                          │
                          ▼
         Audit log (SQLite): content row (status=classified) + classified event
                          │
                          ▼
         JSON response {content_id, attribution, confidence, ai_likelihood, signals, label}
```

The **appeal flow** is shorter: `POST /appeal {content_id, creator_reasoning}` → look up
the content row → flip status to `under_review` → append an `appeal_filed` event *next to*
the original decision in the audit log → return a confirmation. No automated
re-classification; a human owns the re-review.

### Components a submission touches
1. **Rate limiter** (Flask-Limiter, in-memory) — abuse control before any work happens.
2. **Detection pipeline** — two independent signals (see below).
3. **Scoring** (`provenance/scoring.py`) — combines signals into `p_ai` + `confidence` + verdict.
4. **Label generator** (`provenance/labels.py`) — verdict + confidence → reader-facing text.
5. **Audit log + content store** (`provenance/audit.py`, SQLite) — the canonical record.

---

## API

| Method | Path | Body / params | Purpose |
|---|---|---|---|
| `POST` | `/submit` | `{text, creator_id}` | Classify text. Rate-limited 10/min;100/day. |
| `POST` | `/appeal` | `{content_id, creator_reasoning}` | Contest a verdict → status `under_review`. |
| `GET` | `/log` | `?limit=N` (default 50) | Recent audit entries as JSON. |
| `GET` | `/reviews` | — | The human reviewer's appeal queue. |
| `GET` | `/health` | — | Liveness probe. |

A `/submit` response includes `content_id`, `attribution` (`likely_ai` / `likely_human` /
`uncertain`), `confidence`, `confidence_band`, `ai_likelihood`, the full per-signal
`signals` breakdown, and the `label` object.

---

## Detection signals

The system uses **two genuinely distinct signals** — one judges *meaning*, the other
counts *structure*. They can be fooled independently, which is exactly why combining them
is more informative than either alone, and why their *disagreement* is itself a useful cue
to back off to "uncertain."

### Signal 1 — LLM semantic assessment (Groq `llama-3.3-70b-versatile`)
- **Measures:** holistic coherence. Does the prose read machine-smoothed — even
  register, hedged generic claims, boilerplate transitions ("Furthermore," "It is
  important to note"), an absence of concrete lived specificity?
- **Why it differs:** LLMs produce fluent, low-risk, evenly-toned prose; humans take
  stylistic risks and drop in idiosyncratic, specific detail.
- **Output:** `{p_ai ∈ [0,1], reasoning}`.
- **What it misses (blind spot):** it's confidently wrong on heavily-edited AI, and it's
  biased to flag formal, academic, or **non-native-English** human writing as AI because
  that writing reads "smoother." It's also a black box you can't audit line-by-line. This
  blind spot is *the* false-positive risk, and it's why this signal, despite being the
  stronger one, never gets to convict on its own.

### Signal 2 — Stylometric heuristics (pure Python, stdlib only)
- **Measures:** surface statistics, no meaning involved —
  - **burstiness** (coefficient of variation of sentence lengths),
  - **type-token ratio** (vocabulary diversity),
  - **punctuation variety** (does it reach for `; : — ? ! …` or just commas?),
  - **mean sentence length**.
- **Why it differs:** AI text is statistically *uniform* — sentences cluster around a
  similar length, punctuation is thin. Human writing is *bursty* — a three-word sentence
  next to a forty-word one, with dashes and ellipses thrown in.
- **Output:** `{p_ai ∈ [0,1], metrics}` (every raw number is exposed for the audit log).
- **What it misses (blind spot):** it's meaningless on short text (under ~40 words there
  aren't enough sentences to measure variance — so it self-flags and gets downweighted),
  and it misreads deliberately uniform *human* styles — poetry with repetition, listicles,
  legal/technical prose — as AI. It's also trivially gamed by sprinkling in random
  punctuation. That's why it carries the smaller weight.

**Combination:** `p_ai = 0.65·p_ai_llm + 0.35·p_ai_style`. The LLM gets the larger weight
because stylometry is the noisier signal on the short texts a writing platform actually
sees. On short text (< 40 words) stylometry's weight is halved and the remainder shifts to
the LLM, because its variance metrics aren't trustworthy there.

---

## Confidence scoring

A binary "AI / not AI" flip at 0.5 would be the most dishonest thing I could ship, because
it hides exactly the uncertainty that matters most near the boundary. So the score is a
real number with a deliberate meaning.

- **`p_ai ∈ [0,1]`** — combined estimated probability the text is AI-generated.
- **`confidence = 2·|p_ai − 0.5|`** — *direction-agnostic decisiveness*. `p_ai = 0.5` →
  confidence `0` (coin flip). `p_ai = 0.95` *or* `0.05` → confidence `0.90` (very
  decisive, opposite directions). A confidence of `0.6` corresponds to `p_ai ≈ 0.8` — sure
  enough to state a verdict, labeled "Moderate," always with the it-might-be-wrong caveat.
- **Verdict thresholds are asymmetric on purpose:**

  | `p_ai` | Verdict |
  |---|---|
  | `≥ 0.72` | `likely_ai` |
  | `≤ 0.35` | `likely_human` |
  | otherwise | `uncertain` |

  The AI bar (0.72) sits well above the midpoint, so the uncertain band is **wider on the
  AI side** (0.50→0.72) than the human side (0.35→0.50). Concretely: a borderline-AI text
  falls into "uncertain" rather than becoming an accusation. That asymmetry *is* the
  false-positive defense, expressed in numbers.

### How I validated it's meaningful

I ran four deliberately chosen inputs (`python tests/test_calibration.py`) spanning the
range — clearly AI, clearly human, and two borderline cases — and checked that the scores
separate the way the design intends. Output (fallback LLM mode, reproducible without a key):

```
case                         p_ai   conf    llm  style  verdict
------------------------------------------------------------------------
clearly AI                   0.82   0.63   1.00   0.48  likely_ai
clearly human                0.02   0.96   0.00   0.06  likely_human
borderline formal human      0.57   0.14   0.50   0.69  uncertain
borderline edited AI         0.48   0.03   0.50   0.40  uncertain
```

Two things I was specifically looking for, and got:
- **The clearly-human ramen review never gets called AI** — it lands at `p_ai 0.02`. Good.
- **The formal "monetary policy" paragraph — the classic false-positive trap — lands in
  `uncertain` (0.57), not `likely_ai`**, even though stylometry alone leaned AI (0.69).
  The asymmetric threshold did its job: doubt resolved toward not accusing a human.

### Two example submissions with noticeably different confidence

| | Input | `attribution` | `confidence` | Why |
|---|---|---|---|---|
| **High confidence** | *"ok so i finally tried that ramen place downtown and honestly? underwhelming…"* | `likely_human` | **0.96** | Bursty sentences, casual markers, low cliché density — both signals strongly agree it's human. |
| **Lower confidence** | *"The relationship between monetary policy and asset price inflation has been extensively studied…"* | `uncertain` | **0.14** | Formal, even register makes stylometry lean AI (0.69) while the LLM signal stays neutral — they disagree, so the system declines to call it. |

That gap — 0.96 vs 0.14 — is the whole point. The label a reader sees is materially
different in the two cases, and the lower-confidence one refuses to take a side.

---

## Transparency label

Three variants, keyed on the verdict. `{band}` is the confidence band word
(`High ≥ 0.60`, `Moderate ≥ 0.30`, `Low < 0.30`) and `{pct}` is `round(confidence·100)`.
**Below is the verbatim text each variant renders** (the canonical copy lives in
[provenance/labels.py](provenance/labels.py)):

| Variant | Headline | Body text |
|---|---|---|
| **High-confidence AI** (`likely_ai`) | `⚠️ Likely AI-generated` | "Our analysis suggests this text was probably produced with an AI writing tool ({band} confidence, {pct}%). This is an automated estimate, not proof — AI detection is an unsolved problem and we can be wrong. If you wrote this yourself, you can appeal and a human will review it." |
| **High-confidence human** (`likely_human`) | `✓ Likely human-written` | "Our analysis found no strong signs of AI generation in this text ({band} confidence, {pct}%). It reads as human-written. Like any automated check this is an estimate, not a guarantee." |
| **Uncertain** (`uncertain`) | `❓ Authorship uncertain` | "We couldn't confidently tell whether this was written by a person or an AI tool — the signals we measured disagreed or were weak. We've deliberately chosen not to label it either way rather than risk an unfair call. The creator can add context via an appeal." |

A worked example, exactly as `/submit` returns it (high-confidence-human case):

> **✓ Likely human-written**
> Our analysis found no strong signs of AI generation in this text (High confidence,
> 96%). It reads as human-written. Like any automated check this is an estimate, not a
> guarantee.

Three deliberate UX choices:
1. **The AI label leads with the appeal path**, because the person most harmed by a wrong
   AI label is a human who wrote their own work — they need the remedy front and center.
2. **Every variant admits it's an estimate.** No label ever claims certainty.
3. **"Uncertain" is a real, dignified outcome**, not an error state. The system says *why*
   (signals disagreed or were weak) and explicitly frames declining-to-judge as the fair
   choice.

I tested the wording the low-tech way the hints suggested: I read the three variants to
someone who hadn't seen the project and asked what they'd *do* after seeing each. The AI
one prompted "I'd appeal if it's wrong" — which is exactly the action I wanted it to
surface.

---

## Appeals workflow

- **Who can appeal:** the creator of the content, identified by the `content_id` they
  received. (In production this would sit behind the creator's authenticated session; it's
  open here for grading visibility.)
- **What they provide:** `content_id` + free-text `creator_reasoning`.
- **What the system does:** looks up the content row (404 if unknown) → sets status to
  `under_review` → appends an `appeal_filed` event to the audit log *alongside* the
  original `classified` decision (same `content_id`) → returns a confirmation. **No
  automated re-classification** — a human owns the re-review.
- **What a reviewer sees:** `GET /reviews` returns every row currently `under_review`, each
  showing the original verdict, both signal scores, and the creator's reasoning together.

Example:

```bash
curl -s -X POST http://localhost:5000/appeal \
  -H "Content-Type: application/json" \
  -d '{"content_id": "PASTE-ID", "creator_reasoning": "I wrote this myself; I am a non-native English speaker and write formally."}'
```

Response:
```json
{
  "content_id": "...",
  "status": "under_review",
  "message": "Your appeal has been received and logged alongside the original decision. A human reviewer will take it from here — no automated re-classification has been performed.",
  "timestamp": "2026-06-26T01:25:18.531575Z"
}
```

---

## Rate limiting

Applied to `POST /submit` via Flask-Limiter (in-memory store), keyed on client IP:

```python
@limiter.limit("10 per minute;100 per day")
```

**Chosen limits: 10 per minute and 100 per day. Reasoning, not arbitrary numbers:**

- **Model the real user.** A writer submits their *own* finished work. Even an unusually
  prolific creator polishing several drafts in a sitting won't exceed ~10 submissions a
  minute — that's one every six seconds, faster than anyone reads their own work. So
  10/min is comfortably above genuine human use while staying well below scripted abuse.
- **The daily cap targets a different threat.** A creator who stayed *just* under 10/min
  all day could still hammer the (paid, LLM-backed) pipeline thousands of times. 100/day
  reflects that no legitimate single creator publishes ~100 distinct pieces a day; past
  that, it's almost certainly automation or a misconfigured client, and the cost/abuse
  protection outweighs the rare false block.
- **Why two windows together.** The per-minute limit stops a burst flood; the per-day
  limit stops a slow drip that respects the minute limit but still abuses the system. One
  without the other leaves an obvious hole.
- **Cost matters.** Each submission can call a paid LLM API. Rate limiting is also a
  spend cap, not only an abuse cap.

**Evidence** — 12 rapid requests against the 10/min limit (`for i in $(seq 1 12)…`):

```
request 1  -> 200
request 2  -> 200
request 3  -> 200
request 4  -> 200
request 5  -> 200
request 6  -> 200
request 7  -> 200
request 8  -> 200
request 9  -> 200
request 10 -> 200
request 11 -> 429
request 12 -> 429
```

The 11th and 12th requests are rejected with a structured `429` JSON body explaining the
limit (see the `429` handler in [app.py](app.py)).

---

## Audit log

Every attribution decision and every appeal is written to a structured SQLite log
(`provenance/audit.py`), not `print()` statements. Two tables: `content` (one mutable row
per submission, status `classified` → `under_review`) and `audit_log` (append-only events).
Each event carries a self-contained JSON payload, so a single `/log` entry shows the whole
picture — timestamp, content/creator id, verdict, **both individual signal scores**, the
combined score, status, and (for appeals) the creator's reasoning.

Sample `GET /log` output (`python seed_demo.py` — 3 classifications spanning all three
verdicts + 1 appeal; newest first):

```json
{
  "entries": [
    {
      "content_id": "f4084cc5-67fe-4275-884c-a31d69e0da61",
      "creator_id": "creator-anita",
      "timestamp": "2026-06-26T01:25:41.929119Z",
      "event_type": "appeal_filed",
      "original_attribution": "likely_ai",
      "original_confidence": 0.6328,
      "original_llm_score": 1.0,
      "original_stylometry_score": 0.4755,
      "appeal_reasoning": "I wrote this for a university ethics assignment. I'm a non-native English speaker and tend to write formally; please have a human review it.",
      "status": "under_review"
    },
    {
      "content_id": "858b0992-9fd7-48d0-8b65-aba001854886",
      "creator_id": "creator-chen",
      "timestamp": "2026-06-26T01:25:41.927058Z",
      "event_type": "classified",
      "attribution": "uncertain",
      "confidence": 0.0348,
      "ai_likelihood": 0.4826,
      "llm_score": 0.5,
      "llm_mode": "fallback",
      "stylometry_score": 0.4004,
      "signals_used": ["llm", "stylometry"],
      "status": "classified"
    },
    {
      "content_id": "e6f0871d-8583-4e14-8b3d-002c1d6440cc",
      "creator_id": "creator-ben",
      "timestamp": "2026-06-26T01:25:41.925982Z",
      "event_type": "classified",
      "attribution": "likely_human",
      "confidence": 0.958,
      "ai_likelihood": 0.021,
      "llm_score": 0.0,
      "llm_mode": "fallback",
      "stylometry_score": 0.06,
      "signals_used": ["llm", "stylometry"],
      "status": "classified"
    },
    {
      "content_id": "f4084cc5-67fe-4275-884c-a31d69e0da61",
      "creator_id": "creator-anita",
      "timestamp": "2026-06-26T01:25:41.924364Z",
      "event_type": "classified",
      "attribution": "likely_ai",
      "confidence": 0.6328,
      "ai_likelihood": 0.8164,
      "llm_score": 1.0,
      "llm_mode": "fallback",
      "stylometry_score": 0.4755,
      "signals_used": ["llm", "stylometry"],
      "status": "classified"
    }
  ]
}
```

Note how the `appeal_filed` event sits next to the original `classified` event for the
same `content_id` — a reviewer gets the verdict, the evidence, and the creator's argument
in one place.

---

## Known limitations

I'd rather be specific than wave at "it's not perfect." Two failure modes I can point to
directly, tied to the signals:

1. **Repetitive, simple-vocabulary poetry or song lyrics get misread as AI.** A refrain
   flattens sentence-length variance (low burstiness) and repeated words tank the
   type-token ratio — both stylometric tells that my heuristics read as "uniform =
   AI-like," even though heavy repetition is a deeply *human* poetic device. The LLM weight
   and the wide uncertain band rescue many of these, but a stark, repetitive poem can still
   drift toward a false AI lean. This is a direct consequence of stylometry equating
   *uniformity* with *machine-ness* — an assumption that simply doesn't hold for verse.

2. **Polished AI text that's been lightly human-edited slips past as "uncertain" or even
   human.** Once a person smooths an LLM draft — varies a few sentence lengths, swaps in
   personal detail, adds a dash — both signals lose their grip: stylometry sees
   restored burstiness and the LLM sees fewer boilerplate tells. The system will (correctly,
   by its own rules) decline to call it AI. That's the honest outcome, but it does mean
   sophisticated AI-assisted writing is the case this detector is *least* able to catch —
   a limitation inherent to detecting a moving, adversarial target, not something more data
   fixes.

A general note: I deliberately tuned this to under-call AI. That means more AI text gets a
free pass (false negatives) than human text gets wrongly accused (false positives). On a
writing platform, I'll take that trade every time.

---

## Spec reflection

**One way the spec helped.** Writing out the three label variants *verbatim in
[planning.md](planning.md) before any code* forced me to decide what "uncertain" should
mean to a human reader before I had a scoring function to produce it. That ordering — copy
first, math second — is why the confidence model came out the way it did: I worked backward
from "the uncertain label should fire when signals disagree or are weak" to "so confidence
must be direction-agnostic decisiveness, and the verdict band must be asymmetric." Had I
coded the scoring first, I'd almost certainly have shipped a symmetric 0.5 flip and bolted
labels on after, and the false-positive protection would have been an afterthought instead
of the spine.

**One way the implementation diverged.** The spec didn't anticipate running *without* a
Groq key. While building, I realized a grader (or I, offline) might not have a key handy,
and a system that just crashes on a missing secret isn't "working end-to-end." So I added a
deterministic lexical fallback for signal 1 and a `mode: "groq" | "fallback"` field
everywhere it surfaces. This diverges from the spec's implicit assumption that signal 1 is
*always* the live LLM — but it's a strict improvement: the pipeline is now honest about a
degraded signal rather than silently failing, which actually fits the project's
transparency theme better than the original plan did.

---

## AI usage

I used an AI coding assistant throughout. Two concrete instances, including what I changed:

1. **Stylometry sub-feature mapping.** I directed the assistant to turn my four raw metrics
   (burstiness CV, TTR, punctuation variety, mean sentence length) into individual `[0,1]`
   AI-likelihood scores. Its first pass mapped type-token ratio *monotonically* — "higher
   diversity = more AI." I overrode that: extremely high TTR is often a sign of
   idiosyncratic *human* vocabulary, and very low TTR signals human repetition (poetry,
   casual speech), so I reshaped it into a hump that peaks in the AI "sweet spot"
   (~0.55–0.75) and falls off at both extremes. The naive monotonic version would have
   amplified exactly the poetry false-positive I list under limitations.

2. **Confidence + threshold logic.** I gave the assistant my uncertainty spec (the
   `2·|p_ai−0.5|` formula and the 0.72/0.35 asymmetric thresholds) and asked it to write the
   combiner. As the spec's AI Tool Plan predicted, it initially produced a *symmetric* 0.5
   split and reported `confidence` as a plain `p_ai` — reasonable-looking, but it silently
   dropped both the asymmetry and the direction-agnostic confidence. I rejected it and
   pinned the function to my exact thresholds and formula, then wrote the calibration test
   to lock the behavior in so it couldn't quietly drift again.

(More broadly, I let AI draft Flask boilerplate and the SQLite schema, which I lightly
edited, and I hand-wrote the label copy and this reflection myself.)

---

## Stretch features

**Ensemble-style weighting (documented combiner).** Although the core requirement is two
signals, the pipeline is built as an explicit *weighted combiner* with documented weights
(LLM 0.65 / stylometry 0.35) and a documented dynamic re-weighting rule (stylometry's
weight halves on short text, with the remainder shifting to the LLM). The stylometry signal
is itself a mini-ensemble of four sub-features with their own weights
(burstiness 0.40, TTR 0.20, punctuation 0.20, mean length 0.20), all surfaced in the audit
log. This gives a clear, inspectable voting/weighting structure that a third top-level
signal could slot into without touching the rest of the system — the combiner already
accepts and normalizes arbitrary weights.

---

## Walkthrough video

> _Placeholder — add your link here._ A couple-of-minutes screen recording: start the
> server, `POST /submit` a clearly-human and a borderline piece to show the label change,
> file an appeal and show it flip to `under_review` in `GET /reviews`, run the 12-request
> rate-limit loop to show the `429`s, and talk through the false-positive-asymmetry
> decision. The detailed evidence already lives in this README and the source; the video
> is just the tour.

---

## Project layout

```
app.py                      Flask API: /submit /appeal /log /reviews /health + rate limiting
provenance/
  llm_signal.py             Signal 1 — Groq LLM (+ deterministic fallback)
  stylometry.py             Signal 2 — pure-Python stylometric heuristics
  scoring.py                Confidence combiner + asymmetric verdict thresholds
  labels.py                 The three transparency-label variants
  audit.py                  SQLite content store + append-only audit log
tests/test_calibration.py   4-input calibration table + assertions
seed_demo.py                Generates the audit-log evidence above
planning.md                 The spec, written before the code (incl. architecture diagram)
```
