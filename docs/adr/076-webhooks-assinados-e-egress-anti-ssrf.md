# ADR 076. Webhooks assinados com HMAC-SHA256 e egress anti-SSRF

- **Estado:** aceito (2026-12-06, plano `docs/superpowers/plans/2026-12-06-webhooks-hmac-e-vitrine.md`)
- **Plano:** [1.6](../GoblinShiftPlan.md#s1-6) (contrato da API), [3.4](../GoblinShiftPlan.md#s3-4) (worker e manutenção) e [3.6](../GoblinShiftPlan.md#s3-6) (segredos e isolamento)
- **Relacionado:** [ADR 002](002-postgres-como-unica-infra-de-estado.md), [ADR 012](012-limites-do-servico-aberto.md), [ADR 013](013-alertas-e-telemetria.md), [ADR 029](029-aceite-versionado-dos-termos.md), [ADR 055](055-papeis-do-banco-com-menor-privilegio.md), [ADR 074](074-forma-das-rotas-de-acao.md)

## Contexto

Com o cadastro público ativado (`GS_SIGNUP_MODE=open`), usuários da API pública precisam de notificação assíncrona confiável ao término das execuções (`run.succeeded`, `run.failed`, `run.canceled`), sem recorrer a polling constante. Ao mesmo tempo:

1. O orçamento contínuo de memória na VPS (`tests/test_coolify_resource_limits.py`) está 100% comprometido em `2560 MiB` (`0 MiB` de folga), impedindo criar um novo contêiner contínuo de despacho.
2. Permitir que usuários cadastrem URLs externas para chamadas de saída abre vetor clássico de SSRF contra a rede Docker interna (`172.30.0.0/24`), rede `edge` (`172.31.0.0/24`), loopback ou metadados em nuvem (`169.254.169.254`), além de DNS rebinding e vazamento de dados de execução.
3. Diferente das chaves de API (verificadas por hash irreversível), o segredo de assinatura de cada endpoint de webhook precisa ser recuperado no momento do envio para computar o HMAC-SHA256.

## Decisão

- **Outbox em PostgreSQL + despacho dentro do `gs-maintenance`:** enfileirar `webhook_delivery` dentro da mesma transação terminal de `apply_transition()` em `src/goblinshift/runs/store.py` (via hook injetado por entrypoint, mantendo `goblinshift.runs` desacoplado de `goblinshift.webhooks`). O processo `gs-maintenance` executa sub-ciclos curtos (`GS_WEBHOOK_DISPATCH_INTERVAL_S=2.0`, orçamento de lote limitado por tick) entre as voltas de 30 s, usando `FOR UPDATE SKIP LOCKED` e respeitando `stop_grace_period: 30s`.
- **Anti-SSRF estrito com IP pinning e preservação de SNI:**
  - Somente `https://` na porta `443`, sem credenciais (`userinfo`), sem fragmento, comprimento máximo `512` caracteres e sem literais IP ou sufixos internos (`.localhost`, `.local`, `.internal`, `.arpa`, host sem ponto).
  - Resolução DNS no cadastro **e** imediatamente antes de cada tentativa de entrega; normalização de IPv4-mapped IPv6 e rejeição se **qualquer** IP retornado não for estritamente público global (bloqueia privado, loopback, link-local/metadata, multicast, reservado, não especificado, CGNAT `100.64.0.0/10`, benchmark `198.18.0.0/15`, documentação e ULA).
  - Conexão TCP **pinada no IP validado** com preservação de TLS `sni_hostname` e cabeçalho `Host`, mitigando DNS rebinding TOCTOU.
  - `follow_redirects=False` (qualquer `3xx` falha imediatamente como `redirect_blocked`), `Accept-Encoding: identity`, `connect=3s` / `total=10s`, leitura máxima de `4096` bytes com descarte integral do corpo (zero persistência/exposição de resposta externa).
- **Criptografia de segredo em repouso + HMAC-SHA256 com timestamp:**
  - Segredos `whsec_*` criptografados com `AES-256-GCM` (`cryptography`) usando AAD `goblinshift:webhook:v1:{owner_id}:{endpoint_id}` e chave mestre montada via `/run/secrets/webhook_secret_key` (`GS_WEBHOOK_SECRET_KEY_FILE`, mais rotação sem queda via `GS_WEBHOOK_SECRET_KEY_PREVIOUS_FILE`).
  - Assinatura enviada em `X-GoblinShift-Signature: v1=<hex>` sobre `<unix_timestamp>.<raw_json_body>` com cabeçalhos `X-GoblinShift-Delivery`, `X-GoblinShift-Event` e `X-GoblinShift-Timestamp`. Payload canônico contém apenas metadados e contagens (`run_id`, `recipe_id`, `recipe_version`, `status`, `output_count`, `rejected_count`), sem PII nem nomes de arquivos.
- **Gestão somente via sessão web e menor privilégio no banco:**
  - Criação e rotação de segredo exigem `RecentSessionPrincipal` (≤ 10 min) e devolvem `signing_secret` uma única vez com `Cache-Control: no-store`. Listagem, edição, exclusão lógica (`deleted_at`), teste e histórico de entregas usam `SessionPrincipal`.
  - `GET /api/v1/webhooks` e `DELETE /api/v1/webhooks/{webhook_id}` entram em `_TERMS_EXEMPT_ROUTES` (ADR 029).
  - `gs_app` não possui `DELETE` em `webhook_endpoint` nem `webhook_delivery` (ADR 055); apenas `gs_maintenance` expurga linhas após 30 dias ou imediatamente em `DELETE /me`.

## Consequências

- Zero consumo adicional de contêineres dentro do teto de `2560 MiB`.
- `gs-maintenance` mantém seu acesso padrão de rede para entregas HTTPS externas validadas, enquanto o executor gVisor permanece em `--network=none`.
- Deploy em produção exige o arquivo `/srv/goblinshift/secrets/webhook_secret_key` provisionado antes da inicialização dos serviços `api` e `maintenance`.
