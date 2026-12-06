# Fechamento das issues #442, #564 e #366 para abertura pública — Design Spec

- **Data:** 2026-12-05
- **Base:** `main` @ `9acb3171a54f97f21b1021ab82873d610d30c8a6`
- **Branch de trabalho (PR A):** `feat/fechamento-issues-pre-abertura`
- **Branch de cutover (PR B):** `feat/db-roles-runtime-366` (apenas após PR A publicado e confirmação explícita do dono na VPS)
- **Abordagem aprovada:** Abordagem 1 (Fechar as 3 issues abertas `#442`, `#564` e `#366`)

---

## 1. Intenção e Porquê

Fechar todas as pendências técnicas, documentais e jurídicas das três issues guarda-chuva abertas no repositório (`#442`, `#564` e `#366`) sobre a `main` (`9acb3171`), garantindo coerência integral entre o código em execução, os textos legais aceitos pelos usuários, a especificação OpenAPI, os privilégios de banco em runtime e os roteiros operacionais — destravando a abertura pública do GoblinShift.

## 2. Estado Levantado na `main` (`9acb3171`) e na VPS

- **`#564` (Paridade v2 e plataforma):** 100% do código de produto (5 receitas v2 e melhorias de plataforma/50 MiB/avisos/retencão visível/acessibilidade) já está integrado na `main`. Resta apenas atualizar os textos jurídicos para `v6`.
- **`#442` (Testes, privacidade, docs e interface web):** 28 dos 35 itens do corpo e 1 dos 2 comentários já estão resolvidos na `main` (falta apenas marcar os checkboxes na issue após o fechamento). Restam 6 frentes efetivamente pendentes:
  1. **Privacidade em código:** exclusão pelo titular (`delete_run_outputs` / `request_deletion`) ainda não apaga nomes/parâmetros/detalhes imediatamente; falta teto absoluto `UPLOAD_MAX_LIFETIME = 30 dias` para uploads reutilizados; falta purga automática de contas `awaiting_approval` antigas (`PENDING_RETENTION = 90 dias`).
  2. **Banco (`PUBLIC`, grants mínimos e `max_connections`):** `deploy/db-roles.sql` não revoga `CONNECT, TEMPORARY ON DATABASE ... FROM PUBLIC` e ainda concede `DELETE` para `gs_app` nas 17 tabelas onde a API/worker nunca apagam linhas; `compose.yaml` e `deploy/coolify/infra.json` dependem do default implícito `100` sem declarar `-c max_connections=100` (e `infra.json` precisa repassar `"$@"` no `entrypoint`).
  3. **Runbook de restauração em produção:** `docs/runbooks/restauracao.md` não existe (`rollback.md:29` aponta ausência) e falta validação automática dos comandos `gs-admin` citados em `docs/runbooks/*.md` e `README.md`.
  4. **Front (F5 + F2):** `web/src/workbench/Workbench.tsx:487` usa apenas `mutation.isPending` sem anunciar `mutation.isPaused` (offline); `web/src/workbench/draft.ts` e o fluxo de restauração pós-401 via `sessionStorage` ainda não existem.
  5. **CI — Spectral OWASP:** `.github/workflows/ci.yml` (`contract`) valida apenas `oasdiff` e não executa `@stoplight/spectral-owasp-ruleset` sobre `web/openapi/openapi.json`.
  6. **Textos jurídicos `v6`:** `docs/legal/aviso-de-privacidade.md`, `docs/legal/termos-de-uso.md` e `CURRENT_TERMS_VERSION` estão na `v5`, defasados em relação a limites ajustáveis por conta, reservas (`90d`), chaves inativas (`30d`), contas pendentes (`90d`), teto absoluto de upload (`30d`), os 17 `AuditEventType`, `GET /me/export`, armazenamento no navegador (`gs-theme`, `gs-notice-dismissed`, `gs-run-alerts`, `gs-share`, `gs-rascunho:*`) e telemetria pós-restauração.
