# Evaluation Report

All numbers reproduce with `python src/main.py --requests sample && python src/evaluation/main.py`.
Gold for the public evaluation is `dataset/sample_output.csv` (32 cases, 193 gold steps).

## 1. Sample-set results (final system)

| Metric | Value |
|---|---|
| Case-level `deletion_status` accuracy | **32 / 32 = 100.0%** |
| Step precision (exact match on phase, system, resource, operation, state, evidence) | **100.0%** (190 / 190 predicted steps correct) |
| Step recall | **98.4%** (190 / 193 gold steps) |
| Step F1 | **0.992** |
| Resource precision / recall (system + resource pairs) | 100.0% / 97.3% |
| Sequence accuracy (whole `steps_json` identical, order included) | **90.6%** (29 / 32) |

Field-level accuracy over position-aligned gold steps:

| phase | system_id | resource_id | operation | state | evidence_id |
|---|---|---|---|---|---|
| 98.4% | 95.9% | 95.9% | 95.9% | 95.9% | 97.9% |

(Field accuracy is position-aligned, so one missing step shifts every later step of that case;
precision above shows that no predicted step is wrong.)

**The three remaining misses are unrecoverable from participant data:** `account_004` (case_04),
`audit_record_6645` (case_18) and `audit_record_5569` (case_20) appear in no evidence file, no
activity row and no audit-log row. We chose not to guess identifiers.

## 2. Ablation (sample set)

`python src/evaluation/ablation.py` re-runs the audit with one component switched off.

| configuration | status acc | step P | step R | step F1 | sequence acc |
|---|---|---|---|---|---|
| (full system) | 1.000 | 1.000 | 0.984 | 0.992 | 0.906 |
| without deletion-batch attribution | 1.000 | 1.000 | 0.891 | 0.942 | 0.531 |
| without episode scoping | 1.000 | 0.950 | 0.984 | 0.967 | 0.688 |
| without profile-coverage absence proofs | 1.000 | 0.984 | 0.969 | 0.977 | 0.812 |
| without workflow-operation category signal | 0.969 | 0.989 | 0.964 | 0.976 | 0.875 |
| without one-audit-record filter | 1.000 | 1.000 | 0.984 | 0.992 | 0.906 |

The audit-record filter does not change the samples; it matters on the hidden set (case_45, where a
security timeline screenshot lists six unrelated events for the same subject).

## 3. Full-dataset run (518 requests)

* `validate_output.py`: 518 rows, sorted, valid JSON, legal (phase, operation, state) triples,
  contract ordering, evidence ids that exist and were captured by each case's `audit_at`: **0 problems**.
* Status mix: 357 INCOMPLETE, 151 COMPLETE, 10 NOT_APPLICABLE (every non-deletion request:
  phone update, marketing opt-out, export/access requests, login help, name correction, email change).
* Only 1 of 521 COMPLETE verification steps lacks a citation (an account whose deletion batch is
  its only trace).

## 3b. Live model cross-check (Gemini, free tier)

With `GEMINI_API_KEY` set, the agent re-reads every screenshot and re-classifies every request with
the model, then compares against the deterministic path (`intent_crosscheck.json`,
`vision_crosscheck.json`).

| Check | Result |
|---|---|
| Request intent (398 distinct texts, all 550 requests) | **398 / 398 agree** with the rules, 0 disagreements |
| Screenshot reading (11 images) | **8 / 11** parse to exactly the same records, identifiers and states as the reviewed transcription; 3 differ in layout only (email on a separate line from the record id, an attachment shown by file name), so the reviewed reading was kept |
| Final `output.csv` with vs without the model | byte-identical |

Design choice: a model misreading must never silently change an audit answer, so model output is
accepted only when it agrees with the reviewed facts, and every disagreement is written to disk.

## 3c. Explainability and confidence

Each case carries a confidence level so a human reviewer knows where to look first:

| Confidence | Cases | Typical reason |
|---|---|---|
| high | 356 | every record linked by identifiers or an unambiguous batch match, every state backed by visible evidence |
| medium | 125 | a retained audit record or profile whose only observation sits in a file captured after `audit_at` (state assumed, cannot be cited) |
| low | 27 | batch matching cannot distinguish two accounts, or the cited evidence shows someone else's identifiers (case_63) |

`python src/main.py --explain <case_id>` prints the full reasoning; `evaluation/dashboard.py` renders all
518 cases with search and verdict/confidence filters.

## 4. Automated tests

