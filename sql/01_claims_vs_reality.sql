-- Workflow claims vs audited reality
SELECT r.reported_status                                        AS workflow_claimed,
       count(*)                                                 AS requests,
       count(*) FILTER (WHERE v.deletion_status = 'COMPLETE')   AS truly_complete,
       count(*) FILTER (WHERE v.deletion_status = 'INCOMPLETE') AS data_remains,
       round(100.0 * count(*) FILTER (WHERE v.deletion_status = 'INCOMPLETE') / count(*), 1) AS pct_wrong_if_trusted
FROM fact_request r JOIN fact_verdict v USING (case_id)
WHERE v.deletion_status <> 'NOT_APPLICABLE'
GROUP BY 1 ORDER BY 1;
