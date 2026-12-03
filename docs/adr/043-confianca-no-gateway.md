# ADR 043. Confiança no gateway, ACME automático e rede dedicada de ingresso

- **Estado:** aceito em 2026-12-02 (Opção B + rede `/29` `edge-ingress`, por decisão do dono do serviço; antes: proposto/aceito como certificado de origem em 2026-11-06)
- **Plano:** [3.8](../GoblinShiftPlan.md#s3-8)
- **Relacionado:** [ADR 014](014-proxy-de-borda-caddy.md) (contrato entre a borda e os projetos); [ADR 041](041-ip-do-cliente-atras-da-cloudflare.md) (IP do cliente)

## Contexto

O caminho em produção é Cloudflare → Traefik do Coolify (`coolify-proxy`) → gateway Caddy (`edge-proxy-1`) → projetos. Cada salto confia no anterior por um motivo próprio, e essa regra estava dividida entre os ADRs 014 e 041. Dois problemas práticos pediam definição definitiva no repositório:

1. O certificado que o gateway apresenta na porta 443 sem exigir arquivos manuais fora do repositório (`/data/origin-ca/*.pem`).
2. A estabilidade do IP do `coolify-proxy`: na rede compartilhada `coolify`, recriações do Traefik alteram seu IP dinâmico (`172.16.1.6` → `10.64.1.3` → `10.64.1.135`), quebrando o `allow` / `trusted_proxies` do `Caddyfile` com Cloudflare `525` (`fallback_policy reject`).

## Alternativas

| Alternativa | Prós | Contras |
|-------------|------|---------|
| **A. Certificado de origem da Cloudflare** (substituída) | Sem desafio ACME em tempo de execução | Exige provisionar e girar manualmente `/data/origin-ca/*.pem`/`.key` em `edge_caddy_data`, e bloqueava a publicação do gateway enquanto ausentes |
| **B. ACME automático (TLS-ALPN-01) + rede `/29` `edge-ingress`** (escolhida) | Usa o Caddy oficial por digest com `cert_issuer acme { disable_http_challenge }` (TLS-ALPN-01 via passthrough 443 do Traefik), sem arquivos fora do volume `edge_caddy_data`, e isola o Traefik num `/29` dedicando `10.64.250.3` exclusivamente a ele | Depende de conectividade de saída do gateway via rede `edge` (`Internal=false`) para ACME e de pré-criar a rede externa `edge-ingress` no host antes da publicação |
| **C. Encerrar o TLS no Traefik** | Um só lugar cuida dos certificados | Refaz o passthrough e o PROXY protocol v2 de que depende o IP do cliente do ADR 041 |

## Decisão

Alternativa B.

1. **TLS automático por ACME (TLS-ALPN-01):** `docker/gateway/Caddyfile` mantém `cert_issuer acme { disable_http_challenge }` e os blocos em `docker/gateway/sites/*.caddy` não declaram `tls /data/origin-ca/...`, mantendo todo o endurecimento (`header -Server`, HSTS no `www.goblinshift.dev`, remoção de `CF-Connecting-IP` ao upstream e `@cloudflare`).
2. **Estabilidade do IP do Traefik via rede dedicada `edge-ingress`:** `deploy/coolify/gateway.json` substitui a rede compartilhada `coolify` pela rede externa `edge-ingress` (`10.64.250.0/29` com `--ip-range=10.64.250.3/32`), fixando `edge-proxy-1` em `10.64.250.2` com `traefik.docker.network=edge-ingress` e reservando o único IP dinâmico da sub-rede (`10.64.250.3`) para o `coolify-proxy` conectado pelo Coolify. O `Caddyfile` restringe tanto `proxy_protocol.allow` (com `fallback_policy reject`) quanto `trusted_proxies static` a `10.64.250.3/32`.

Com isso, a confiança no gateway fica assim:

| Trecho | O que vale como prova | Onde está |
|--------|-----------------------|-----------|
| Cloudflare → gateway | Certificado TLS público via ACME (TLS-ALPN-01) | `cert_issuer acme` no `Caddyfile` e volume `edge_caddy_data` |
| Traefik → gateway | IP `10.64.250.3/32` em rede dedicada `edge-ingress`; qualquer outro é recusado | `proxy_protocol` e `trusted_proxies` no `Caddyfile` |
| Quem é o cliente | `CF-Connecting-IP`, só com um endereço e vindo das faixas da Cloudflare | `@cloudflare` em cada site ([ADR 041](041-ip-do-cliente-atras-da-cloudflare.md)) |
| Gateway → projetos | IP fixo `172.31.0.2` do gateway na rede `edge` | Contrato do [ADR 014](014-proxy-de-borda-caddy.md) |

## Publicação

O merge não publica nada automaticamente: o recurso `edge` no Coolify mantém `Auto Deploy` desligado ([ADR 041](041-ip-do-cliente-atras-da-cloudflare.md#publicação)). Na janela de publicação:

1. Criar a rede externa no host (`docker network create --subnet=10.64.250.0/29 --ip-range=10.64.250.3/32 edge-ingress`).
2. Publicar o recurso `edge` (`deploy/coolify/gateway.json`) garantindo `edge-proxy-1` conectado a `edge` (`172.31.0.2`) e `edge-ingress` (`10.64.250.2`) e `coolify-proxy` com `10.64.250.3`.
3. Validar `https://goblinshift.dev/livez`, `https://stillon.tech/`, `caddy validate`, ausência de `Server` e HSTS em `www.goblinshift.dev`.

## Compliance

- `tests/test_gateway_client_ip.py` valida ausência de `/data/origin-ca` e de `172.16.1.6`, trava `edge-ingress` (`10.64.250.2`/`10.64.250.3/32`) no `gateway.json` e no `Caddyfile`, valida `docker/gateway/` com `caddy validate` na imagem oficial do gateway sem arquivos externos e testa PROXY protocol v2 e cabeçalhos Cloudflare em Docker real.
- `tests/test_caddy_headers.py`, `tests/test_container_hardening.py` e `tests/test_compose_host_policy.py` garantem `header -Server`, HSTS e políticas de endurecimento de `deploy/coolify/gateway.json`.
