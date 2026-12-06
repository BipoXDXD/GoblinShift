# Lançamento Público + Salto de Produto e UI/UX — Design Spec

- **Data:** 2026-12-06
- **Base:** `main` @ `37292effd9179d6ff5da491bc073d6f4a0d1efc3`
- **PR 1 (Infra, Borda e Observabilidade):** `feat/pr1-borda-observabilidade-adr050-051`
- **PR 2 (Produto, Plataforma, i18n, Comparador e Elevação Visual):** `feat/pr2-produto-cli-i18n-ux` (ramificada após o merge do PR 1)
- **Marco final de lançamento:** Abertura pública em produção (`GS_SIGNUP_MODE=open` no Coolify + remoção de variáveis legadas não usadas na UI do Coolify), após validação de PR 1 e PR 2 em produção.

---

## 1. Intenção e Decisões Fechadas (`/grill-me` Rodadas 1 e 2)

1. **Onda combinada de Lançamento Público + Produto/UX em 2 PRs coordenados:**
   - **PR 1** resolve a resiliência de borda e observabilidade pendente ([ADR 050](../../adr/050-sondas-de-saude-sob-o-teto-de-concorrencia.md) e [ADR 051](../../adr/051-recusas-da-borda-no-openobserve.md)) e provisiona o catálogo completo de alertas no OpenObserve de produção.
   - **PR 2** entrega o salto de produto e experiência sem ampliar superfície de SSRF: `source_preview` sanitizado no `image-forge` + comparador visual antes/depois acessível, reuso zero-copy de saída como entrada (`POST /api/v1/artifacts/{artifact_id}/reuse`), CLI pública `gs`, internacionalização completa `PT-BR` / `EN` sem mudar URLs e elevação visual guiada pelo Mobbin preservando o sistema Taverna Escura (ADR 032), palco 3D e WCAG 2.2 AA.
   - Separar em 2 PRs isola qualquer rollback de borda/produção das mudanças de produto e interface.

2. **Decisões por frente:**
   - **ADR 050 (Alternativa A):** Manter o listener único do `uvicorn` (`--limit-concurrency 72`, `/livez`) e travar as premissas do tráfego, das sondas e do receptor compartilhado `2.1.2` em testes (`tests/test_api_probe_under_limit.py`, `tests/test_probe_consumers.py`), sem alterar `deploy/coolify/release/receiver.py` (que é compartilhado com `Duora` e `StillOn` conforme `ISOLATION.md`); deixar a Alternativa G para um PR coordenado futuro nos 3 repositórios.
   - **ADR 051 (C1 + alertas):** Usar o IPv4 fixo já existente do `otel-collector` em `goblinshift_internal` (`172.30.0.250`, sub-rede `172.30.0.0/24` verificada na VPS — zero recriação de rede e zero queda). Nginx envia apenas recusas `429` da própria borda (`$upstream_status` vazio) via syslog UDP para `172.30.0.250:5514` em formato `privacy`; Collector agrega por `(client, path, status)` antes de exportar ao stream `edge_refusals` no OpenObserve; `deploy/openobserve` semeia schema de streams `logs` antes de validar SQL e provisiona os alertas `gs-causa-borda-sem-ip-real` (urgente, privado + CIDRs de `cloudflare-ips.conf`) e `gs-causa-borda-limitando` (aviso, `>= 5` clientes distintos em `>= 3` de 10 min).
   - **Comparador visual antes/depois (D18 + ADR 037):** Dentro do executor gVisor do `image-forge`, gerar também `source_preview` (JPEG até 512×512 q=80 sem EXIF/GPS, fundo branco no alfa), gravado **após** todos os previews de saída para nunca derrubar lotes grandes dentro do teto de 220 arquivos, armazenado como `ArtifactRole.SOURCE_PREVIEW` com rota `GET /api/v1/artifacts/{artifact_id}/source-preview` (`nosniff`, `sandbox`, `no-store`). No front, renderizar `<BeforeAfterCompare>` (divisória arrastável + lado a lado, operável por teclado e `prefers-reduced-motion`), usando apenas `<img>` + CSS sem estilos inline (`classScale.test.ts` + CSP `style-src 'self'`) e fallback limpo para runs sem `source_preview`.
   - **Reuso zero-copy de saída (`POST /api/v1/artifacts/{artifact_id}/reuse`):** Criar novo `Upload` (`state = 'ready'`) apontando para o mesmo `StoredObject` (exigindo remoção do índice `UNIQUE` em `upload.object_id` via migration `0047`/`0048` em 2 passos `NOT VALID`/`VALIDATE`), sem copiar bytes e sem cobrar cota dupla em `capacity`, com ação **"Usar em outra receita…"** na página de resultados.
   - **CLI pública `gs`:** Subcomandos `recipes`, `run`, `status`, `download`, `reuse` falando exclusivamente com `/api/v1` via `httpx2` + `GS_API_KEY`, respeitando `import-linter` e higienização estrita de segredos.
   - **Internacionalização PT-BR + EN:** Seletor `PT | EN` no cabeçalho (`localStorage["gs.locale"]`, detecção de `navigator.language`, zero alteração nas rotas), catálogo `en.ts` carregado sob demanda para manter o bundle inicial PT-BR ≤ 180 KB gzip, e aviso em inglês nas páginas jurídicas indicando que os Termos e Aviso de Privacidade `v6` vinculantes permanecem em português.
   - **Elevação visual guiada por referências reais do Mobbin:**
     - **Home (`HomePage.tsx`)** — [Frontify](https://mobbin.com/sites/sections/67380933-75aa-40ed-b13c-617db6250c9c) e [1Password](https://mobbin.com/sites/sections/84ae4767-03c2-40fd-a88b-d10071d797d8) (hierarquia da dobra inicial, par CTA primário/secundário, seletor de idioma no topo).
     - **Bancada (`Workbench.tsx`)** — [Leonardo AI](https://mobbin.com/screens/e052b96c-aa2d-4810-9221-e1b850c7ce97) (clareza de zona de envio/limites e foco entre arquivos e parâmetros).
     - **Comparador antes/depois (`BeforeAfterCompare` + `ItemComparison.tsx`)** — [Magnific](https://mobbin.com/screens/7c7bc934-cd19-47fe-bb01-ac526f39e1d0) e [Krea AI](https://mobbin.com/screens/eb8205ef-590e-47d7-8ca8-08423d4c18bd) (divisória clara, alternância lado a lado e delta de bytes em `tabular-nums`).
     - **Histórico (`HistoryPage.tsx`, `RunList.tsx`)** — [Railway](https://mobbin.com/screens/6ab1085c-8ef9-431e-af08-2ffb44bd57c9) (alinhamento de status badges, linhas escaneáveis e ações rápidas).
   - **Fora de escopo nesta etapa:** Webhooks HMAC (requerem política dedicada de egress/anti-SSRF), edição dos textos jurídicos vinculantes `v6` em inglês jurídico formal, alteração de URLs em PT-BR e remoção do consentimento *"Em teste"* do Google Cloud Console (executado pelo dono fora da VPS).
