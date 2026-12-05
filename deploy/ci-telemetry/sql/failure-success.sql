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
-- Somente transições entre tentativas consecutivas observadas; não prova flakiness.
SELECT previous.run_id, previous.sha,
  TRY_CAST(previous.attempt AS BIGINT) AS failed_attempt,
  TRY_CAST(following.attempt AS BIGINT) AS successful_attempt,
  previous.event_id AS failed_event_id, following.event_id AS successful_event_id
FROM dedup AS previous JOIN dedup AS following
  ON previous.repository = following.repository AND previous.run_id = following.run_id
    AND previous.sha = following.sha
    AND TRY_CAST(following.attempt AS BIGINT) = TRY_CAST(previous.attempt AS BIGINT) + 1
WHERE previous.kind = 'ci.workflow' AND following.kind = 'ci.workflow'
  AND previous.conclusion = 'failure' AND following.conclusion = 'success'
ORDER BY previous.run_id, TRY_CAST(previous.attempt AS BIGINT)
