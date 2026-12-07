-- Causa: fila de webhooks atrasada ou despacho falhando na manutenção (design 2026-12-07, 3.1-3.2).
-- Cada volta da manutenção conta entregas vencidas há mais de 5 min (`maintenance.webhooks_overdue`)
-- e falhas do sub-tick de despacho (`maintenance.webhooks_dispatch_failed`). Uma volta isolada pode
-- se resolver na seguinte; dispara com três voltas ou mais no período.
SELECT count(*) AS cycles
FROM "${stream}"
WHERE main = 'true'
  AND operation_name = 'maintenance.cycle'
  AND (
    TRY_CAST(maintenance_webhooks_overdue AS BIGINT) > 0
    OR TRY_CAST(maintenance_webhooks_dispatch_failed AS BIGINT) > 0
  )
HAVING count(*) >= 3
