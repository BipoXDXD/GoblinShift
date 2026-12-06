-- Causa: limite por cliente do Nginx (429 do limit_req) recusando vários clientes ao mesmo
-- tempo (docs/adr/051-recusas-da-borda-no-openobserve.md). Um cliente só abusando não dispara:
-- exige pelo menos 5 clientes distintos em 3 ou mais minutos dos últimos 10 min. Se disparar,
-- confira primeiro se os clientes são faixas da Cloudflare (lista desatualizada no gateway) antes
-- de afrouxar as zonas do Nginx.
SELECT count(*) AS minutes
FROM (
  SELECT
    TRY_CAST(_timestamp / 60000000 AS BIGINT) AS bucket,
    count(DISTINCT client) AS clients
  FROM "${stream}"
  WHERE TRY_CAST(status AS BIGINT) = 429
    AND COALESCE(client, '') <> ''
    AND _timestamp >= (to_unixtime(now()) - 600) * 1000000
  GROUP BY TRY_CAST(_timestamp / 60000000 AS BIGINT)
  HAVING count(DISTINCT client) >= 5
) AS busy_minutes
HAVING count(*) >= 3
