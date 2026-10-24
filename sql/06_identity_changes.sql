-- Requests made with an identifier the user no longer has
SELECT h.field_name,
       count(*) AS requests_using_old_identifier
FROM fact_request r
JOIN dim_identity_history h ON lower(h.old_value) = lower(r.email)
GROUP BY 1;
