-- Where personal data survived deletion
SELECT system_id,
       operation,
       count(*)                AS findings,
       count(DISTINCT case_id) AS affected_requests
FROM fact_step
WHERE phase = 'FINDING'
GROUP BY 1, 2
ORDER BY findings DESC;
