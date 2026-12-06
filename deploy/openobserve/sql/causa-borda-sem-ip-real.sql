-- Causa: recusas da borda (429 do limit_req) chegando com IP privado ou da Cloudflare
-- (docs/adr/051-recusas-da-borda-no-openobserve.md). Indica colapso da chave do limite: o real_ip
-- do Nginx deixou de confiar no proxy (IP privado) ou o gateway deixou de trocar o IP da
-- Cloudflare pelo CF-Connecting-IP (faixa da Cloudflare).
SELECT count(*) AS refusals
FROM "${stream}"
WHERE TRY_CAST(status AS BIGINT) = 429
  AND _timestamp >= (to_unixtime(now()) - 600) * 1000000
  AND (
    ${client_ranges}
  )
HAVING count(*) > 0
