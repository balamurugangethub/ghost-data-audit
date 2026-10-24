# Token Usage and Cost Report

## Final full-dataset run (produced `output.csv`)

Command: `python src/main.py` with `GEMINI_API_KEY` set — 518 requests (plus the 32 samples'
texts, which share the intent batches). Provider: **Google Gemini API, free tier**.

The free tier timed out on part of the first pass, so the run was completed in two passes; the
second pass reused the first pass's cached answers and fetched only what was missing. Both passes
are counted below (cumulative = the complete model work behind `output.csv`).

| Provider | Model | Purpose | Calls | Input tokens | Output tokens | Total tokens | Cost (USD) |
|---|---|---|---|---|---|---|---|
| Google | gemini-flash-latest | screenshots + intent batches (pass 1) | 7 | 11,317 | 22,804 | 34,121 | 0.00 (free tier) |
| Google | gemini-flash-lite-latest | fallback when the main model was rate-limited (passes 1–2) | 11 | 18,783 | 6,242 | 25,025 | 0.00 (free tier) |
| **Overall** | | | **18** | **30,100** | **29,046** | **59,146** | **0.00** |

* Work done: 11 screenshot transcriptions + 7 batched intent checks covering all 398 distinct
  request texts (550 requests incl. samples).
* Average tokens per request: 59,146 / 518 ≈ **114 tokens**. Cost per request: **$0.00**.
* Output tokens include Gemini "thinking" tokens (`thoughtsTokenCount`), which dominate the
  `gemini-flash-latest` image calls.
* Batching 60 request texts per call keeps the whole run under ~20 calls, inside free-tier daily caps.
* Raw counters: `evaluation/usage_stats_run1.json` (pass 1) and `evaluation/usage_stats.json` (pass 2,
  9 calls + 9 cache hits).

## Earlier, development-time model use

The reviewed screenshot transcriptions in `cache/vision_cache.json` were produced once by Claude
(`claude-opus-5-5`) in the development session (11 images; ≈ 24.8K input / 5.0K output tokens,
estimated, not metered; ≈ $0.20 at $4 / $20 per million tokens).

## Offline mode

Without a key, `python src/main.py` makes 0 calls and produces a byte-identical `output.csv`
(verified): the model layer cross-checks the engine, it never silently changes an answer.