`python -m pytest src/tests -q` — **26 tests pass**: all six log dialects parse to identical fields, decoy
rows never cross-link, catalog aliases resolve, multilingual intent positives/negatives, historical-email
resolution, policy plans per category, sample regression (status 100%, precision 100%, recall ≥ 98%),
contract ordering, no post-`audit_at` citations, and the team-authored cases. Writing them found one
real bug: in the escaped cloud-runtime log format the first field inside `message="…"` was swallowed
(fixed; it had not affected any answer).

## 5. Team-authored evaluation cases

`python src/evaluation/custom_cases.py` builds a miniature synthetic dataset per case in a temp
directory, runs the real engine and compares against a hand-written answer. **4 / 4 pass.**

| # | Case | What it tests | Expected |
|---|---|---|---|
| C1 | `historical_email_and_replica_drift` | Request under a pre-change email (resolved through `user_audit_log`); profile deleted from the primary table but still in the failover replica of the same snapshot | INCOMPLETE: REPORT_REMAINING_RECORD account (cites the SQL snapshot) → DELETE → VERIFY_ABSENT |
| C2 | `time_travel_and_lookalike_decoy` | An export captured *after* `audit_at` shows the search entry again; a `.jr` look-alike email still has a search hit; the 404 account carries no identifier and is attributable only via its deletion batch | COMPLETE: account absent, search absent, audit record present, all citing the pre-audit file |
| C3 | `not_a_deletion_request` | "send me a copy … please don't delete or close anything" | NOT_APPLICABLE, `[]` |
| C4 | `recreation_path_and_policy_mix` | Workflow claims SUCCESS but an enabled connector repopulated search, a backup is restorable, a support conversation keeps the email, analytics keeps the user reference | INCOMPLETE with 5 findings; remediation disables the flow and blocks the restore before deleting/redacting/anonymizing; retains the security record (17 steps, exact order) |

## 6. Failures found and improvements made

Iterations on the sample set (status accuracy / step F1):

| # | Change | Status | F1 |
|---|---|---|---|
| 0 | First end-to-end engine | 81.3% | 0.807 |
| 1 | Episode scoping, line-time linking, coverage limited to profile stores | 81.3% | 0.865 |
| 2 | Intent rules: "remove", "gone"; "copy of my profile" is not an access request | 96.9% | 0.974 |
| 3 | Coverage never overrides a direct sighting (replica drift, recreated profiles) | 96.9% | 0.974 |
| 4 | Workflow-operation category signal (support copy deleted vs conversation redacted) | 100% | 0.990 |
| 5 | Slot-aware seconds-residue attribution; non-deletion requests excluded from batches | 100% | 0.992 |

Failures diagnosed along the way:

* **Intent false negatives.** Verification-style requests ("tell me whether … have already been
  removed", "remove that search result too") were classified as non-deletion; the phrase
  "remaining copy of my profile" tripped the access-request rule. Fixed the pattern set; all 10
  non-deletion test requests and all 508 deletion requests are now classified with high confidence.
* **Absence proofs overriding presence.** A later empty inventory snapshot hid a profile that a
  failover replica still held (case_05), and an empty bundle hid a profile recreated by replication
  (case_24). Absence-by-coverage is now a fallback only.
* **Wrong evidence citation.** Bundle coverage (12:00) was cited instead of the direct 404 lookup
  (11:44); the gold always prefers direct lookups. Fixed by the same rule.
* **Audit records seen only in later-captured logs.** Gold verifies the retained audit record even
  when the only log line observing it sits in a file captured after `audit_at`. Links now use the
  line's observation time; citations still use file capture time (confirmed on case_09, where gold
  cites the 08:37 inventory rather than an 08:57 log line from a file captured two days later).
* **Previous account lifecycles.** The same person's March tombstone and account were being
  re-audited in an August case (case_17). Measured over all 550 requests: every genuine link lands
  ≥ 2 days after the request; everything older is another lifecycle → 1-day episode horizon.
* **Scrubbed records with no identifiers** (404 profiles, anonymized analytics). Discovered that the
  account-deletion result mirrors `reported_status` and that each case's later worker events sit at
  fixed seconds-residues from its account event; built the assignment solver (ablation: +9.3 recall).
* **Decoy rows in screenshots.** A search console lists `g.silva76@gmail.com` and the look-alike
  `g.silva76.jr@gmail.com`; screenshots are parsed per row so each row links only its own identifiers.
* **Regex corruption.** A shell heredoc turned `\b` into a literal backspace in the screenshot parser,
  silently dropping every `user_*` reference; caught by inspecting parsed observations, fixed, and
  the validator now runs on every build.

## 7. Known risks

* Batch attribution is ambiguous when two cases in the same batch share a `reported_status` and
  every candidate record is identifier-free; the solver then picks one assignment.
* The marketing-profile screenshot (case_63) shows another person's details while the data catalog
  links `marketing_001` to the requester; we follow the catalog link.
