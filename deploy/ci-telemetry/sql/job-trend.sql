-- Logs CI; janela explícita de no máximo30dias na API de busca.
-- Substituir ${stream} por identificador validado e ${sha} por SHA completo ou vazio.
-- Deduplicação precede contagem/join. Não demonstra completude da coleta.
WITH ranked AS (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY event_id ORDER BY _timestamp DESC) AS delivery_copy
  FROM "${stream}"
  WHERE service_name = 'goblinshift-ci'
    AND repository = 'BipoXDXD/GoblinShift'
    AND workflow = 'ci'
    AND TRY_CAST(main AS BOOLEAN) = true
    AND ('${sha}' = '' OR sha = '${sha}')
), dedup AS (
  SELECT * FROM ranked WHERE delivery_copy = 1
)
SELECT histogram(_timestamp, '1 day') AS day_utc, sha, job, conclusion,
  CASE WHEN job = 'other' THEN TRY_CAST(job_id AS BIGINT) ELSE CAST(NULL AS BIGINT) END AS other_job_id,
  COUNT(*) AS n, COUNT(*) - COUNT(TRY_CAST(duration_ms AS DOUBLE)) AS duration_missing,
  CASE WHEN job = 'other' THEN CAST(NULL AS DOUBLE)
    ELSE approx_percentile_cont(TRY_CAST(duration_ms AS DOUBLE), 0.50) END AS p50_ms,
  CASE WHEN job = 'other' THEN CAST(NULL AS DOUBLE)
    ELSE approx_percentile_cont(TRY_CAST(duration_ms AS DOUBLE), 0.90) END AS p90_ms
FROM dedup WHERE kind = 'ci.job' AND TRY_CAST(attempt AS BIGINT) = 1
GROUP BY day_utc, sha, job, conclusion, other_job_id
ORDER BY sha, job, other_job_id
