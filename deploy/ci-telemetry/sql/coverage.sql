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
-- Correlacionar com scan/candidatos/outbox/quarentena e IDs entregues no estado local.
-- ACK local com ID ausente aqui é discrepância, não persistência confirmada.
SELECT COUNT(*) AS observed_events,
  COUNT(CASE WHEN kind = 'ci.workflow' THEN 1 END) AS observed_workflows,
  COUNT(CASE WHEN kind = 'ci.job' THEN 1 END) AS observed_jobs,
  CASE WHEN COUNT(CASE WHEN kind = 'ci.workflow' THEN 1 END) = 0 THEN CAST(NULL AS DOUBLE)
    ELSE CAST(COUNT(CASE WHEN kind = 'ci.workflow' AND conclusion = 'success' THEN 1 END) AS DOUBLE)
      / COUNT(CASE WHEN kind = 'ci.workflow' THEN 1 END) END AS observed_success_fraction,
  'unknown_without_source_reconciliation' AS coverage_state
FROM dedup
