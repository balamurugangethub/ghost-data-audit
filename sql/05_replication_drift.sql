-- Replication drift: rows deleted from the primary but alive in a replica
SELECT o.evidence_id, o.replica_table, o.resource_id, o.exposed_fields, o.observed_at
FROM fact_observation o
WHERE o.replica_table IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM fact_observation p
                  WHERE p.evidence_id = o.evidence_id AND p.resource_id = o.resource_id AND p.replica_table IS NULL)
ORDER BY o.observed_at;
