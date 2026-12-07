-- Causa: entregas de webhook bloqueadas pelo filtro anti-SSRF (design 2026-12-07, 3.2).
-- Lê o evento amplo `webhook.delivery` emitido pelo WebhookDispatcher. Dispara com 3 ou mais
-- bloqueios `ssrf_blocked` em 15 min (possível abuso ou destino resolvendo para IP interno).
SELECT count(*) AS blocked
FROM "${stream}"
WHERE main = 'true'
  AND operation_name = 'webhook.delivery'
  AND webhook_error_code = 'ssrf_blocked'
HAVING count(*) >= 3