- **`#366` (Infra, deploy e segurança — ADR 055):** `gs_runtime`, `gs_app` e `gs_maintenance` já existem no PostgreSQL da VPS (`rolsuper=f`), porém sem senha (`has_pwd=f`), faltam `/srv/goblinshift/secrets/db_password_app` e `db_password_maintenance`, e `deploy/coolify/app.json` ainda conecta `api`, `worker` e `maintenance` como superusuário `goblinshift`.

## 3. Objetivos, Não-Objetivos e Anti-Objetivos

### Objetivos
- Entregar em 2 PRs (`PR A` e `PR B`) todo o código, testes, workflows, runbooks, textos jurídicos `v6` e troca de papéis de banco necessários para encerrar `#564`, `#442` e `#366`.
- Executar as 5 frentes independentes da Onda 1 em paralelo (`Hydrogen High` via `/swarm`), sem conflito de arquivos.
- Garantir cobertura por testes estáticos, unitários, integração Postgres (Testcontainers) e E2E Playwright/axe, com `0` skips.

### Não-Objetivos (Fora do Escopo da Abordagem 1)
- Implementação do **ADR 050** (testes de compliance das sondas / retry no receptor de release) e do **ADR 051** (recusas `429` do Nginx via syslog UDP ao Collector e 2 alertas no OpenObserve).
- Reprovisionamento dos 10 alertas já presentes no catálogo do repositório e ausentes no OpenObserve da VPS (`openobserve provision`).
- Adição de rotação `logging` no `deploy/coolify/gateway.json`.
- Substituição de `"CNPJ em registro"` nos textos legais e remoção manual das 4 env vars legadas na UI do Coolify (`urt1che4zqbj4i6r9ccngexz`).
- Alteração de `GS_SIGNUP_MODE=closed` para `open` em produção.

### Anti-Objetivos
- Publicar a troca de papéis em `deploy/coolify/app.json` (PR B) antes de `/srv/goblinshift/secrets/db_password_app` e `db_password_maintenance` existirem na VPS com permissões corretas e senhas definidas no Postgres.
- Permitir que dois workers em paralelo editem o mesmo arquivo ou operem `.git` concorrentemente (worktrees/commits concorrentes).
- Silenciar regras do Spectral sem justificativa registrada, usar `skip` em testes, usar `--no-verify` ou expor segredos/valores em logs ou commits.

## 4. Abordagens Consideradas e Escolha

| Abordagem | Escopo | Trade-offs | Decisão |
|---|---|---|---|
| **Abordagem 1 (Escolhida)** | Fechar integralmente `#442`, `#564` e `#366` (Onda 1 paralela + `v6` + cutover ADR 055 em PR B) | Entrega mais enxuta e focada nas 3 issues abertas; deixa ADRs propostos 050/051 e reprovisionamento dos 10 alertas para etapa dedicada | **Aprovada pelo dono** |
| **Abordagem 2** | Abordagem 1 + ADR 051 (C1) + ADR 050 (A) + rotação `gateway.json` + reprovisionamento dos 10 alertas | Elimina todos os pontos cegos operacionais pré-tráfego no mesmo pacote, porém aumenta superfície de risco e tempo de coordenação | Descartada |
| **Abordagem 3** | Abordagem 2 + virada de `GS_SIGNUP_MODE=open` | Depende de itens externos do dono (CNPJ, validação de e-mails Zoho, DPAs) que travariam a entrega técnica | Descartada |

## 5. Decisões Fechadas pelo Dono

