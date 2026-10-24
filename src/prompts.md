# Prompts

The agent sends exactly two kinds of prompts to a model. Both live in `ghost/llm.py`
(`VISION_PROMPT`, `INTENT_PROMPT`); this file mirrors them with the reasoning behind each choice.

## 1. Screenshot transcription (multimodal)

Sent with each PNG under `dataset/evidence/images/`.

```text
This is a screenshot of an internal Northstar Shop business tool. Transcribe the visible facts as plain
text lines, copying every value exactly (identifiers such as user_*, account_*, support_*, export_*,
backup_*, data_flow_*, search_*, analytics_*, marketing_*, audit_record_*, names, emails, phones,
statuses, timestamps). Format:
page: <breadcrumb / page title / header facts>
subject: <identifiers of the single customer or record the whole page is about; omit this line if the
page lists many unrelated customers>
then ONE line per table row or detail panel, cells separated by " | ", with the row's own identifier
first. Merge a selected row's detail panel into that row's line. Prefix timeline lines with
"activity |" and history lines with "history |". Do not interpret, summarize or add facts.
```

Why this shape:
* **Transcribe, don't judge.** The model never decides whether data is deleted; it only turns pixels
  into text. All verdicts come from the deterministic engine, so a model mistake cannot silently
  become a wrong audit answer.
* **One row per line.** Screenshots list several customers. Row-level lines let the parser link each
  record only to the identifiers on its own row, which defeats look-alike decoys
  (`g.silva76@gmail.com` vs `g.silva76.jr@gmail.com`).
* **`subject:` line.** Detail pages describe one customer; rows without identifiers (a support ticket
  in the customer's panel) inherit the subject's identifiers.
* **Activity / history prefixes.** Timelines mention resources in passing; the parser ignores them
  so "support_9538 created" is not mistaken for a current-state observation.

Safety net: each live transcription is parsed and compared with the reviewed transcription in
`cache/vision_cache.json`; it is used only if both yield identical records, identifiers and states
(`evaluation/vision_crosscheck.json` records the outcome).

## 2. Request intent (batched)

Sent with up to 60 distinct request texts per call (`config.json → model.intent_batch_size`), JSON
output requested.

```text
Each numbered item is a message a customer sent to an online shop. For each, decide whether the
customer is asking for their account or personal data to be deleted, erased or closed (including asking
to confirm/verify that a deletion happened or to finish one). Access, export, correction, marketing
opt-out, login help, or an explicit "do not delete" are NOT deletion. Reply with a JSON array of
objects {"id": <number>, "deletion": true|false} covering every item.
```

Why this shape:
* **Batching.** 398 distinct texts fit in 7 calls, inside free-tier daily caps, instead of 550 calls.
* **Verification requests count as deletion.** "Tell me whether my data has already been removed" is
  a deletion audit request; the samples treat it that way.
* **Explicit negatives.** The hard cases are messages that mention deletion while refusing it.
* **Rules decide, the model breaks ties.** The multilingual rules in `ghost/intent.py` are
  authoritative when confident; the model vote is used only for low-confidence texts, and every
  disagreement is written to `evaluation/intent_crosscheck.json` (final run: 0 / 398).
