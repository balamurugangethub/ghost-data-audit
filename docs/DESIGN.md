# Design Notes

How the agent decides, and why each rule exists. Every rule below was derived from the
participant data and checked against the public samples (see `evaluation/evaluation_report.md`).

## 1. Principles

1. **Claims are not proof.** `reported_status` and every `reported_result` in `system_activity.csv` are
   ignored as evidence of state. Only observations (rows, lookups, scans, screenshots) set state.
2. **Point in time.** State is the latest observation from evidence *captured* at or before
   `audit_at` (file `captured_at`, activity `event_time`). A later file can never change an answer —
   confirmed by sample case_09, whose gold cites an 08:37 snapshot rather than an 08:57 log line
   inside a file captured two days later.
3. **Exact identity.** Records link to a person only through exact identifiers (any current or
   historical email / phone / email hash, or `user_id`), case-insensitive. Names are never used to
   link: they collide and decoys reuse them.
4. **Deterministic core, model at the edges.** The model reads pixels and double-checks intent; it
   never produces a verdict. Same input → byte-identical `output.csv`.

## 2. Evidence model

Every artifact becomes `Obs(eid, captured, observed, system, resource, exists, pii, ref, keys,
status, category, replica)`:

| Source | Parsing |
|---|---|
| SQL snapshots | executed in in-memory SQLite; primary and replica tables kept separate; `snapshot_scope` tells which systems an inventory fully covers |
| JSON exports / bundles / records | per collection; 404 lookups become `exists=False` |
| Logs (8 dialects) | one tolerant key=value parser (bracket, pipe, syslog, JSON, escaped cloud-runtime, plain); `*_started` and `*_completed` lines joined by trace id so the lookup key links the result |
| Handover text | `time | system | resource | type | result | subject` rows |
| PDFs | text via pypdf; one subject per document |
| Screenshots | model transcription, parsed per row |
| Activity | checks ("connector remains enabled", "archive can still be restored") and repopulation events are observations; catalog links supply identity links and display-label aliases |

## 3. Discovery rules

* **Resource chains:** a search document whose `source_resource_id` is the person's account is theirs.
* **Episode horizon (1 day):** across all 550 requests, every genuine link is observed ≥ 2 days after
  the request; older links belong to the same person's earlier account lifecycle (e.g. a March
  tombstone for someone audited in August) and are ignored.
* **Deletion-batch attribution.** Scrubbed records carry no identifier. Two regularities recover them:
  1. the account-deletion event's result mirrors the case's `reported_status`
     (COMPLETE→SUCCESS, NOT_STARTED→FAILED, PARTIALLY_COMPLETE→PARTIAL);
  2. each case's later worker events sit at fixed second-residues from its account event
     (policy actions at the :31/:38/:45/:52 slots ≡ 40–41 / 10 / 39–40 / 9 s; follow-ups ≡ 51–52 / 21–22 s).
  An exhaustive matcher over requests sharing a report time assigns accounts; residues then assign
  keyless policy/follow-up events. Ties are flagged low-confidence instead of hidden.
* **One retained audit record per case,** the one corroborated by the most evidence items.

## 4. State rules

* A row in **any replica** of a snapshot means the copy still exists (replication drift).
* An empty **profile-store snapshot** proves an account absent only if nothing observed it directly.
* A retained record seen only in later-captured evidence is verified as present but cannot be cited;
  same for a batch-identified account with no observation (verified absent).

## 5. Policy (from `deletion_rules.csv`)

| Category | Required | Compliant when |
|---|---|---|
| profile, search entry, cache, export, marketing, secondary identifier, attachment owned only by the subject | DELETE | absent |
| support conversation, email delivery log, account tombstone | REDACT | no name / email / phone / hash (a `user_id` reference may stay) |
| analytics profile, telemetry | ANONYMIZE | no direct identifier **and** no `user_id` |
| security audit log, legal hold | RETAIN | present |
| backup archive | RETAIN + block | restore not allowed |
| data flow | — | disabled |

Category comes from the evidence first (attachment scans, contact lookups keyed by hash, tombstone
collections) and then from the operation the deletion workflow attempted on that record (an attempted
DELETE on a support record means an attachment, an attempted REDACT means a conversation). The
*result* of the attempt is a claim; the *operation* reveals the policy branch.

## 6. Planning

Findings → remediation → verification; within a phase by the operation table order, then
`system_id`, then `resource_id`. Remediation therefore disables flows and blocks restores before any
record is deleted, redacted or anonymized, so nothing can be recreated mid-cleanup. COMPLETE cases
cite the observation proving each state; INCOMPLETE remediation and verification steps cite nothing.

## 7. Known limits

* Ambiguous batch matches (same status, no distinguishing residue) — 27 cases flagged low-confidence.
* Three sample gold resources exist in no participant file; they are not guessed.
* One screenshot (marketing profile) shows another person's details while the data catalog links the
  record to the requester; the catalog link is followed and the case is flagged.
