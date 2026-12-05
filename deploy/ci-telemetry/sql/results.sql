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
SELECT w.event_id AS workflow_event_id, w.sha, w.run_id,
  TRY_CAST(w.attempt AS BIGINT) AS attempt,
  w.conclusion AS workflow_conclusion, TRY_CAST(w.duration_ms AS DOUBLE) AS workflow_duration_ms,
  j.event_id AS job_event_id, j.job_id, j.job,
  j.conclusion AS job_conclusion, TRY_CAST(j.duration_ms AS DOUBLE) AS job_duration_ms
FROM dedup AS w LEFT JOIN dedup AS j
  ON j.kind = 'ci.job' AND w.repository = j.repository
    AND w.run_id = j.run_id AND w.attempt = j.attempt AND w.sha = j.sha
WHERE w.kind = 'ci.workflow'
ORDER BY w.run_id, TRY_CAST(w.attempt AS BIGINT), TRY_CAST(j.job_id AS BIGINT)
