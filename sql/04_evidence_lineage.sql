-- Evidence lineage: which file types prove the verdicts
SELECT f.file_type,
       count(DISTINCT f.evidence_id)                         AS files,
       count(*) FILTER (WHERE s.phase = 'FINDING')           AS findings_cited,
       count(*) FILTER (WHERE s.phase = 'VERIFICATION')      AS verifications_cited
FROM fact_step s JOIN dim_evidence_file f USING (evidence_id)
GROUP BY 1 ORDER BY findings_cited + verifications_cited DESC;