1. **Spectral OWASP (Subtask 5):** rodar no job `contract` de `.github/workflows/ci.yml` com `--fail-severity=error`, usando pacote e lockfile dedicados em `tools/spectral/` (versões fixadas, `npm ci --ignore-scripts`) e apenas exceções comprovadamente inaplicáveis justificadas em `tools/spectral/.spectral.yaml`.
2. **Termos e Aviso `v6` (Subtask 6):**
   - Publicar `v6` diretamente junto com o PR A, sem espera de 15 dias (visto que `GS_SIGNUP_MODE=closed` e apenas contas do dono existem).
   - Manter `"Return to Monkey Corporation (CNPJ em registro), de Curitiba (PR)"` como controlador.
   - Registrar `gs-rascunho:*` (`sessionStorage`, 30 min, lido uma vez) no §9 do Aviso ao lado de `gs-theme`, `gs-notice-dismissed`, `gs-run-alerts`, `gs-share` (Cache Storage, 1h) e notificação de término.
   - Cobrir integralmente os 17 `AuditEventType`, reservas de capacidade (`90d`), chaves inativas (`30d`), contas pendentes (`90d`), teto absoluto de upload reutilizado (`30d`), limites ajustáveis por administrador, exportação em JSON (`GET /me/export`), recurso contra bloqueio (`contato@`) vs eliminação (`privacidade@`), e dados restaurados via telemetria.
3. **Privacidade em código (Subtask 1):** aplicar D2a (anulação imediata de nomes/parâmetros/detalhes na exclusão), D3a (`UPLOAD_MAX_LIFETIME = 30 dias`), D5a (`PENDING_RETENTION = 90 dias` automático para contas `awaiting_approval` sem ação humana).
4. **Banco e restauração (Subtasks 2 e 3):** `REVOKE CONNECT, TEMPORARY ON DATABASE ... FROM PUBLIC`, `DELETE` restrito para `gs_app` apenas às 5 tabelas reais (`login_state`, `transfer_slot`, `preset`, `stored_object`, `file_removal`), `-c max_connections=100` explícito em `compose.yaml` e `deploy/coolify/infra.json`, e D7a no runbook de restauração (`docs/runbooks/restauracao.md`).

## 6. Arquitetura das Entregas e Regras de Orquestração

- **PR A (`feat/fechamento-issues-pre-abertura`):**
  - **Onda 1 (paralela, zero sobreposição de arquivos):** Subtasks 1 (Privacidade), 2 (Banco/`PUBLIC`/`max_connections`), 3 (Runbook restauração), 4 (Front F5+F2) e 5 (CI Spectral OWASP).
  - **Onda 2 (sequencial após Tasks 1 e 4):** Subtask 6 (`Termos & Aviso v6` + testes de amarração), seguida de revisão independente, validação local completa sem `skip`, push, CI verde e merge/deploy via Coolify.
- **PR B (`feat/db-roles-runtime-366`):**
  - Executado somente após PR A publicado na VPS **e** confirmação explícita do dono para o provisionamento na VPS fora da janela de backup (`00:00–01:00 BRT`).
  - Passos assistidos na VPS (sem exibir valores de segredos): criação de `/srv/goblinshift/secrets/db_password_app` e `db_password_maintenance` (`0644`), reaplicação idempotente de `deploy/db-roles.sql`, definição das senhas via `\password`, e conferência em `pg_authid`.
  - PR alterando `deploy/coolify/app.json` (`gs_app` em `api`/`worker`, `gs_maintenance` em `maintenance`, `goblinshift` mantido no `migrate`), `docs/adr/055-papeis-do-banco-com-menor-privilegio.md` e testes de contrato/deploy; gate completo, deploy, conferência de saúde em produção e fechamento formal de `#564`, `#442` e `#366`.
- **Coordenação (`/swarm` + `/dispatching-parallel-agents`):**
  - Orquestrador: `Neon High` (`gemini-4-neon-high`); executores: `Hydrogen High` (`gemini-4-hydrogen-high`) com `workspace: "inherit"` na pasta raiz `/Users/01bipo/Documents/Projetos/Python/GoblinShift`.
  - Limite de 4 workers simultâneos; no Mac de 16 GB RAM, executar no máximo **1 comando pesado por vez** (Docker/Testcontainers/Playwright) por coordenação explícita com o orquestrador.
  - Nenhum worker executa `git commit`, `git checkout` ou edita arquivo fora do seu bloco de propriedade; o orquestrador confere o `git diff` e realiza commits atômicos por subtask via `git add <arquivos>`.
