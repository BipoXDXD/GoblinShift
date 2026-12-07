# Webhooks HMAC + Atualização da Vitrine Pós-Lançamento — Design Spec

- **Data:** 2026-12-06
- **Base:** `main` @ `477578296c250587416590b2b0200c4090be41d3`
- **Branch / PR Único:** `feat/webhooks-hmac-e-vitrine`
- **ADR Relacionado:** [ADR 076](../../adr/076-webhooks-assinados-e-egress-anti-ssrf.md)

---

## 1. Intenção e Escopo

Com o GoblinShift aberto ao público (`GS_SIGNUP_MODE=open`), usuários da API precisam receber notificações assíncronas ao término das execuções sem polling contínuo, mantendo isolamento estrito de egress, sigilo de arquivos e orçamento contínuo de memória na VPS (`2560 MiB` sem folga). Em paralelo, a vitrine em `docs/img/vitrine/` precisa refletir a interface pós-PR #621 (comparador Antes/Depois, reuso zero-copy, i18n PT-BR/EN e elevação visual).

### Escopo Fechado (Trilha A)
1. **Gestão de Webhooks via Sessão Web (`/api/v1/webhooks`):**
   - `GET /api/v1/webhooks` (`SessionPrincipal`, isento em `_TERMS_EXEMPT_ROUTES`)
   - `POST /api/v1/webhooks` (`RecentSessionPrincipal`, `201`, `Cache-Control: no-store`, `Idempotency-Key` opcional)
   - `PATCH /api/v1/webhooks/{webhook_id}` (`SessionPrincipal`)
   - `DELETE /api/v1/webhooks/{webhook_id}` (`SessionPrincipal`, soft-delete lógico, isento em `_TERMS_EXEMPT_ROUTES`)
   - `POST /api/v1/webhooks/{webhook_id}/rotate-secret` (`RecentSessionPrincipal`, `Cache-Control: no-store`)
   - `POST /api/v1/webhooks/{webhook_id}/test` (`SessionPrincipal`, `202`)
   - `GET /api/v1/webhooks/{webhook_id}/deliveries` (`SessionPrincipal`, `200`, últimas 20 entregas sem corpo bruto externo)
2. **Enfileiramento Transacional & Despacho no `gs-maintenance`:**
   - Outbox PostgreSQL (`webhook_endpoint`, `webhook_delivery`) alimentada atomicamente dentro de `apply_transition()` quando a Run alcança estado terminal (`run.succeeded` em `succeeded`/`succeeded_with_warnings`, `run.failed`, `run.canceled`).
   - Despacho no `gs-maintenance` em sub-ciclos de `2.0s` (`GS_WEBHOOK_DISPATCH_INTERVAL_S`) entre voltas de manutenção, usando `FOR UPDATE SKIP LOCKED`, backoff `[30s, 120s, 600s, 3600s]` até `5` tentativas, e retenção de `30` dias (expurgo imediato em `DELETE /me`).
3. **Política Anti-SSRF & Criptografia em Repouso:**
   - `https://` obrigatório na porta `443`, proibição de literais IP, `userinfo`, `#`, hosts internos (`.localhost`, `.local`, `.internal`, `.arpa`, sem ponto) e tamanho > 512.
   - Resolução DNS dupla (cadastro e envio), rejeição se qualquer IP não for global público (cobre RFC 1918, loopback, link-local/`169.254.169.254`, CGNAT `100.64.0.0/10`, ULA `fc00::/7`, test-nets, IPv4-mapped IPv6), **IP pinning** na conexão TCP preservando TLS `sni_hostname` + header `Host`, `follow_redirects=False`, `connect=3s` / `total=10s`, descarte após `4096` bytes de resposta.
   - `AES-256-GCM` com AAD `goblinshift:webhook:v1:{owner_id}:{endpoint_id}` sobre chave `/run/secrets/webhook_secret_key` (+ suporte opcional a `*_previous_file` para rotação).
   - Assinatura `X-GoblinShift-Signature: v1=<hmac_sha256_hex(secret, f"{ts}.{raw_body}")>`, cabeçalhos `X-GoblinShift-Delivery`, `X-GoblinShift-Event`, `X-GoblinShift-Timestamp`, payload JSON canônico sem PII nem nomes de arquivo.
4. **UI Webhooks (Mobbin-guided), Guia HMAC, i18n e Vitrine:**
   - `WebhooksSection` em `AccessPage.tsx` inspirada em:
     - [PlanetScale](https://mobbin.com/screens/5d814b49-cb72-4e3c-b000-7f1466151655?utm_source=antigravity&utm_medium=ai-assistant&utm_source_platform=mcp) (card de endpoint com badge Ativo/Pausado, URL em monospace, chips de eventos e barra de última entrega)
     - [ElevenLabs — Webhooks](https://mobbin.com/screens/f64c9504-e684-4ee5-a159-de5924c71364?utm_source=antigravity&utm_medium=ai-assistant&utm_source_platform=mcp) e [Request Log](https://mobbin.com/screens/05302bda-c556-4896-b7ee-2575685dda51?utm_source=antigravity&utm_medium=ai-assistant&utm_source_platform=mcp)
     - [Resend](https://mobbin.com/screens/f9997df3-3e6d-4e1c-aa5e-f719b5155ae4?utm_source=antigravity&utm_medium=ai-assistant&utm_source_platform=mcp) e [Vercel](https://mobbin.com/screens/c6b747bc-29d1-4b25-806d-2bd2ac71633f?utm_source=antigravity&utm_medium=ai-assistant&utm_source_platform=mcp) (tabela escaneável de entregas com badges HTTP e latência `tabular-nums`)
   - Seção **Webhooks HMAC-SHA256** em `ApiGuidePage.tsx` (PT-BR/EN com verificação Python/Node.js e janela de timestamp 5 min).
   - Paridade 100% PT-BR/EN (`web/src/text.ts` + `web/src/i18n/en.ts`), zero inline styles (CSP), `classScale.test.ts` verde, WCAG 2.2 AA claro/escuro e `360px`/`390px`.
   - Regeneração completa de `docs/img/vitrine/` (`cd web && npm run vitrine`) validada por `tests/test_vitrine_imagens.py`.

### Não-Objetivos / Fora de Escopo
- Gestão de webhooks por API Key (mantida restrita à sessão web como `/api-keys`).
- Criação de container contínuo adicional (orçamento `2560 MiB` já está no limite).
- Webhooks bidirecionais / payloads com conteúdo de arquivo ou nome original de upload.
