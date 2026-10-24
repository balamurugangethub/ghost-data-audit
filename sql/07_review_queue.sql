-- Human review queue: low-confidence verdicts and why
SELECT v.case_id, v.deletion_status, v.notes[1] AS first_reason
FROM fact_verdict v
WHERE v.confidence = 'low'
ORDER BY v.case_id
LIMIT 10;
