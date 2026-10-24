-- Recreation paths: deletions undone by active connectors or restores
SELECT a.resource_id                                         AS process,
       regexp_extract(a.details, '(search_\d+)')             AS recreated_record,
       a.event_time,
       s.case_id,
       v.deletion_status
FROM fact_activity a
LEFT JOIN fact_step s ON s.resource_id = a.resource_id AND s.phase = 'FINDING'
LEFT JOIN fact_verdict v USING (case_id)
WHERE a.details LIKE '%repopulated downstream resource%'
ORDER BY a.event_time DESC;
