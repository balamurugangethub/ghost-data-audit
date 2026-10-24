# 👻 Ghost Data Audit

**Proving whether personal data is really deleted** — a Python + DuckDB pipeline that unifies 9 evidence
formats, rebuilds every system's state at a point in time, and audits 518 deletion requests in ~2 seconds.

![CI](https://github.com/balamurugangethub/ghost-data-audit/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/python-3.10%2B-blue) ![DuckDB](https://img.shields.io/badge/warehouse-DuckDB-yellow)
![Tests](https://img.shields.io/badge/tests-26%20passing-brightgreen)

![65% of completed deletions still exposed data](docs/img/claims_vs_reality.png)

## Architecture

```mermaid
flowchart LR
    subgraph SRC["📥 94 evidence files"]
        direction TB
        S1[("SQL snapshots<br/>primary + replicas")]
        S2["JSON exports<br/>& bundles"]
        S3["Logs<br/>8 formats"]
        S4["PDFs"]
        S5["Screenshots"]
        S6["Activity stream<br/>(claims)"]
    end

    subgraph ING["⚙️ Ingest & normalize"]
        direction TB
        P1["SQLite replay<br/>replica-aware"]
        P2["Tolerant log parser<br/>trace-id joins"]
        P3["LLM transcription<br/>Gemini, cross-checked"]
        OBS[("2,921 observations<br/>what · where · when · proof")]
    end

    subgraph ENG["🧠 Audit engine"]
        direction TB
        E0{"Deletion<br/>requested?"}
        E1["Identity<br/>current + past identifiers"]
        E2["Linkage<br/>keys · lineage · event batches"]
        E3["State at audit time<br/>claims ignored"]
        E4["Policy<br/>delete · redact · anonymize · retain"]
        E5["Planner<br/>findings → fixes → checks"]
    end

    subgraph OUT["📤 Outputs"]
        direction TB
        O1["Verdict + evidence<br/>output.csv"]
        O2[("DuckDB warehouse<br/>7 SQL analyses")]
        O3["Data-quality<br/>19 checks"]
        O4["Dashboard &<br/>--explain"]
    end

    S1 & S2 --> P1
    S3 & S6 --> P2
    S4 & S5 --> P3
    P1 & P2 & P3 --> OBS
    OBS --> E0
    E0 -- yes --> E1 --> E2 --> E3 --> E4 --> E5
    E0 -- no --> O1
    E5 --> O1
    OBS --> O2
    O1 --> O2 & O3 & O4
```

![How it works](docs/img/architecture.png)

## Results

![Results](docs/img/results.png)

![Where data survived deletion](docs/img/exposure_by_system.png)

## Every verdict is explained

![Explained case](docs/img/explained_case.png)

![Dashboard](docs/img/dashboard.png)

## What makes it interesting

| Challenge | Approach |
|---|---|
| 9 formats, 8 log dialects | one tolerant parser → one `Observation` model |
| "Complete" ≠ deleted | workflow results are claims; only observations count |
| Late-arriving data | point-in-time state using file capture time |
| Replication drift | primary vs replica tables compared row by row |
| Old emails & look-alike decoys | exact matching over every identifier ever held |
| Records already scrubbed of keys | linked from event-stream timing; ambiguity flagged, not hidden |
| LLM reliability | LLM output accepted only when it matches verified facts |

## Run it

```bash
pip install -r src/requirements.txt
python scripts/get_dataset.py      # public challenge data -> ./dataset
python src/main.py                 # audit -> output.csv
python src/warehouse.py            # DuckDB + SQL insights
python src/quality.py              # data-quality report
python -m pytest src/tests -q      # tests
python src/main.py --explain case_550
```

<details>
<summary>Repository layout</summary>

| Path | Purpose |
|---|---|
| `src/ghost/evidence.py` | parsers → observations |
| `src/ghost/engine.py` | identity, linkage, point-in-time state, policy, planner |
| `src/ghost/llm.py` · `intent.py` | LLM cross-checks, multilingual intent |
| `src/warehouse.py` · `sql/` | DuckDB star schema + analytics |
| `src/quality.py` | data-quality checks |
| `src/evaluation/` · `src/tests/` | scoring, ablation, scenarios, tests |
| `scripts/make_visuals.py` | regenerates every image in this README |
| `docs/DESIGN.md` | how each rule was derived |

</details>

---

Built for the [HackerRank Orchestrate](https://github.com/interviewstreet/hackerrank-orchestrate-october26) challenge
*Ghost Data Still Exists* (fictional data, not redistributed). AI pair programming with Claude Code.
