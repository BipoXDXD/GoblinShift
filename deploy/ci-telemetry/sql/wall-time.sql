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
-- Wall time visível da tentativa, nunca soma de jobs ou caminho crítico.
SELECT event_id, sha, run_id, TRY_CAST(attempt AS BIGINT) AS attempt, conclusion,
  TRY_CAST(started_ns AS BIGINT) AS started_ns, TRY_CAST(ended_ns AS BIGINT) AS ended_ns,
  TRY_CAST(duration_ms AS DOUBLE) AS visible_wall_ms
FROM dedup WHERE kind = 'ci.workflow'
ORDER BY run_id, TRY_CAST(attempt AS BIGINT)
