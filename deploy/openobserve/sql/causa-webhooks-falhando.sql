-- Causa: entregas de webhook falhando em definitivo (design 2026-12-07, 3.2).
-- Lê o evento amplo `webhook.delivery` emitido pelo WebhookDispatcher. Exclui `ssrf_blocked`, que
-- tem alerta próprio (`gs-causa-webhooks-ssrf-bloqueado`). Dispara com 5 ou mais falhas em 15 min.
SELECT count(*) AS deliveries
FROM "${stream}"
WHERE main = 'true'
  AND operation_name = 'webhook.delivery'
  AND webhook_outcome = 'failed'
  AND COALESCE(webhook_error_code, '') <> 'ssrf_blocked'
HAVING count(*) >= 5
