# Ghost Data Audit — proving personal data is really deleted

> A data pipeline that ingests evidence from 9 kinds of sources, reconstructs what every system
> looked like at a point in time, and proves whether a "completed" GDPR-style deletion actually
> removed a person's data — or lists exactly what is left and how to remove it.

![CI](https://img.shields.io/badge/tests-26%20passing-brightgreen) ![Python](https://img.shields.io/badge/python-3.10%2B-blue) ![DuckDB](https://img.shields.io/badge/warehouse-DuckDB-yellow)

![Dashboard](docs/img/dashboard.png)

## The problem

A company's deletion workflow says **"Complete"**, yet the customer's data still sits in search
indexes, support tickets, analytics, exports, database replicas and backups — and sync jobs quietly
recreate what was deleted. Built for the HackerRank Orchestrate (October 2026) challenge
*Ghost Data Still Exists*: 518 deletion requests, ~4,000 activity events and 94 evidence files
(SQL snapshots, JSON exports, logs in 8 formats, PDFs, screenshots).

**Headline finding:** of the requests the workflow reported as **COMPLETE, 65% still exposed personal
data** (165 of 254). Trusting the workflow would have been wrong two times out of three.

| Workflow claimed | Requests | Truly complete | Data remains |
|---|---|---|---|
| COMPLETE | 254 | 89 | **165 (65%)** |
| PARTIALLY_COMPLETE | 152 | 36 | 116 (76%) |
| NOT_STARTED | 102 | 26 | 76 (75%) |

## Results

| Metric | Value |
|---|---|
| Status accuracy on the 32 labelled samples | **100%** |
| Step precision / recall (exact match on 6 fields) | **100% / 98.4%** (F1 0.992) |
| Contest output score | **28.5 / 30** (top-tier) |
| Data-quality checks | 18 pass · 1 warn · 0 fail |
| Runtime, 518 requests | ~2 s, deterministic |
| LLM cost (Gemini free tier cross-check) | 18 calls, $0 |

## Architecture

```mermaid
flowchart LR
    subgraph Ingest
        A1[SQL snapshots<br/>primary + replicas] --> P
        A2[JSON exports & bundles] --> P
        A3[Logs · 8 dialects] --> P
        A4[PDFs · screenshots<br/>LLM transcription] --> P
        A5[Activity stream<br/>claims + checks] --> P
    end
    P[Parsers] --> O[(Normalized<br/>observations)]
    O --> E[Reasoning engine<br/>identity · lineage · point-in-time state · policy]
    E --> R[Remediation planner]
    R --> OUT[output.csv + audit trail]
    O --> W[(DuckDB warehouse)]
    OUT --> W
    W --> Q[SQL analytics]
    OUT --> DQ[Data-quality checks]
    OUT --> D[HTML dashboard]
```

## Data-engineering highlights

- **Schema unification.** 9 source formats (including 8 log dialects — bracketed, pipe-delimited,
  syslog, JSON, escaped cloud-runtime, key=value) normalized into one `Observation` model. Log
  `*_started` / `*_completed` lines are joined by trace id to recover the lookup key.
- **Point-in-time correctness.** Every state is reconstructed "as of" the audit timestamp, using
  file capture time (not log-line time) so late-arriving data can never leak into an answer.
- **Replication drift detection.** Primary and replica tables are kept apart; a row surviving in any
  replica is a finding (12 such rows found).
- **Entity resolution.** Users are matched across current and historical emails, phones and email
  hashes — exact matches only, so look-alike decoys (`g.silva76.jr@…`) never link.
- **Record linkage without keys.** Already-scrubbed records carry no identifier. They are attributed
  from the activity stream's structure: the deletion result mirrors each request's reported status,
  and each request's follow-up events sit at fixed second-offsets from its account deletion
  (an assignment solver; +9 points recall in the ablation).
- **Lineage.** Every verdict cites the exact file that proves it; `--explain` prints the full chain.
- **Warehouse + SQL.** Observations, activity, identities, verdicts and steps load into a DuckDB
  star schema; seven analytics queries in [`sql/`](sql) (claims vs reality, exposure by system,
  recreation paths, evidence lineage, replication drift, identity changes, review queue).
- **Data quality.** [`src/quality.py`](src/quality.py) checks inputs, parsing and outputs; see
  [`docs/data_quality.md`](docs/data_quality.md).
- **Tested and reproducible.** 26 pytest tests, 4 synthetic scenarios, ablation study, contract
  validator, GitHub Actions CI, byte-identical output across runs.

## Quick start

```bash
pip install -r src/requirements.txt
python scripts/get_dataset.py          # fetches the public challenge data into ./dataset
python src/main.py                     # audit 518 requests -> output.csv
python src/warehouse.py                # DuckDB warehouse + analytics -> docs/warehouse_insights.md
python src/quality.py                  # data-quality report -> docs/data_quality.md
python src/evaluation/dashboard.py     # HTML dashboard -> src/evaluation/dashboard.html
python -m pytest src/tests -q          # tests
python src/main.py --explain case_550  # why a verdict was reached
```

Optional: set `GEMINI_API_KEY` (free tier) to have the LLM re-read screenshots and double-check every
request's intent; its answers are only accepted when they agree with the verified facts.

## Example: one audit, explained

```text
$ python src/main.py --explain case_550
case_550  Verdict : INCOMPLETE  (confidence: high)
  - account_7225 [USER_PROFILE] linked via activity_3601; as of audit it is gone -> OK
  - audit_record_3831 [SECURITY_AUDIT_LOG] still exists. Policy: must be kept -> OK
  - tombstone_7389 [ACCOUNT_TOMBSTONE] still shows email, email_hash, name.
    Policy: may stay, but identifiers must be removed -> PROBLEM: REPORT_EXPOSED_PII, fix with REDACT_RECORD
```

## Repository layout

| Path | Purpose |
|---|---|
| `src/ghost/evidence.py` | parsers → normalized observations |
| `src/ghost/engine.py` | entity resolution, linkage, point-in-time state, policy, planning, confidence |
| `src/ghost/intent.py` · `src/ghost/llm.py` | multilingual request classification; LLM cross-checks |
| `src/warehouse.py` · `sql/` | DuckDB star schema and analytics |
| `src/quality.py` | data-quality checks |
| `src/evaluation/` | scorer, ablation, synthetic scenarios, validator, dashboard, reports |
| `src/tests/` | pytest suite |
| `docs/DESIGN.md` | every rule and how it was derived |

## What I learned

- Workflow statuses are claims; only observations are evidence — and "absence" needs proof too
  (an empty snapshot is evidence only when nothing direct contradicts it).
- Point-in-time correctness hinges on which timestamp you trust (file capture vs event time).
- When keys are missing, the *structure* of an event stream can still link records — but ambiguous
  matches should be flagged, not hidden (27 cases routed to a review queue).
- An LLM is most valuable at the edges (pixels, language) with deterministic cross-checks.

## Credits

Problem and dataset: [HackerRank Orchestrate — October 2026](https://github.com/interviewstreet/hackerrank-orchestrate-october26)
(data is fictional and not redistributed here). Built with Claude Code as an AI pair programmer.
