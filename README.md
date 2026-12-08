# GoblinShift

[English](README.en.md) · **Português (Brasil)**

API e interface web de processamento de arquivos em lote por cinco receitas na geração **v3** (**CSV Janitor v3**, **Image Forge v3**, **Downloads Detox v3**, **PDF Press v3** e **Media Mill v3**), com resultados privados, manifesto determinístico, **Webhooks assinados (HMAC-SHA256 anti-SSRF)** e cada execução isolada num sandbox **gVisor** sem rede.

No ar em [goblinshift.dev](https://goblinshift.dev): a Oficina, a Bancada, os textos e a [documentação da API](https://goblinshift.dev/docs) são públicos; em produção o cadastro está aberto (`GS_SIGNUP_MODE=open`, [ADR 023](docs/adr/023-cadastro-fechado-ate-a-abertura.md)), permitindo criar conta via login com Google ou GitHub (com aceite versionado dos termos, cotas por conta e emissão de chaves de API).

![Jornada do Image Forge: enviar os arquivos, escolher os parâmetros, executar e baixar](docs/img/vitrine/jornada.gif)

## As cinco receitas

Os parâmetros de **v3** e os limites de cada uma estão em [Receitas](#receitas).

| Receita | Id | O que faz | Captura |
|---|---|---|---|
| CSV Janitor (`v3`) | `csv-janitor` | Limpa tabelas CSV: codificação (`UTF-8`, `Windows-1252`, `Latin-1`), BOM, delimitadores, espaços, remoção de colunas vazias, renomeação, ordenação (`sort_by`), deduplicação normalizada, filtros, caixa, `column_stats` e guarda contra fórmulas. | <a href="docs/img/vitrine/receita-csv-janitor.png"><img src="docs/img/vitrine/receita-csv-janitor.png" alt="Execução concluída do CSV Janitor" width="240"></a> |
| Image Forge (`v3`) | `image-forge` | Redimensiona e recorta imagens (`contain`, `cover`, `scale`) sem ampliar, converte entre JPEG, PNG (otimização e quantização sem GPL), WebP e AVIF, busca tamanho-alvo (`target_max_bytes`) e gera miniaturas. | <a href="docs/img/vitrine/receita-image-forge.png"><img src="docs/img/vitrine/receita-image-forge.png" alt="Execução concluída do Image Forge" width="240"></a> |
| Downloads Detox (`v3`) | `downloads-detox` | Organiza um lote de downloads por assinatura (incluindo PDF, WebP e GIF), remove repetidos por conteúdo, normaliza nomes (`name_case` slug, `name_template`) e recusa executáveis, scripts, HTML e SVG. | <a href="docs/img/vitrine/receita-downloads-detox.png"><img src="docs/img/vitrine/receita-downloads-detox.png" alt="Execução concluída do Downloads Detox" width="240"></a> |
| PDF Press (`v3`) | `pdf-press` | Junta (`merge`), separa por páginas ou intervalos livres (`split` / `split_ranges`), ou seleciona intervalos (`select`) com rotação, compressão sem perdas e remoção de metadados de anotação (`strip_metadata`). | <a href="docs/img/vitrine/receita-pdf-press.png"><img src="docs/img/vitrine/receita-pdf-press.png" alt="Execução concluída do PDF Press" width="240"></a> |
| Media Mill (`v3`) | `media-mill` | Extrai áudio de vídeos (WAV, FLAC, MP3, AAC `.m4a` ou Opus) com canais, taxa e loudness EBU R128 (`loudnorm`), recorta trechos (`trim_start_ms`/`trim_end_ms`), gera miniaturas configuráveis + tira de contato (`contact_sheet`) e transcodifica vídeo curto (`<= 60 s`) para WebM VP9. | <a href="docs/img/vitrine/receita-media-mill.png"><img src="docs/img/vitrine/receita-media-mill.png" alt="Execução concluída do Media Mill" width="240"></a> |

A Oficina, a Bancada no celular e o Histórico:

<a href="docs/img/vitrine/oficina.png"><img src="docs/img/vitrine/oficina.png" alt="Oficina com as receitas e as execuções recentes" width="300"></a>
<a href="docs/img/vitrine/bancada-celular.png"><img src="docs/img/vitrine/bancada-celular.png" alt="Bancada do Image Forge numa tela de celular" width="120"></a>
<a href="docs/img/vitrine/historico.png"><img src="docs/img/vitrine/historico.png" alt="Histórico de execuções com filtros" width="240"></a>

## Arquitetura

```mermaid
flowchart LR
  nav[Navegador] --> cf[Cloudflare] --> caddy[Caddy] --> nginx["Nginx com a SPA"] --> api["API FastAPI"]
  api --> pg[("PostgreSQL: estado e fila")]
  worker[worker] --> pg
  worker --> ctl["executor-ctl no host"] --> box["um container gVisor por tentativa, sem rede"]
  api --> storage[("storage local")]
  worker --> storage
  maint[maintenance] --> pg
  maint --> storage
  api -.-> otel["OpenTelemetry Collector"]
  worker -.-> otel
  maint -.-> otel
  otel --> oo[OpenObserve]
```

As camadas e os contratos de import estão em [3.2](docs/GoblinShiftPlan.md#s3-2), conferidos pelo `lint-imports` na CI.
O worker não cria containers: pede ao `executor-ctl`, no host, um container gVisor por tentativa ([ADR 004](docs/adr/004-container-gvisor-por-tentativa.md)).
Na borda, o Caddy termina o TLS ([ADR 014](docs/adr/014-proxy-de-borda-caddy.md)) e só aceita o IP do cliente informado pela Cloudflare quando a conexão vem das faixas dela ([ADR 041](docs/adr/041-ip-do-cliente-atras-da-cloudflare.md)).

## Segurança

- Cada tentativa roda num container gVisor próprio, sem rede, sobre uma área de trabalho de tamanho fixo ([ADR 004](docs/adr/004-container-gvisor-por-tentativa.md) e [ADR 005](docs/adr/005-area-do-executor-em-filesystem-fixo.md)).
- Privacidade e retenção curta ([Aviso de Privacidade](docs/legal/aviso-de-privacidade.md)): entradas e saídas expiram automaticamente em até 48 h (sem backup do storage; exclusão antecipada via `DELETE /api/v1/runs/{id}/artifacts`), telemetria e logs de acesso usam IP truncado (`/24` IPv4, `/48` IPv6) e `user.hash` pseudonimizado por HMAC, sem conteúdo, nomes de arquivo ou parâmetros.
- Webhooks com egress anti-SSRF estrito (HTTPS porta 443, IP pinning após DNS sem redes privadas/CGNAT/loopback, sem redirects) e segredos cifrados em repouso com AES-256-GCM ([ADR 076](docs/adr/076-webhooks-assinados-e-egress-anti-ssrf.md)).
- O [modelo de ameaças](docs/seguranca/modelo-de-ameacas.md) é conferido por `tests/security/test_threat_model.py`.
- A matriz de autorização (`tests/security/test_authz_matrix.py`) reprova qualquer rota nova que fique fora dela.
- CSP estrita, sem script inline, a mesma no Nginx de produção e nos testes do navegador.
- gitleaks no pre-commit e na CI.
- CodeQL e `pip-audit` obrigatórios no merge ([ADR 044](docs/adr/044-auditoria-e-codeql-obrigatorios-no-merge.md)).
- Para relatar uma vulnerabilidade: [SECURITY.md](SECURITY.md).

## Testes e CI

[![CI](https://github.com/BipoXDXD/GoblinShift/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/BipoXDXD/GoblinShift/actions/workflows/ci.yml)

- pytest com PostgreSQL real (Testcontainers), mypy estrito e contratos de import.
- Vitest com Testing Library na interface.
- Playwright em desktop (1280 px) e celular (400 px), com axe WCAG 2.2 A/AA nos dois temas.
- Sabotagem que exige a falha: `npm run e2e:sabotage` planta um defeito por spec e reprova se a spec continuar verde.
- Schemathesis com `--checks=all` contra a API local, e o contrato `/api/v1` só cresce.
- Jornadas reais sob gVisor no CI para CSV Janitor, Image Forge, Downloads Detox e PDF Press; PDF Press e Media Mill também rodam em produção depois de cada release (`e2e-producao.yml`).
- Restauração do backup testada todo mês.

## Créditos e licenças

- Código sob Apache-2.0: [LICENSE](LICENSE) e [NOTICE](NOTICE).
- Arte: "Arte do GoblinShift (https://goblinshift.dev), CC BY 4.0", com a marca reservada; as condições estão em [LICENSE-ART](docs/art/LICENSE-ART.md).
- As imagens desta página saem de `cd web && npm run vitrine`, com o build local e a API falsa. No mesmo commit, o manifesto `docs/img/vitrine/vitrine.json` se repete byte a byte entre rodadas (ele grava o campo `commit`); os bytes dos PNGs variam entre sistemas, pela rasterização das fontes.

## Documentos

| Documento | Conteúdo |
|---|---|
| [Plano](docs/GoblinShiftPlan.md) | Requisitos, contrato HTTP, stack, arquitetura, implantação, fatias e decisões (ADRs) |
| [Referências](docs/GoblinShiftReferencias.md) | Livros e documentação oficial citados pelo plano |
| [Avaliação](docs/GoblinShiftAvaliacao.md) | Revisão do plano e rastreamento de cada problema até a seção que o resolve |

## Stack

Python 3.14 · FastAPI · PostgreSQL 18 (também como fila) · SQLAlchemy 2 · Alembic · OpenTelemetry + OpenObserve · Docker Compose + Nginx · executor isolado com gVisor (a partir da fatia 1). Interface: React 19 · TypeScript 6 · Vite 8 · TanStack Query · Zod · Vitest (fatia 7).

## Desenvolvimento local

Requisitos: [uv](https://docs.astral.sh/uv/), Docker com Compose e o FFmpeg completo no `PATH` (`brew install ffmpeg` ou `apt install ffmpeg`), que os testes do Media Mill usam para gerar vídeos sintéticos.

```bash
uv sync                       # ambiente e dependências
./scripts/install-hooks.sh    # pre-commit que recusa commit com segredo (gitleaks)
./scripts/dev-secrets.sh      # segredos locais em .secrets/ e .env (não versionados)
docker compose up --build     # postgres, migrate, api, worker, maintenance, nginx, otel-collector, openobserve
curl http://localhost/readyz
```

A interface fica em `http://localhost/`. O Nginx sai da imagem `docker/web.Dockerfile`, que constrói a SPA num estágio Node e a serve com CSP estrita e os cabeçalhos de segurança de [3.6](docs/GoblinShiftPlan.md#s3-6); `/api/`, `/auth/`, `/livez` e `/readyz` vão para a API, `robots.txt` e os assets do build são arquivos de verdade (o que faltar é 404), e qualquer outra rota cai no `index.html`. Texto estático (HTML, CSS, JS, SVG, manifest) sai com gzip; JSON da API fica fora da compactação, porque leva segredos (a chave de API mostrada uma vez) ao lado de texto que o cliente controla, a receita do BREACH. `/docs` (Swagger UI servido pela própria API, sem CDN e com CSP própria) e `/openapi.json` também vão para a API. Em `/auth/*` vale um `limit_req` de 10 por minuto por cliente (rajada de 10), em `/api/` de 20 por segundo (rajada de 40) e em `/readyz` de 5 por segundo (rajada de 10), contados pelo IP real que só a borda pode informar (ADR 014); o excesso recebe `429` problem+json com `Retry-After`. A API atende até 28 requisições simultâneas e responde `503` problem+json com `Retry-After: 1` a partir da 29ª (`ConcurrencyLimitMiddleware`, perto do dobro do pool do banco; `/livez` e `/readyz` não contam). O `--limit-concurrency 72` do uvicorn, que recusa com `503` `text/plain` antes da aplicação, fica acima desse teto com folga para a rajada do `/api/` no Nginx e para as sondas. O resultado do `/readyz` fica guardado por 1 s. Depois de mudar `web/` ou `docker/nginx/`, `docker compose up --build` reconstrói a imagem.

O worker local usa uma imagem própria, `goblinshift-worker-dev` ([`docker/worker-dev.Dockerfile`](docker/worker-dev.Dockerfile)): a imagem da aplicação mais o `ffmpeg` e o `ffprobe` copiados do estágio `ffmpeg` de `docker/executor.Dockerfile`, os mesmos binários da produção (FFmpeg 8.1.2 mínimo sem GPL/`nonfree`/`version3`, só `mov`/`matroska`, `file`/`pipe`, `libvpx 1.15.2`, `libvpx-vp9`, `webm` e `loudnorm`; [ADR 036](docs/adr/036-media-mill-ffmpeg-minimo-no-executor.md), [ADR 063](docs/adr/063-media-mill-v2-audio-com-perda-e-corte.md) e [ADR 078](docs/adr/078-media-mill-v3-miniaturas-audio-e-video-vp9.md)), para o Media Mill rodar com o `docker compose up` puro. O estágio vira o serviço `ffmpeg-minimo`, com zero réplicas: o Compose o constrói, mas não o executa. Sem cache, o primeiro `--build` compila o FFmpeg (alguns minutos); depois o cache do BuildKit, o mesmo da imagem do executor, resolve em segundos. A imagem de produção da aplicação continua sem FFmpeg (`tests/test_compose_dev_ffmpeg.py`).

O OpenObserve fica em `http://127.0.0.1:5080`, com as credenciais do `.env`.

## Verificações (as mesmas da CI)

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy                   # modo estrito
uv run lint-imports           # contratos de arquitetura (docs/GoblinShiftPlan.md, 3.2)
uv run pytest                 # inclui PostgreSQL real via Testcontainers
```

Depois de mexer no worker, na manutenção ou no Runner, `./scripts/stress-runs.sh [suítes]` roda N suítes `tests/runs` em paralelo (padrão: 5), a carga em que os testes do worker como processo já falharam; sai com 1 e aponta o log de cada suíte vermelha.

### Interface web (`web/`)

Requisitos: Node 26 (versão em `web/.nvmrc`). Interface bilíngue (`PT | EN`) com troca ao vivo no cabeçalho. Telas: Oficina (receitas, presets e execuções recentes), Bancada (arquivos e parâmetros v3, abrindo também presets/execuções v1/v2 nos formulários atuais), Execução (estado, pré-visualizações, comparação antes/depois, avisos e downloads), Histórico e Acesso (sessão, termos, chaves de API e gestão de webhooks).

Sistema visual em `web/src/styles/`: tokens em CSS custom properties (`tokens.css`: paleta Taverna escura, com madeira, cobre, âmbar, brasa e pátina em OKLCH, [ADR 032](docs/adr/032-paleta-taverna-escura.md); papéis semânticos nos temas claro e escuro), fontes auto-hospedadas sob OFL-1.1 ([`web/LICENCAS-FONTES.md`](web/LICENCAS-FONTES.md)) e base global (foco, controles, progresso, movimento reduzido). O tema segue o sistema, com escolha manual no cabeçalho; `public/theme-init.js` aplica o tema e sincroniza `<meta name="theme-color">` antes da primeira pintura, sem script inline. A aplicação também pode ser instalada como **PWA** (`public/manifest.webmanifest` com `display: "minimal-ui"`, ícone *maskable*, capturas `wide`/`narrow`, 4 `shortcuts` e botão discreto `Instalar app` no cabeçalho/rodapé, com instruções no iOS/iPadOS Safari), preservando integralmente o layout da Oficina e o `/sw.js` fino sem cache de páginas ou ativos ([ADR 064](docs/adr/064-service-worker-so-para-compartilhar-e-avisar.md)). Testes travam o sistema: contraste WCAG de cada par nos dois temas (`contrast.test.ts`), só valores da escala e nenhum estilo inline (`classScale.test.ts`). A abertura tem as seis goblins em 3D, uma por vez num seletor, com giro livre e inclinação por arrasto, setas e botão Girar (three.js, a Rúbia carregada depois do conteúdo e as outras só quando escolhidas, só com GPU e sem movimento reduzido, com a imagem estática como fallback), e as goblins também aparecem nos estados vazio, carregando, erro e sucesso ([ADR 027](docs/adr/027-3d-na-abertura.md), [ADR 030](docs/adr/030-motor-e-asset-do-3d-da-abertura.md), [ADR 038](docs/adr/038-elenco-em-3d-na-abertura.md) e [ADR 058](docs/adr/058-lua-volta-e-elenco-hi3d-quality.md)). A arte é gerada por `scripts/arte/` a partir dos brutos fora do repositório, com proveniência e licença em [`docs/art/LICENSE-ART.md`](docs/art/LICENSE-ART.md), conferidas no CI.

```bash
cd web
npm ci
npm run typecheck             # tsc -b, separado do build (o Vite só transpila)
npm run lint                  # ESLint: typescript-eslint strict type-checked, jsx-a11y, react-hooks
npm run format:check          # Prettier
npm test                      # Vitest + Testing Library (jsdom)
npm run knip                  # código e dependências mortos
npm run type-coverage         # 100% sem any
npm run build
npm run budget                # orçamento de peso do build (JS, CSS, fontes e 3D da abertura)
```

O contrato da API fica versionado em `web/openapi/openapi.json` e os tipos TypeScript são gerados dele. Depois de mudar uma rota ou um schema da API:

```bash
uv run gs-export-openapi              # na raiz: regrava web/openapi/openapi.json
(cd web && npm run generate:api)      # regenera web/src/api/schema.d.ts
```

O pytest falha se o `openapi.json` não acompanhar a API, e o job "Interface web" do CI falha se os tipos não acompanharem o `openapi.json`.

#### No navegador (Playwright, `web/e2e/`)

O palco 3D também tem uma suíte independente de [WebKit móvel](docs/testing/webkit-palco-3d.md), com `npm run e2e:webkit` e job próprio; a emulação não substitui a homologação em Safari/iOS físico.

As specs rodam no Chromium, em desktop (1280 px) e celular (400 px): as jornadas das cinco receitas (a do Media Mill só com a API falsa), os fluxos das **Receitas v3** e **Webhooks** (`recipes-v3.spec.ts`, `webhooks.spec.ts`), com arquivos, reordenação só por botões, parâmetros, execução e download, o Histórico (execuções recentes na Oficina, Carregar mais pelo cursor, filtros na URL), axe WCAG 2.2 A/AA com contraste nos dois temas e em PT-BR/EN, anel de foco e ordem do Tab, movimento reduzido, troca de tema sem piscar, CLS e CSP sem violação. O build de `dist/` é servido com os cabeçalhos lidos de `docker/nginx/snippets/spa-headers.conf`, a mesma CSP de produção, e a API é falsa, dentro do processo do Playwright (`e2e/support/fakeApi.ts`), com os tipos da spec.

A chave de API só existe no processo de teste: cada pedido para `/api/v1/` ganha o `Authorization` por rota do Playwright, e uma spec confere que a chave, um canário `CANARY-<uuid>`, não aparece no HTML, nos assets, no storage nem nos cookies. Sem a chave, a API recusa com 401 e a Bancada mostra o aviso de login em breve, sem repetir a leitura.

```bash
npx playwright install --only-shell chromium   # uma vez
npm run build && npm run e2e
npm run e2e:sabotage                           # Devil's Advocate: planta um defeito por spec e exige a falha
E2E_BASE_URL=http://localhost GS_E2E_API_KEY=... npm run e2e          # contra o Compose, com a API real (uma conta só)
E2E_VPS=1 E2E_BASE_URL=https://goblinshift.dev GS_E2E_API_KEY=... npm run e2e   # contra a VPS, só leitura
```

As jornadas de leitura `E2E_VPS=1` também selecionam Firefox. Nos workflows CI e de leitura na VPS, o cliente Playwright 1.65.1 usa o **Firefox oficial r1575**, que corrige a regressão ARIA do bundle r1572. O instalador [`scripts/ci_firefox.py`](scripts/ci_firefox.py) admite somente **Ubuntu 24.04 AMD64**, verifica o SHA-256 antes de extrair e mantém o browser em diretório próprio, sem alterar `browsers.json` nem sobrescrever o cache do Playwright. Os workflows CI e de leitura na VPS já fazem instalação, controle positivo da regressão ARIA e cleanup; só o CI roda também o controle negativo contra o r1572.

Para executar as jornadas manualmente com esse Firefox na plataforma suportada, prepare antes `web/` (`npm ci` e `npx playwright install --with-deps chromium firefox`, para o Chromium e as dependências de sistema do Firefox), exporte `E2E_BASE_URL` com a origem do site e execute da raiz do repositório. Sem `GS_E2E_API_KEY` rodam só as jornadas anônimas; com a chave da conta de teste, `E2E_VPS=1` só aceita `https://goblinshift.dev`. O subshell mantém as variáveis temporárias isoladas e limpa o browser também se a instalação ou as jornadas falharem:

```bash
(
  set -e
  : "${E2E_BASE_URL:?Defina a origem do site}"
  export E2E_BASE_URL
  export RUNNER_TEMP="$(mktemp -d)"
  export GITHUB_ENV="$RUNNER_TEMP/firefox.env"
  unset GS_FIREFOX_EXECUTABLE
  cleanup_firefox() {
    python3 scripts/ci_firefox.py --cleanup
    rm -f "$GITHUB_ENV"
    rmdir "$RUNNER_TEMP"
  }
  trap cleanup_firefox EXIT
  python3 scripts/ci_firefox.py
  set -a
  . "$GITHUB_ENV"
  set +a
  (cd web && E2E_VPS=1 npm run e2e)
)
```

`GS_FIREFOX_EXECUTABLE` deve ser um caminho absoluto para um arquivo executável. A configuração recusa um override inválido e exige o override quando `CI` está definido e a leitura é remota (`E2E_VPS=1` no workflow da VPS, `E2E_CI_READ=1` na pilha descartável do CI). Fora do CI, `E2E_VPS=1` sem esse override usa o Firefox padrão do Playwright; portanto prepare o pin explicitamente como acima. Não há pin r1575 homologado por este instalador para macOS, ARM64 ou outra distribuição; o Chromium local continua disponível, mas não substitui a validação das jornadas Firefox no Ubuntu suportado.

No modo remoto, as specs que dependem de estado forçado na API falsa (as matrizes de telas por estado, o CLS da Execução e a jornada do Media Mill, cujos MP4 de fixture são falsos) são puladas, e a suíte roda com um worker: a conta tem uma execução ativa por vez. Contra o Compose, a conta sai do `gs-admin` com `create-user` e `issue-key`, com todos os escopos (`--scopes files:read,files:write,runs:read,runs:write,presets:read,presets:write`). Cada rodada consome 12 das 30 execuções diárias da conta; para repetir mais vezes na mesma conta local, use `gs-admin set-limits --user <id> --runs-per-24h <n>`.

Esse modo foi exercitado em 2026-11-05 contra o Compose local em um Mac: 116 testes passaram e 418 foram pulados, em desktop e celular, com envio, fila, receita e download pela API real, numa conta nova. O Compose usa o Runner local, um subprocesso do worker. A chave entra por rota do Playwright, e o Chromium baixa `a[download]` por fora dela, então só nesse modo a spec tira o atributo antes do clique.

O caminho navegador → API real com gVisor roda em todo PR e em todo push na `main`, no job "Jornadas reais sob gVisor (Playwright)". O `scripts/e2e-gvisor.sh` constrói a imagem do executor, grava a allowlist e a configuração nos caminhos de produção, roda o `deploy/executor-ctl/install.sh` e sobe `compose.yaml` com `compose.e2e-gvisor.yaml`, tudo no runner efêmero e sem segredo. Cada arquivo de spec usa a conta e a chave próprias (`GS_E2E_API_KEYS`, criadas por `gs-admin`): o limite de 120 leituras por minuto vale por conta, e a conta única da suíte inteira estourou (133 GETs em 60 s, issue #338), com o 429 chegando como timeout de 5 s numa spec. Depois das specs, o job falha se o log do Nginx tiver qualquer resposta 429 e compara o runtime de cada container de tentativa com as linhas da tabela `attempt`, falhando se alguma não tiver rodado sob `runsc`. Na primeira rodada, em 2026-11-06: 116 testes passaram e 418 foram pulados, e as 12 tentativas do banco rodaram sob `runsc`. O job roda em paralelo, fora do orçamento do commit stage, e o gate da publicação (`deploy/coolify/release/gate.py`) o exige. A rodada não cobre o que o modo remoto pula, como o Media Mill, nem o Firefox e o login pelo provedor.

Segredos nunca entram no repositório: os de desenvolvimento ficam em `.secrets/` e `.env` (ignorados), os de produção só na VPS. O hook de pre-commit (`.githooks/pre-commit`) roda o gitleaks nas mudanças preparadas, com a mesma imagem e configuração da CI, e recusa o commit antes que um segredo saia da máquina. A CI repete a varredura no histórico inteiro antes de publicar a imagem, e o GitHub tem secret scanning e push protection ligados.

Dependências e código também passam por análise própria, fora do `ci.yml` e do gate da release ([ADR 042](docs/adr/042-auditoria-de-dependencias-e-codeql-fora-do-gate.md)): o `pip-audit` lê o `uv.lock` inteiro e o CodeQL analisa Python e TypeScript, em todo PR e toda semana. No merge, os dois são obrigatórios pelo ruleset da `main` ([ADR 044](docs/adr/044-auditoria-e-codeql-obrigatorios-no-merge.md)).

## CLI pública (`gs`)

A CLI `gs` conversa com a API `/api/v1` via HTTP usando `GS_API_KEY` (obrigatória para `run`, `status`, `download` e `reuse`) e `GS_API_URL` (padrão `https://goblinshift.dev`):

```bash
export GS_API_KEY="gsk_..."
uv run gs recipes
uv run gs run image-forge foto.jpg --param fit=contain --param max_width=1600 --wait --out saida/
uv run gs status <run_id>
uv run gs download <run_id> --out saida/ --all
uv run gs reuse <artifact_id> --filename entrada-nova.jpg
```

Use `--json` em `recipes`, `run`, `status` ou `reuse` para saída estruturada.

## CSV Janitor pela linha de comando

A receita de tabelas ([1.3](docs/GoblinShiftPlan.md#s1-3)) é uma biblioteca pura em `goblinshift.processing.csv_janitor`, só com a biblioteca padrão. A CLI chama a mesma função que o executor vai chamar:

```bash
echo '{"input_delimiter": ";", "trim_columns": ["nome"], "deduplicate_by": ["email"]}' > params.json
uv run gs-csv-janitor --params params.json --output-dir limpas/ contatos.csv vendas.csv
```

Cada tabela aceita vira `limpas/<nome>.csv` (UTF-8 sem BOM, CRLF, aspas só quando necessárias); o relatório JSON sai na saída padrão, com contagens, avisos de fórmulas e o motivo de cada rejeição. Sai com 0 se todas foram limpas, 1 se alguma foi rejeitada e 2 para configuração ou caminhos inválidos. As fixtures em `tests/csv_janitor/fixtures/` servem de exemplos.

## Receitas

Todas as cinco receitas (`csv-janitor`, `image-forge`, `downloads-detox`, `pdf-press` e `media-mill`) operam na geração **v3**, evoluída de forma estritamente aditiva ([ADR 077](docs/adr/077-receitas-v3-evolucao-aditiva.md), [ADR 078](docs/adr/078-media-mill-v3-miniaturas-audio-e-video-vp9.md)). As versões anteriores (`v1` e `v2`) permanecem aceitas como `deprecated` com cabeçalho `Sunset` (`RFC 8594`) por pelo menos 90 dias (incluindo `media-mill` v2 com `sunset_at = 2027-06-01`, [ADR 063](docs/adr/063-media-mill-v2-audio-com-perda-e-corte.md), [ADR 066](docs/adr/066-versao-2-ao-lado-da-1.md), [ADR 067](docs/adr/067-primeiras-versoes-2-das-receitas.md), [ADR 070](docs/adr/070-pdf-press-v2-intervalos-rotacao-compressao.md) e [ADR 078](docs/adr/078-media-mill-v3-miniaturas-audio-e-video-vp9.md)), e a Bancada reabre execuções e presets `v1`/`v2` diretamente nos formulários **v3** atuais.

| Receita | Versão atual | O que faz | Limites próprios |
|---|---|---|---|
| `csv-janitor` | **3** (`1`, `2` deprecated) | Limpa tabelas CSV ([1.3](docs/GoblinShiftPlan.md#s1-3)) sem biblioteca externa. Na **v2**: `input_encoding` (`utf-8`, `windows-1252`, `latin-1`), `output_bom` e `collapse_whitespace_columns`. Na **v3** ([ADR 077](docs/adr/077-receitas-v3-evolucao-aditiva.md)): `sort_by` (até 3 chaves, texto ou `Decimal` opt-in), `rename_columns`, `drop_empty_columns`, `fill_short_rows` (opt-in, aviso `CSV_SHORT_ROWS_FILLED`), `deduplicate_normalized` e estatísticas por coluna (`column_stats`) no `report.json`. | 5 tabelas de até 8 MiB (20.000 registros e 100 colunas por tabela) |
| `image-forge` | **3** (`1`, `2` deprecated) | Redimensiona e recorta imagens (`fit`: `contain`, `cover`, `scale`; `scale_percent`) sem ampliar, aplica orientação EXIF, converte Display P3 para sRGB, usa o quadro principal do MPO, remove metadados e gera miniaturas opcionais em `thumbnails/` ([1.2](docs/GoblinShiftPlan.md#s1-2)). Na **v2**: WebP (`webp_quality`, `webp_lossless`) e ajustes prontos (`Web 1600`, `E-mail 1024`, `Redes 1080`). Na **v3** ([ADR 077](docs/adr/077-receitas-v3-evolucao-aditiva.md)): saída **AVIF** (`output_format=avif`, `avif_quality`, ajuste pronto `AVIF 1600`), otimização/quantização de **PNG** sem dependência GPL (`png_optimize`, `png_quantize_colors` via Pillow `MEDIANCUT`/`FASTOCTREE`) e busca binária determinística de tamanho-alvo em bytes (`target_max_bytes`, até 8 iterações em saídas com perda, com aviso `IMAGE_TARGET_SIZE_UNMET` se o alvo não for atingido). | 100 imagens, até 50 MiB por arquivo, 24 MP e 8192 px por eixo, conferidos antes de decodificar |
| `downloads-detox` | **3** (`1`, `2` deprecated) | Classifica por assinatura em `images/`, `tables/`, `text/`, `archives/` e (desde a **v2**) `documents/` (PDF, WebP e GIF), deduplica por SHA-256 e tamanho, e recusa executáveis, scripts, HTML e SVG ([1.4](docs/GoblinShiftPlan.md#s1-4)). Na **v3** ([ADR 077](docs/adr/077-receitas-v3-evolucao-aditiva.md)): normalização de caixa/slug (`name_case`: `preserve` / `slug`), modelo de nome com lista fechada de placeholders (`name_template`: `{index}`, `{name}`, `{kind}`, exclusivo de `name_mode=preserve`) e aviso `DETOX_EMPTY_FILE` no relatório para arquivo texto vazio, mantendo rejeição estrita quando a assinatura diverge da extensão. | 100 arquivos, até 50 MiB por arquivo, 480 MiB por lote |
| `pdf-press` | **3** (`1`, `2` deprecated) | Junta (`merge`), separa (`split`) ou monta um PDF com páginas/intervalos escolhidos (`select`), com `qpdf`/`pikepdf` e `page-map.json` ([1.5](docs/GoblinShiftPlan.md#s1-5), [ADR 035](docs/adr/035-pdf-press-com-pikepdf.md)). Na **v2** ([ADR 070](docs/adr/070-pdf-press-v2-intervalos-rotacao-compressao.md)): intervalos em `select`, `rotation` (0/90/180/270), `compression=lossless` e `strip_metadata` (ligado por padrão). Na **v3** ([ADR 077](docs/adr/077-receitas-v3-evolucao-aditiva.md)): múltiplos intervalos livres no `split` via `split_ranges` (mutuamente exclusivo com `pages_per_document` explícito). Recusa senha, formulário, assinatura, anexo e conteúdo ativo. | 20 PDFs, até 50 MiB por arquivo, 256 MiB por lote, 200 páginas de entrada, 400 de saída e 200 documentos |
| `media-mill` | **3** (`1`, `2` deprecated; `v2` `sunset_at = 2027-06-01`) | Extrai uma faixa de áudio e gera miniaturas em `thumbnails/` de MP4/MOV (H.264 + AAC/PCM) e WebM (VP8/VP9 + Opus/Vorbis) conferidos por assinatura e `ffprobe` ([1.5](docs/GoblinShiftPlan.md#s1-5), [ADR 036](docs/adr/036-media-mill-ffmpeg-minimo-no-executor.md)). Na **v1**: WAV ou FLAC de 16 bits. Na **v2** ([ADR 063](docs/adr/063-media-mill-v2-audio-com-perda-e-corte.md)): áudio com perda em **MP3** (LAME), **AAC** (`.m4a`) e **Opus** (`audio_bitrate_kbps`) e corte por trecho (`trim_start_ms`, `trim_end_ms`). Na **v3** ([ADR 078](docs/adr/078-media-mill-v3-miniaturas-audio-e-video-vp9.md)): miniaturas configuráveis (`thumbnail_count` `0/1/3/6/9`, `thumbnail_positions_pct`, `thumbnail_format` JPEG/WebP/PNG, `thumbnail_max_side_px` `320..1280` — `320/640/960/1280`) e tira de contato Pillow (`contact_sheet`, exige `>= 2` miniaturas), controles explícitos de áudio (`audio_channels`: `preserve`/`mono`/`stereo`, `audio_sample_rate_hz`: `44100`/`48000` — Opus exige `48000`, `normalize_loudness` EBU R128 em 1 passo via `loudnorm`), transcodificação opt-in de vídeo curto (`<= 60 s` pós-corte) para **WebM VP9** (`transcode_video`, `libvpx-vp9` + `libopus`, `video_max_height` `360/480/720`, `video_quality` `compact`/`balanced`/`high`) e 4 presets de sistema (`podcast-mp3-mono`, `storyboard-3x3-webp`, `clip-webm-720p`, `audio-lossless-flac`). | 5 vídeos de até 256 MiB (512 MiB por lote), 300 s (transcodificação WebM VP9 até 60 s pós-corte), 1920 × 1080, 60 fps, 48 kHz e estéreo |

Toda execução publica, além do conteúdo, o `report.json`, o `manifest.json` (entradas, hashes, parâmetros, digest da imagem do executor, duplicatas e rejeições) e o ZIP determinístico `<receita>.zip`, montados pelo empacotador comum no executor ([ADR 019](docs/adr/019-layout-de-out-pacote-e-papeis.md)). Uma saída idêntica a uma entrada não ocupa espaço de novo: o artefato aponta para o objeto do upload ([ADR 020](docs/adr/020-detox-reaproveita-o-objeto-da-entrada.md)). Arquivos e resultados expiram automaticamente em até 48 h (uploads não utilizados em 24 h; incompletos em 1 h), sem backup do storage. A versão de cada receita e os limites efetivos estão no OpenAPI de `POST /runs` e em `GET /api/v1/catalog`.

## Presets, pré-visualizações e remoção de resultados

**Presets** ([plano, 1.6](docs/GoblinShiftPlan.md#s1-6)) são configurações privadas da conta: receita, versão e parâmetros, sem arquivos. `POST /api/v1/presets` (`201`, com `Location` e `ETag`), `GET /presets` (todos, em ordem de nome), `GET /presets/{id}`, `PUT /presets/{id}` (substituição integral) e `DELETE /presets/{id}` (`204`) usam os escopos `presets:read` e `presets:write`. O corpo é o de `POST /runs` sem `input_upload_ids` e com `name`; campo desconhecido é recusado e os parâmetros passam pela validação da versão pedida, como numa execução (`422 VALIDATION_FAILED` por campo, sob `parameters.`; versão retirada dá `422 RECIPE_VERSION_RETIRED`). O preset guarda os parâmetros como enviados, e os defaults são resolvidos de novo a cada execução.

- *Nome:* aparado e normalizado em NFC antes de validar, de 1 a 100 caracteres, sem caracteres de controle nem de formato invisível, e único na conta (a chave natural é `(dono, nome)`: repetir dá `409`, também depois de aparado).
- *Limite:* 100 presets por conta; o 101º dá `409`.
- *Revisão:* o `ETag` é a revisão entre aspas (`"3"`) e cada `PUT` soma 1. `PUT` e `DELETE` exigem `If-Match` com ele: ausente ou `*` → `428`; revisão que não é a atual → `412`, sem gravar nada; fora do formato → `400`. A revisão é conferida antes do nome, então quem leu uma versão velha recebe `412` e relê.
- *Dono:* preset de outra conta e inexistente dão o mesmo `404`. Excluir a conta remove os presets.
- *Executar:* `POST /presets/{id}/runs` recebe só `input_upload_ids`, exige `Idempotency-Key`, os escopos `runs:write` e `presets:read` e devolve `202`. A execução guarda o `preset_id` e uma cópia da configuração: editar ou excluir o preset depois não a altera (a referência vira nula).

Na interface, a Bancada tem "Salvar preset", que pede o nome e guarda os parâmetros do formulário, e a Oficina lista os presets (só com sessão) com "Abrir na Bancada", que pré-preenche os parâmetros (`?preset=<id>`), e "Excluir", com confirmação. Revisão vencida na exclusão (`412`) vira aviso e a lista é relida. A edição (`PUT`) existe só na API.

**Pré-visualizações** ([ADR 037](docs/adr/037-previews-em-grupo-e-papel-proprios.md)) são derivados pequenos que a receita grava em `previews/`, com o papel `preview`, depois de todo o conteúdo e só enquanto cabem nos tetos (faltar espaço nunca falha a execução). Ficam fora do manifesto e do ZIP. O CSV Janitor gera uma amostra CSV (cabeçalho e até 100 registros, até 64 KiB, fórmulas escapadas), o Image Forge um JPEG de até 512 × 512, o PDF Press o trecho do `page-map.json` de cada documento e o Media Mill usa cada miniatura (JPEG de até 640 px) como o preview dela; o Downloads Detox não gera. Preview acima do teto do formato (512 KiB o JPEG, 64 KiB a amostra e o mapa) é pulado, como quando falta espaço. `GET /runs/{id}/results` lista os previews com `source_artifact_id` apontando a saída de origem, e `GET /api/v1/artifacts/{id}/preview` (escopo `files:read`) recebe o id da **saída** e entrega o preview dela, como `image/jpeg` para a imagem e como bytes opacos para o resto, sempre com `attachment`, `nosniff`, CSP `sandbox` e `no-store`. Sem preview, ou de outra conta, é `404`; saída excluída ou vencida, `410`. A Execução mostra o preview ao lado do download da saída, sempre pelo `<img>` na rota de preview ou pela leitura do corpo pequeno, nunca `fetch` → Blob do download.

**Remoção de resultados:** `DELETE /api/v1/runs/{id}/artifacts` (escopo `files:write`) apaga antes das 48 h as saídas, o relatório, o manifesto, o pacote e os previews de uma execução terminal. Responde `202` e repetir também é `202`: os artefatos ficam indisponíveis na hora e a manutenção remove os arquivos quando nenhum download aberto os usa. Execução que ainda não terminou dá `409`; inexistente ou de outra conta, `404`. Os originais enviados não mudam. Na Execução, "Excluir resultados" pede confirmação.

## Webhooks assinados

Os endpoints de webhook (`/api/v1/webhooks`, [ADR 076](docs/adr/076-webhooks-assinados-e-egress-anti-ssrf.md)) notificam eventos terminais das execuções (`run.succeeded`, `run.failed`, `run.canceled`), com até 5 endpoints ativos por conta. A gestão funciona apenas pela sessão web (na página `/acesso` e na API); criar endpoint (`POST /api/v1/webhooks`) e rotacionar o segredo (`POST /api/v1/webhooks/{id}/rotate-secret`) exigem login recente e devolvem `signing_secret` (`whsec_*`) uma única vez com `Cache-Control: no-store`. Também há edição (`PATCH`), exclusão lógica (`DELETE`), envio de teste (`POST /test`, `webhook.test`) e histórico das últimas 20 entregas (`GET /deliveries`).

- **Outbox e despacho no `gs-maintenance`:** as entregas entram em `webhook_delivery` na mesma transação terminal da execução e são despachadas em sub-ciclos curtos (`GS_WEBHOOK_DISPATCH_INTERVAL_S=2.0`) pelo serviço `maintenance`, com até 5 tentativas (backoff de `30s`, `120s`, `600s` e `3600s`) e cancelamento automático se o endpoint for pausado/excluído ou a conta pedir exclusão.
- **Anti-SSRF e IP pinning:** aceita apenas `https://` na porta `443` (até 512 caracteres), sem credenciais, fragmento, literais IP nem sufixos internos (`.localhost`, `.local`, `.internal`, `.arpa`, `.localdomain`). O DNS é resolvido no cadastro e novamente antes de cada tentativa (rejeitando faixas privadas, loopback, link-local/metadata, CGNAT e IPv4-mapped IPv6), e a conexão TCP vai pinada no IP validado preservando `sni_hostname` e `Host`, com `follow_redirects=False` (`3xx` bloqueado), timeout de conexão de `3s` / total de `10s` e descarte integral da resposta após `4096` bytes.
- **Assinatura HMAC-SHA256 e repouso:** cada requisição envia `X-GoblinShift-Signature: v1=<hex>` (HMAC-SHA256 sobre `<unix_timestamp>.<raw_json_body>`), além de `X-GoblinShift-Delivery`, `X-GoblinShift-Event` e `X-GoblinShift-Timestamp`, com payload restrito a metadados e contagens da execução. Os segredos ficam cifrados no banco com AES-256-GCM e AAD ligado a `(owner_id, endpoint_id)`, usando a chave em `GS_WEBHOOK_SECRET_KEY_FILE`.

## Contas e chaves de API (administrador)

O login web (Google ou GitHub) cria a conta no primeiro acesso, e a sessão emite chaves em `POST /api/v1/api-keys`. O administrador também cria contas e emite chaves pela CLI, que lê as mesmas variáveis `GS_*` da API:

```bash
uv run gs-admin create-user --display-name "Ana"            # imprime o id da conta
uv run gs-admin issue-key --user <id> \
  --scopes files:read,files:write,runs:read,runs:write --days 30 > chave.txt
uv run gs-admin revoke-key --key <public_id>
uv run gs-admin block --user <id> --dry-run                # mostra o impacto; --yes bloqueia (roteiro: docs/runbooks/abuso.md)
uv run gs-admin approve --user <id>                        # libera conta pendente quando GS_SIGNUP_MODE=closed
uv run gs-admin request-deletion --user <id> --dry-run     # mostra o impacto; --yes pede a exclusão (como DELETE /me, também para conta bloqueada)
uv run gs-admin find-user --user-hash <hash>               # user.hash da telemetria → id da conta (- lê da entrada)
uv run gs-admin orphan-files                               # arquivos do storage sem linha viva; só leitura por padrão
curl -H "Authorization: Bearer $(cat chave.txt)" https://…/api/v1/me
```

Com a pilha no Compose, a CLI roda no container da API: `docker compose exec api gs-admin …` localmente. Na VPS, o comando vai direto ao container em execução ([veja abaixo](#comandos-manuais-na-vps)): `sudo docker exec -i goblinshift-api-1 gs-admin …`.

A chave tem o formato `gsk_<public_id>_<segredo>`: 16 dígitos hexadecimais públicos, que localizam a chave, e 256 bits aleatórios em base64url. O segredo aparece uma única vez na saída padrão (o identificador e a expiração vão para stderr); o banco guarda só o SHA-256. Validade padrão de 30 dias, máxima de 90. Contas criadas pelo `gs-admin` são do operador e não passam pelo aceite dos termos; as do login web recebem `403 TERMS_NOT_ACCEPTED` até aceitar a versão vigente pela sessão (`POST /api/v1/me/terms/accept`; [ADR 029](docs/adr/029-aceite-versionado-dos-termos.md), [ADR 074](docs/adr/074-forma-das-rotas-de-acao.md)). Erros da API saem em `application/problem+json` (RFC 9457), com `type` em `https://goblinshift.dev/problems/<código-em-kebab>` e o `request_id` também no header `X-Request-ID`.

### Arquivos órfãos no storage

`gs-admin orphan-files` compara o disco do storage com `stored_object` e **só lê por padrão**: sem `--delete-orphans --yes`, não apaga nem altera nada. Imprime uma linha por arquivo (chave, bytes, modificação em UTC e categoria, separados por tab) e os totais por categoria em stderr: `sem-linha` (nenhuma linha referencia o arquivo, cujo nome é de um formato da aplicação: `uploads/<32 hex>` ou `runs/<uuid>/g<n>/<32 hex>`), `desconhecido` (sem linha e com nome fora desses formatos, como um `dump.sql` deixado na raiz) e `marcado-removido-mas-presente` (linha `deleted` ou `missing` com o arquivo ainda no disco). Arquivo modificado há menos de `--min-age-hours` (padrão 6) fica de fora, por poder ser gravação em curso, e `--limit` (padrão 200) limita só as linhas listadas. Sem a sentinela de montagem o storage não é verificado (saída 4). Na VPS, direto no container em execução:

```bash
sudo docker exec -i goblinshift-api-1 gs-admin orphan-files --min-age-hours 6 --limit 200 > orfaos.tsv
```

Limitações do relatório, para ler antes de agir sobre ele:

- **`deleted` e `missing` saem juntos** em `marcado-removido-mas-presente`. A diferença importa: em `deleted` o arquivo pode ser apagado; em `missing` o administrador pode preferir restaurar a linha. Para separar, consulte o estado de cada chave numa transação só de leitura:

  ```bash
  sudo docker exec -i goblinshift-postgres-1 psql -U goblinshift -d goblinshift \
    -c "BEGIN READ ONLY; SELECT storage_key, state FROM stored_object WHERE storage_key = '<chave>'; COMMIT;"
  ```

- **É uma foto de um instante.** O expurgo roda em paralelo e confirma o estado no banco antes de apagar o arquivo, então uma chave pode aparecer no meio dessa transição. Repita a execução depois de pelo menos um ciclo da manutenção e só aja sobre as chaves que aparecem nas duas.
- **Arquivo com modificação no futuro fica invisível.** O corte de idade compara o `mtime` com o relógio da máquina: um `mtime` à frente dele (relógio ajustado, arquivo tocado à mão) nunca passa do corte e nunca é listado.
- **Só entram arquivos comuns com nome de chave válido.** Nomes fora do padrão de chave (espaço, acento, começo por ponto), symlinks e o diretório `.tmp` não aparecem; os temporários têm limpeza própria na manutenção. Um arquivo assim no storage não foi criado pela aplicação e pede inspeção à mão.

Para apagar os `sem-linha` (por exemplo, uploads e candidatos criados depois do dump, após uma restauração), confira a lista e rode com `--delete-orphans --yes`. Só a categoria `sem-linha` é apagada, nunca `desconhecido` nem `marcado-removido-mas-presente`; logo antes de cada remoção a linha (em qualquer estado) e o `mtime` são conferidos de novo, e o arquivo que ganhou linha ou foi modificado depois do corte fica e entra na contagem de poupados. Cada arquivo apagado sai na hora numa linha com a categoria `apagado`, de modo que uma queda no meio deixa no arquivo de saída o que já foi apagado; o que sumiu, estava adulterado (symlink no lugar do arquivo) ou falhou ao apagar sai na hora em stderr com a chave. Uma falha ao apagar não para os outros, mas a saída é 4. `--limit` vira o máximo de remoções por execução, e o aviso "chegou ao limite" só aparece quando sobrou órfão: repita até ele sumir. `--delete-orphans` sem `--yes` sai com 2 sem apagar nada.

```bash
sudo docker exec -i goblinshift-api-1 gs-admin orphan-files --min-age-hours 6 --limit 200 --delete-orphans --yes > apagados.tsv
```

## Publicação em produção

A produção é publicada pelo workflow [Coolify release](deploy/coolify/release/README.md) após o CI da `main`. O workflow publica os digests dos três índices aprovados e o receptor recebe seus manifestos AMD64. O job `deploy` da CI testa localmente o contrato do receptor e a recusa do ingresso SSH legado. Para voltar a uma versão anterior, siga o [roteiro de rollback](docs/runbooks/rollback.md): é um `git revert` na `main`, e o schema não volta junto.

**Em produção**, a release grava as imagens novas no recurso da aplicação, o Coolify para os containers do recurso, sobe a versão nova com `compose up -d`, e o receptor só registra sucesso depois de conferir a saúde e a imagem dos containers ([`deploy/coolify/release/receiver.py`](deploy/coolify/release/receiver.py)). A publicação recria os containers do recurso, e pode haver indisponibilidade curta durante a troca. Cada serviço tem `container_name` fixo em `deploy/coolify/app.json`, então a API e o Nginx, que leva o build da SPA, são substituídos, sem duas versões lado a lado. Nada garante uma troca sem queda. Enquanto o Nginx volta, a borda repete a falha de conexão por até 5 s (`lb_try_duration` no site do GoblinShift, montado pelo `deploy/coolify/gateway.json`); isso não cobre a API fora do ar com o Nginx de pé. Não há medição registrada da indisponibilidade de uma publicação em produção, e o repositório não tem número para ela.

**Na pilha local**, o `deploy/rollout-api.sh` sobe a API nova ao lado da antiga e só para a antiga depois que a nova está saudável e o Nginx já a enxerga. Ele depende de escalar o serviço `api`, o que o `container_name` fixo da produção impede, e não faz parte da publicação: só o `scripts/check-zero-downtime.sh` e o `deploy/release.sh`, morto, o chamam, e a CI não roda essa prova. A única medição registrada é local, de 2026-10-13 (commit `1719798`): 0 falhas em 7083 requisições a `/readyz`, em quatro trocas, contra 34 respostas 502 em 1309 no jeito anterior, um `compose up` com o Nginx fixando o IP da API. Esses números não dizem nada sobre a produção. Para repetir a prova, com a pilha de pé:

```bash
./scripts/check-zero-downtime.sh   # troca a API sob carga e falha se alguma resposta não for 200
```

Logs dos containers giram por serviço no próprio Compose (driver `local`, até 50 MiB por serviço; [plano, 1.7](docs/GoblinShiftPlan.md#s1-7)). O `/etc/docker/daemon.json` da VPS é compartilhado com o outro projeto e não é alterado. Os containers do executor (`gs-exec-*`), criados fora do Compose pelo `executor-ctl`, trazem o limite no próprio perfil fixo (`deploy/executor_ctl/profile.py`): driver `local` com um arquivo de 1 MiB, conferido pelo teste de aceitação no `HostConfig.LogConfig`. O log de acesso do Nginx registra o cliente com IP truncado e o caminho sem query string; a API não tem access log, porque o evento `main` já cobre cada requisição.

### Comandos manuais na VPS

O Coolify é dono dos containers `goblinshift-*`. Comandos manuais vão direto a eles, como root:

```bash
sudo docker ps --filter name=goblinshift-
sudo docker logs --tail 100 goblinshift-worker-1
sudo docker exec -i goblinshift-api-1 gs-admin create-user --display-name "Ana"
sudo docker exec -i goblinshift-postgres-1 psql -U goblinshift -d goblinshift -c 'SELECT count(*) FROM app_user'
```

> **Perigo: não opere pela cópia em `/srv/goblinshift/app`.** Ela parou em 2026-10-21 e não é Git. Pelo `deploy/compose.sh` dela, comandos de leitura funcionam, mas `up`, `run`, `pull` e `down` recriam 9 serviços com imagem antiga, incluindo o PostgreSQL. O `secrets/release.env` está congelado desde então, e o `/srv/goblinshift/executor/images.json` é velho: a allowlist viva é `/var/lib/coolify-release/goblinshift/executor-images.json`. Rodar `install.sh` ou `acceptance.*` a partir dela regride `/opt/goblinshift` e `/usr/local/lib/goblinshift`, e o instalador da aceitação daquela versão apaga o `pg-backup.sh` do timer de backup.

### Checkout temporário na VPS

Instaladores e `acceptance.*` rodam de um checkout temporário da `main` atual, descartado no fim:

```bash
gs_tmp="$(mktemp -d /tmp/goblinshift.XXXXXX)"
chmod 755 "$gs_tmp"
(umask 022 && git clone --quiet --depth 1 https://github.com/BipoXDXD/GoblinShift.git "$gs_tmp/repo")
git -C "$gs_tmp/repo" log -1 --format='%h %s'   # confira o commit antes de rodar
# … os comandos que citam "$gs_tmp" nas seções abaixo …
sudo rm -rf "$gs_tmp"
```

O `chmod 755` é necessário: o `mktemp -d` cria o diretório com 700, e quem precisa ler o checkout não é o root. Os instaladores o leem com os privilégios do `goblinshift`, e as sondas da aceitação e o gerador do Image Forge montam arquivos dele em containers com outro UID.

### Segredos do login

Em produção, o login web ([plano, 3.6](docs/GoblinShiftPlan.md#s3-6)) lê a configuração de variáveis privadas do Coolify ([`deploy/coolify/README.md`](deploy/coolify/README.md)) e os segredos de arquivos em `/srv/goblinshift/secrets/` (diretório `700`, dono `goblinshift`). Os arquivos ficam com modo `644` dentro desse diretório, como o `db_password`, porque o container lê com o UID da aplicação; com `600` a API não sobe. Os arquivos de segredo do login são montados em `/run/secrets/<nome>` apenas no serviço `api` (`deploy/coolify/app.json`).

| Nome | Onde | Quem grava |
|---|---|---|
| `GS_PUBLIC_ORIGIN` (`https://goblinshift.dev`), `GS_GOOGLE_CLIENT_ID`, `GS_GITHUB_CLIENT_ID` | variável no Coolify | operador; os IDs não são segredo |
| `GS_SIGNUP_MODE` (`open` em produção; padrão `closed`, [ADR 023](docs/adr/023-cadastro-fechado-ate-a-abertura.md)) | variável no Coolify | operador |
| `google_client_secret`, `github_client_secret` | arquivo | operador, com `read -rs` (abaixo) |
| `csrf_secret`, `login_cookie_secret` | arquivo | operador, com `openssl rand -hex 32` (abaixo); a publicação pelo Coolify não os cria |
| `otlp_token`, `openobserve_basic_auth`, `openobserve_env` | arquivo, da observabilidade | operador ([deploy/openobserve](deploy/openobserve/README.md#segredos)) |
| `cursor_secret` | arquivo, lido pela API | operador, com `openssl rand -hex 32`, ou o valor antigo (abaixo) |
| `user_hash_secret` | arquivo, compartilhado pela API, pelo worker e pela manutenção | operador, com `openssl rand -hex 32`, ou o valor antigo (abaixo) |
| `webhook_secret_key` | arquivo, compartilhado pela API e pela manutenção (`GS_WEBHOOK_SECRET_KEY_FILE`) | operador, com `openssl rand -hex 32` (abaixo); montado de `/srv/goblinshift/secrets/webhook_secret_key` em `/run/secrets/webhook_secret_key` |

Se uma variável obrigatória estiver ausente ou vazia, a interpolação do Compose falha antes da execução. Se a API iniciar sem um segredo obrigatório, ela sai na partida com um erro que identifica a configuração ausente.

Nenhum segredo vai em variável de ambiente, porque ela aparece no `docker inspect` e na interface do Coolify (#442). As duas chaves HMAC eram as variáveis privadas `GS_CURSOR_SECRET` e `GS_USER_HASH_SECRET`. Na migração, copie o valor de cada uma para o arquivo de mesmo nome (`cursor_secret`, `user_hash_secret`) e só então apague a variável no Coolify. A aplicação recusa a variável e o arquivo juntos.

Mantenha os valores de `cursor_secret` e `user_hash_secret` entre publicações. Trocar o primeiro invalida os cursores já emitidos e obriga os clientes a reiniciar a paginação. Trocar o segundo muda o hash da conta na telemetria e impede o `gs-admin find-user` de localizar hashes emitidos com a chave anterior. [Runbook de abuso](docs/runbooks/abuso.md)

O helper legado `deploy/app-secrets.sh` exige esses dois arquivos e os client secrets dos provedores antes de gerar qualquer arquivo. Ele não cria nem substitui os valores do cursor ou do hash: a migração da Tarefa 27 continua sendo do operador. Em uma instalação nova, o operador cria os valores como indicado abaixo; em uma migração, copia os valores atuais.

```bash
sudo -u goblinshift -i
cd /srv/goblinshift/secrets
read -rs GOOGLE && printf '%s' "$GOOGLE" > google_client_secret && unset GOOGLE   # cole e Enter (não ecoa)
read -rs GH && printf '%s' "$GH" > github_client_secret && unset GH
# Chaves HMAC: na migração, cole o valor da variável privada do Coolify; numa instalação nova, use
# `openssl rand -hex 32 | tr -d '\n' > cursor_secret` (idem user_hash_secret).
read -rs CUR && printf '%s' "$CUR" > cursor_secret && unset CUR
read -rs UH && printf '%s' "$UH" > user_hash_secret && unset UH
# Chave mestra AES-256-GCM dos segredos de webhook (ADR 076):
openssl rand -hex 32 | tr -d '\n' > webhook_secret_key
chmod 644 google_client_secret github_client_secret cursor_secret user_hash_secret webhook_secret_key
```

Rotação:
- *client secrets*: gerar um novo no console do provedor, sobrescrever o arquivo (mantendo o modo 644), rodar `sudo docker restart goblinshift-api-1`, conferir um login e só então revogar o antigo;
- `csrf_secret`: sobrescrever o arquivo com `openssl rand -hex 32` (mantendo o modo 644) e rodar `sudo docker restart goblinshift-api-1`. A API só lê esses arquivos na partida. Não apague o arquivo: nada o recria na publicação. Invalida os tokens CSRF em uso: a próxima mutação de cada sessão falha até um novo login;
- `login_cookie_secret`: o mesmo procedimento. Só derruba os logins em andamento;
- `webhook_secret_key`: mantenha o valor entre publicações (trocá-lo sem transição impede decifrar os segredos de webhook já gravados). Para rotacionar sem queda, mantenha a chave antiga em `GS_WEBHOOK_SECRET_KEY_PREVIOUS_FILE` enquanto regrava `/srv/goblinshift/secrets/webhook_secret_key` (modo `644`) e reinicie `api` e `maintenance`.

### Senha do banco

A senha do papel `goblinshift` fica em `/srv/goblinshift/secrets/db_password`, montada em `/run/secrets/db_password` no PostgreSQL (`deploy/coolify/infra.json`) e em `api`, `worker`, `maintenance`, `migrate` e `storage-init` (`deploy/coolify/app.json`). Cada processo lê o arquivo uma vez, ao montar a URL do banco na partida (`Settings.database_url` em `src/goblinshift/platform/settings.py`), e o PostgreSQL só usa o arquivo para criar o papel num volume vazio: trocar o arquivo não muda a senha no banco, e mudar a senha no banco não chega aos processos de pé. Para trocar:

1. Gere a senha nova num arquivo ao lado, com o mesmo modo `644` dos outros segredos (com `600` os containers não leem). O comando roda como `goblinshift` e volta ao seu shell, sem mostrar a senha:

   ```bash
   sudo -u goblinshift sh -c 'cd /srv/goblinshift/secrets && umask 022 && openssl rand -hex 32 > db_password.new'
   ```

2. Mude a senha no banco mandando só o verificador SCRAM, calculado aqui a partir do arquivo: a senha não passa pelo terminal, pela área de transferência nem pelo PostgreSQL, e o log de comandos registra no máximo o hash. Não use `ALTER ROLE ... PASSWORD '...'` com o texto da senha.

   ```bash
   psql_gs() { sudo docker exec -i goblinshift-postgres-1 psql -U goblinshift -d goblinshift -v ON_ERROR_STOP=1 "$@"; }
   verifier=$(sudo -u goblinshift python3 - /srv/goblinshift/secrets/db_password.new <<'PY'
   import base64, hashlib, hmac, os, sys
   password = open(sys.argv[1], encoding="ascii").read().strip().encode()
   salt, iterations = os.urandom(16), 4096
   salted = hashlib.pbkdf2_hmac("sha256", password, salt, iterations)
   client = hmac.digest(salted, b"Client Key", "sha256")
   server = hmac.digest(salted, b"Server Key", "sha256")
   b64 = lambda raw: base64.b64encode(raw).decode()
   stored = hashlib.sha256(client).digest()
   print(f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored)}:{b64(server)}")
   PY
   )
   psql_gs -v verifier="$verifier" <<'SQL'
   ALTER ROLE goblinshift PASSWORD :'verifier';
   SQL
   unset verifier
   ```

3. Grave a senha nova no arquivo de verdade, mantendo o modo `644`: `sudo -u goblinshift sh -c 'cd /srv/goblinshift/secrets && cat db_password.new > db_password && rm db_password.new'`.
4. Reinicie `api`, `worker` e `maintenance` no Coolify (ou `sudo docker restart goblinshift-api-1 goblinshift-worker-1 goblinshift-maintenance-1`). Entre o passo 2 e este, as conexões já abertas continuam valendo, mas uma conexão nova falha: faça os passos 2 a 4 em sequência. O `migrate` e o `storage-init` leem o arquivo novo na próxima publicação.
5. Confira `curl -fsS https://goblinshift.dev/readyz` (200) e, no log da API, a ausência de falha de autenticação no banco (`sudo docker logs --tail 100 goblinshift-api-1`).

Quando o [ADR 055](docs/adr/055-papeis-do-banco-com-menor-privilegio.md) estiver ligado, o mesmo procedimento vale para `gs_app` (`api` e `worker`) e `gs_maintenance` (`maintenance`), cada um com o próprio arquivo de segredo e reiniciando só os serviços que o usam.

## Imagem do executor

Cada tentativa roda num container próprio da imagem `ghcr.io/bipoxdxd/goblinshift-executor` ([`docker/executor.Dockerfile`](docker/executor.Dockerfile)), publicada pelo workflow Coolify com a mesma tag da aplicação (`sha-<12>`). Ela contém só o Python da base oficial (fixada por digest, sem pip), `goblinshift/__init__.py` e `goblinshift/processing/` com o bytecode já compilado, o Pillow 13.0.0 (com suporte nativo a AVIF e quantização sem GPL) e o `pikepdf` 10.16.0 (`qpdf`) instalados do `uv.lock` com hashes por um estágio de build ([ADR 018](docs/adr/018-pillow-na-imagem-do-executor.md), [ADR 035](docs/adr/035-pdf-press-com-pikepdf.md), [ADR 077](docs/adr/077-receitas-v3-evolucao-aditiva.md)) e o FFmpeg 8.1.2 compilado do fonte oficial (conferido por SHA-256) só com os demuxers `mov` e `matroska`, os protocolos `file` e `pipe`, as bibliotecas estáticas LAME 3.100 (LGPL 2+), Opus 1.6.1 (BSD-3) e `libvpx 1.15.2` (BSD-3 + `PATENTS`), encoder `libvpx-vp9`, muxer `webm` e filtro `loudnorm`, mantendo zero GPL, `nonfree` ou `version3` ([ADR 036](docs/adr/036-media-mill-ffmpeg-minimo-no-executor.md), [ADR 063](docs/adr/063-media-mill-v2-audio-com-perda-e-corte.md), [ADR 078](docs/adr/078-media-mill-v3-miniaturas-audio-e-video-vp9.md)): nada de banco, web nem outras dependências de terceiros. Sem cache, construir a imagem leva alguns minutos por causa do FFmpeg; por isso os testes `executor_image` rodam na CI só no job `gvisor`. Roda como `61000:61001` com `ENTRYPOINT` fixo em `python -m goblinshift.processing.executor /work`.

Na publicação, o receptor do Coolify (`deploy/coolify/release/receiver.py`) grava o digest na allowlist do `executor-ctl` (`/var/lib/coolify-release/goblinshift/executor-images.json`), e a referência `…@sha256:…` chega aos containers em `GS_EXECUTOR_IMAGE`.

```bash
uv run pytest -m executor_image                            # constrói a imagem e a roda com runc
GS_TEST_RUNTIME=runsc uv run pytest -m executor_image      # o mesmo sob gVisor (job gvisor da CI)
```

## Teste de aceitação do ambiente (na VPS)

Prova, dentro do executor sob gVisor e com os limites do plano (1.7), que não há rede, que a área de 6 GiB acaba em `ENOSPC`, que memória acima de 2 GiB mata o processo, que um fork bomb para em 64 processos e que a aplicação não alcança o `docker.sock` ([ADRs 004, 005 e 015](docs/adr/)). Roda antes de abrir o serviço e a cada mudança no host, a partir do [checkout temporário](#checkout-temporário-na-vps):

```bash
sudo bash "$gs_tmp/repo/deploy/gvisor.sh"                 # instala o gVisor (já incluído no provision.sh)
sudo bash "$gs_tmp/repo/deploy/executor-ctl/install.sh"   # instala o executor-ctl (já incluído no provision.sh)
cd "$gs_tmp/repo/deploy" &&
  sudo flock -n /var/lib/coolify-release/goblinshift/release.lock python3 -B -m acceptance.run  # sai com 0 só se todos passarem; -B: sem bytecode do root
```

O `flock -n` toma a trava da publicação do goblinshift durante o teste: um deploy que recriasse o worker e a manutenção no meio das sondas faria a manutenção nova apagá-las. Se o `flock` sair com 1, há uma publicação em curso; espere ela terminar e rode de novo.

O teste monta o `docker run` das sondas com o perfil de produção do `executor-ctl` (`deploy/executor_ctl/profile.py`) e confere que o serviço responde no socket. Rode com o worker parado: a área de trabalho só admite uma tentativa por vez. O próprio teste para o container `maintenance` durante as sondas e o religa no fim, porque a manutenção removeria a sonda como tentativa sem registro ([ADR 017](docs/adr/017-aceitacao-suspende-a-manutencao.md)); se o teste for morto à força, ele já terá impresso o `docker start` que religa a manutenção.

### Aceitação semanal, agendada

O `goblinshift-acceptance.timer` roda o mesmo teste uma vez por semana, no domingo às 07:30 UTC com até 30 min de sorteio, e pinga o check "aceitação semanal" do healthchecks.io (7 dias, tolerância de 3 h) (`/start`, sucesso ou `/fail`; tabela dos monitores em [`deploy/openobserve/README.md`](deploy/openobserve/README.md#monitores-externos)). O `deploy/acceptance/scheduled.sh` para o worker durante o teste e o religa no fim, também quando a aceitação reprova; se o worker não voltar, o resultado é `/fail` e o log traz o `docker start` que o religa. Nesses 10 a 30 minutos (ADR 017) as execuções esperam na fila.

Antes de parar o worker, o script toma a trava da publicação do goblinshift (`/var/lib/coolify-release/goblinshift/release.lock`, a mesma do receptor em `deploy/coolify/release/receiver.py`) e a segura até o fim. Com uma publicação em curso, espera até 15 min; se ela não terminar, ou se a trava não existir, pinga `/fail` e sai com 75 sem tocar no worker, e a aceitação fica para a semana seguinte (ou para um `systemctl start` manual). O contrário também vale: **uma publicação que chegue durante a aceitação falha na hora** (o receptor toma a trava com `LOCK_NB`), o job de deploy fica vermelho com `BlockingIOError` e **a publicação recusada precisa ser refeita depois da janela** (rodar o job de deploy de novo): a janela vai de domingo às 07:30 UTC até no máximo 2 h depois (até 30 min de sorteio e até 90 min de serviço, o `TimeoutStartSec`), e `systemctl is-active goblinshift-acceptance.service` responde `activating` enquanto o teste roda. A trava é a do projeto, não a `host.lock`, para não barrar a publicação dos outros projetos do host.

Como o timer tem `Persistent=true`, o teste perdido com a máquina desligada roda logo depois do boot. A menos de 30 min do boot, o script espera até 10 min o worker aparecer no `docker ps` antes de pará-lo, para que as sondas não rodem enquanto ele sobe; se ele não aparecer no prazo, o teste segue sem worker para parar e o log diz isso.

```bash
sudo bash "$gs_tmp/repo/deploy/acceptance/install.sh"   # copia o código e cria /etc/goblinshift/acceptance.env vazio (root, 600)
sudoedit /etc/goblinshift/acceptance.env                # ACCEPTANCE_HEALTHCHECK_URL=<URL de ping do check>
sudo bash "$gs_tmp/repo/deploy/acceptance/install.sh"   # com a URL preenchida, liga o timer
sudo systemctl start goblinshift-acceptance.service   # roda já; resultado em journalctl -u goblinshift-acceptance
```

O serviço roda como root, então não executa nada de checkout nem lê nada de `/srv/goblinshift/secrets`, que pertence ao usuário `goblinshift`: quem controlasse esses caminhos rodaria código como root. O instalador copia `deploy/acceptance`, `deploy/executor_ctl` e `deploy/backup/lib.sh` para `/usr/local/lib/goblinshift` (do root, sem escrita para outros) recusa diretório de destino que outro usuário grave ou que seja symlink e lê o checkout com os privilégios do `goblinshift`, para que um symlink plantado ali não copie um arquivo que só o root lê. O `deploy/backup/lib.sh` entra em `/usr/local/lib/goblinshift/backup`, dividido com o timer de backup: o instalador troca só esse arquivo. Uma mudança na aceitação só chega ao timer quando o `install.sh` roda de novo, como no executor-ctl; rode-o a partir do [checkout temporário](#checkout-temporário-na-vps), nunca da cópia parada. A unit tem o sistema de arquivos somente leitura fora da área de trabalho e só as capabilities que as sondas usam (`systemd-analyze security goblinshift-acceptance.service`).

Não rode o teste de caos nem os do Image Forge e do Media Mill no horário do timer: todos usam a mesma área de trabalho.

### Pior caso do Image Forge (na VPS, antes de publicar uma versão)

Mede 100 JPEGs de 24 MP em Display P3 com orientação 6 e miniaturas numa tentativa com o perfil de produção (gVisor, 1 vCPU, 2 GiB), sem passar pela API: usa a imagem do executor, gera as fotos dentro dela e roda a tentativa na área de trabalho real, com a manutenção parada como nas sondas ([ADR 018](docs/adr/018-pillow-na-imagem-do-executor.md)). Rode com o worker parado, do [checkout temporário](#checkout-temporário-na-vps):

```bash
cd "$gs_tmp/repo/deploy" && sudo python3 -B -m acceptance.image_forge_load   # PASSOU só dentro de 600 s
```

Sem opções, o comando **constrói a imagem no host**, o que compila o FFmpeg e é pesado para a VPS que atende a produção: prefira [medir com a imagem publicada](#medir-com-a-imagem-publicada).

### Pior caso do Media Mill (na VPS, antes de publicar a versão)

A VPS não tem FFmpeg e a imagem do executor só tem o build mínimo, que não codifica H.264: os vídeos saem de uma máquina com o FFmpeg completo e vão para a VPS. Mede 5 vídeos de 300 s em 1080p60 com keyframe a cada 10 s, FLAC e 3 miniaturas numa tentativa com o perfil de produção, sem passar pela API, com a manutenção parada ([ADR 036](docs/adr/036-media-mill-ffmpeg-minimo-no-executor.md)). Rode com o worker parado:

```bash
./scripts/media-mill-worst-case.sh /tmp/pior-caso            # na máquina com FFmpeg (~375 MiB)
scp /tmp/pior-caso/*.mp4 stillon:/tmp/pior-caso/
cd "$gs_tmp/repo/deploy" && sudo python3 -B -m acceptance.media_mill_load /tmp/pior-caso   # PASSOU só dentro de 600 s
```

Como no Image Forge, sem opções o comando **constrói a imagem no host**: prefira a imagem publicada, abaixo.

### Medir com a imagem publicada

As duas medições usam a tag local `goblinshift-executor:medicao`. Com `--skip-build`, medem a imagem que já tem essa tag, sem `docker build`, e param se ela não existir. A tag é só um nome local: nada na produção a usa.

```bash
# A imagem em produção; antes de publicar, use ghcr.io/bipoxdxd/goblinshift-executor:sha-<12 dígitos do commit>.
image="$(sudo docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' goblinshift-worker-1 |
  sed -n 's/^GS_EXECUTOR_IMAGE=//p')"
sudo docker pull "$image"
sudo docker tag "$image" goblinshift-executor:medicao
cd "$gs_tmp/repo/deploy"
sudo python3 -B -m acceptance.image_forge_load --skip-build
sudo python3 -B -m acceptance.media_mill_load --skip-build /tmp/pior-caso
sudo docker rmi goblinshift-executor:medicao   # remove só a tag
```

O Image Forge gera as fotos com o `scripts/e2e_fixtures.py` do checkout: o checkout e a imagem devem ser do mesmo commit, ou da `main` compatível com ela.

### Teste de caos do worker (na VPS)

Prova o critério de pronto da fatia 4 ([plano, 3.7 e 3.9](docs/GoblinShiftPlan.md#s3-9)): o worker morto por SIGKILL e pausado além do lease em cada fronteira do protocolo (logo depois do claim, com o executor rodando e durante a coleta e publicação), sem publicação duplicada nem container órfão. Roda do [checkout temporário](#checkout-temporário-na-vps) contra a pilha de produção, com a fila vazia (o teste derruba o worker e recusa começar se houver execução não terminal, container de executor ou área de trabalho suja):

```bash
cd "$gs_tmp/repo/deploy" && sudo python3 -B -m acceptance.chaos   # sai com 0 só se todos passarem
sudo python3 -B -m acceptance.chaos --scenario sigstop/coleta          # só um cenário (repetível)
# --base-url muda a URL da API (padrão https://goblinshift.dev; a borda não atende pelo IP)
```

Para cada um dos 6 cenários, o teste emite uma chave de curta duração (só na memória, revogada no fim) para uma conta de teste criada pelo `gs-admin` (ou a de `--user <id>`), envia 5 tabelas de ~7,3 MiB e cria a execução; acha a fronteira pelo banco, numa sessão `psql` consultada a cada 20 ms; aplica `docker kill --signal=KILL` (e traz o mesmo container de volta com `docker start`) ou `docker pause` até a manutenção encerrar a tentativa congelada (o freezer do cgroup equivale ao SIGSTOP); e confere o estado `succeeded`, as tentativas e gerações, uma única publicação da geração final, o descarte dos candidatos vencidos, nenhum container `gs-exec-*` nem sobra em `/srv/goblinshift/exec-work`, e o download byte a byte. Leva de 15 a 20 minutos. A lógica pura está em `deploy/acceptance/chaos_rules.py`, testada localmente em `tests/acceptance/`; o script inteiro só roda na VPS.

Os testes do `executor-ctl` com Docker real usam o runtime de `GS_TEST_RUNTIME` (padrão `runc`); com o gVisor instalado: `GS_TEST_RUNTIME=runsc uv run pytest -m executor_ctl tests/executor_ctl`.

## Backup do PostgreSQL (fora da VPS)

Dump diário cifrado com `age`, enviado ao Backblaze B2 com uma chave só de escrita, e restauração testada todo mês no GitHub Actions ([ADR 022](docs/adr/022-backup-externo.md)). Antes de ligar:

1. Gere o par `age` fora da VPS (`age-keygen -o goblinshift-backup.key`), ponha a chave pública em `deploy/backup/age-recipients.txt` por PR e guarde a privada no gerenciador de senhas e no secret `BACKUP_AGE_IDENTITY`. Na troca de chave, rode o instalador do passo 4 depois do merge: o timer usa a cópia instalada.
2. No B2 (fora do repositório, já configurado em produção): bucket privado com **Object Lock ligado e retenção padrão em modo compliance de 30 dias**, mais a regra de ciclo de vida que esconde o arquivo aos 30 dias e apaga 1 dia depois. Uma chave para a VPS só com `writeFiles` (sem `writeFileRetentions`, `writeFileLegalHolds`, `bypassGovernance`, `deleteFiles`, `readFiles` nem `listFiles`) e uma para a restauração com `listFiles`, `readFiles` e `readFileRetentions`, que expõe o modo e o prazo da retenção. Sem o Object Lock, a chave que escreve sobrescreve ou esconde os dumps, e a restauração mensal reprova.
3. No healthchecks.io: os checks "backup diário" (1 dia, tolerância de 2 h) e "restauração mensal" (31 dias).
4. Na VPS, a partir do [checkout temporário](#checkout-temporário-na-vps): `sudo bash "$gs_tmp/repo/deploy/backup/install.sh"` copia o `pg-backup.sh`, o `lib.sh` e o `age-recipients.txt` para `/usr/local/lib/goblinshift/backup` (do root; a unit executa dali, sem depender de checkout) e cria `/srv/goblinshift/secrets/backup.env` vazio; preencha e rode de novo para ligar o timer. Teste já com `sudo systemctl start goblinshift-pg-backup.service`. O dump sai por `docker exec` no `goblinshift-postgres-1`, sem Compose.
5. No GitHub (fora do repositório, já configurado e validado em produção): environment `backup-restore` com **política de branches "só `main`"** (Deployment branches and tags → Selected branches → `main`), para que nenhum outro ref rode com a chave privada, e com os secrets `BACKUP_S3_READ_KEY_ID`, `BACKUP_S3_READ_KEY`, `BACKUP_AGE_IDENTITY` e `RESTORE_HEALTHCHECK_URL`, e as variáveis do repositório `BACKUP_S3_ENDPOINT`, `BACKUP_S3_REGION` e `BACKUP_S3_BUCKET`. O workflow "Restauração testada do backup" valida periodicamente a restauração de um dump real em PostgreSQL efêmero.

Os testes (`uv run pytest tests/backup`) rodam os scripts reais contra PostgreSQL e S3 locais (SeaweedFS, com o mesmo Object Lock do bucket real) e precisam de `age` e `curl` no PATH. Para restaurar o banco em produção a partir do backup, siga o [roteiro de restauração](docs/runbooks/restauracao.md).

## SLOs e alertas (OpenObserve)

Os três SLOs de [3.7](docs/GoblinShiftPlan.md#s3-7) (aceitação, execução e download), a queima do orçamento em duas janelas (1 h e 15 min, aviso a 2x e urgente a 4x), os alertas de causa (fila cheia sustentada, disco acima de 85%) e o heartbeat ficam em [`deploy/openobserve/`](deploy/openobserve/README.md): consultas SQL versionadas e um provisionamento idempotente pela API do OpenObserve, pelo túnel SSH. O runbook explica os segredos, as opções de canal e como provocar um alerta de queima e um de causa.

```bash
ssh -N -L 5080:127.0.0.1:5080 <usuário>@<vps> &   # o OpenObserve só escuta em 127.0.0.1 da VPS
cd deploy && uv run python -m openobserve provision --secrets-file ~/.config/goblinshift/alertas.env
cd deploy && uv run python -m openobserve sli --secrets-file ~/.config/goblinshift/alertas.env
```

Os testes (`uv run pytest -m openobserve`) sobem o OpenObserve e o Collector das versões do Compose e provam cada consulta com spans sintéticos de proporção conhecida e os alertas disparando, ou não, no agendador real.

## Execução de ponta a ponta

Com a pilha de pé e uma chave com os escopos `files:*` e `runs:*`, cada script faz upload, execução idempotente, acompanhamento, resultados e download só com `curl`. Cada um roda o mesmo pedido duas vezes e exige o mesmo SHA-256 do ZIP (determinismo, [3.9](docs/GoblinShiftPlan.md#s3-9)):

```bash
GS_API_KEY=gsk_… ./scripts/e2e-csv-janitor.sh http://localhost      # saída limpa byte a byte
GS_API_KEY=gsk_… ./scripts/e2e-image-forge.sh http://localhost      # P3, orientação, MPO, 16 bits, bomba
GS_API_KEY=gsk_… ./scripts/e2e-downloads-detox.sh http://localhost  # colisão de nomes, JAR, cópia, HTML
GS_API_KEY=gsk_… ./scripts/e2e-pdf-press.sh http://localhost        # split em partes, mapa de páginas
GS_API_KEY=gsk_… ./scripts/e2e-media-mill.sh http://localhost       # FLAC, miniaturas, HLS, 5.1, MPEG-4
```

Contra a VPS, a URL é `https://goblinshift.dev`: a borda não encaminha o acesso pelo IP ao GoblinShift, para a chave não trafegar em texto claro ([ADR 014](docs/adr/014-proxy-de-borda-caddy.md)).

### Jornada com escrita em produção (GitHub Actions)

O workflow `e2e-producao.yml` roda o PDF Press e o Media Mill em `https://goblinshift.dev` depois de cada release bem-sucedida do Coolify, às quartas às 11:37 UTC e à mão, com a chave `E2E_VPS_API_KEY` do environment `production`, de uma conta de teste. Sucesso pinga o check "jornada com escrita" do healthchecks.io, e falha pinga `/fail` (secret de repositório `E2E_WRITE_HEALTHCHECK_URL`, [tabela dos monitores](deploy/openobserve/README.md#monitores-externos)).

Cada rodada cria 4 execuções, de um teto de 30 a cada 24 h. O passo `scripts/e2e-quota-check.sh` lê o `GET /me` antes de começar: sem folga na cota, com menos de 1016 MiB livres no armazenamento da conta (a aceitação reserva 1008 MiB por execução) ou com outra execução ativa na conta, a rodada é pulada sem ping; chave recusada, escopo ausente ou termos pendentes falham. Nada é apagado à mão, porque tudo expira sozinho: entradas e saídas 48 h depois do fim da execução, upload pronto sem uso em 24 h e incompleto em 1 h. Cada rodada envia cerca de 1,6 MiB, e o histórico das execuções sai em 90 dias, sem contar em cota nenhuma.

**A chave atual vence em 2027-02-03** (validade máxima de 90 dias). Rode tudo na máquina local, com o `gh` autenticado e acesso SSH de root à VPS. O `gs-admin` roda na VPS, dentro do container da API em execução, porque `/srv/goblinshift/app` pode estar defasado em relação à release publicada pelo Coolify. O `docker exec` vai sem `-t`: um TTY acrescentaria CRLF e misturaria o stderr ao token.

```bash
umask 077                                            # local: os dois arquivos só para o seu usuário
ssh root@<vps> docker exec -i goblinshift-api-1 gs-admin issue-key --user <id da conta de teste> \
  --scopes files:read,files:write,runs:read,runs:write --days 90 > chave.txt 2> chave.err
cat chave.err                                        # identificador e validade da chave nova; anote
grep -Ecx 'gsk_[0-9a-f]{16}_[A-Za-z0-9_-]{43}' chave.txt   # tem de imprimir 1
gh secret set E2E_VPS_API_KEY --env production < chave.txt
gh workflow run e2e-producao.yml                     # confere a chave nova
ssh root@<vps> docker exec -i goblinshift-api-1 gs-admin revoke-key --key <public_id antigo>
rm chave.txt chave.err
```

O `public_id` antigo é a parte de 16 dígitos depois de `gsk_` na chave anterior e fica registrado no `chave.err` da rotação anterior. Sem nenhum dos dois, ele aparece na lista de chaves da página `/acesso`, numa sessão da conta de teste. Revogue só depois que a rodada manual passar. Se o container tiver outro nome, ache-o com `ssh root@<vps> docker ps --filter name=api`.

Depois, atualize a data neste parágrafo e no cabeçalho do workflow.

As fixtures do Image Forge, do Detox, do PDF Press e do Media Mill saem de `uv run python -m scripts.e2e_fixtures <receita> <dir>`, sem baixar nada e com os mesmos bytes a cada execução (os vídeos do Media Mill exigem o FFmpeg completo no `PATH`, como os testes), junto com o `expected.json` que `scripts/e2e_check_package.py` confere no ZIP baixado só com a biblioteca padrão do host. `POLL_LIMIT` (padrão 150, a cada 2 s) aumenta a espera por execução. `./scripts/measure-image-forge.sh` mede o pior caso do Image Forge (100 JPEGs de 24 MP com miniaturas, ~430 MiB) e só passa se couber numa tentativa ([ADR 018](docs/adr/018-pillow-na-imagem-do-executor.md)).

Em desenvolvimento, o worker roda a receita num subprocesso do próprio container, sem gVisor (`GS_RUNNER=local`, em `compose.override.yaml`), com o FFmpeg mínimo copiado da imagem do executor. Em produção só existe o `executor-ctl` do host, que cria um container gVisor por tentativa com a imagem fixada na Run (`GS_EXECUTOR_IMAGE`, por digest); o worker e a manutenção recusam subir com o Runner local ([ADR 016](docs/adr/016-runner-local-na-vps-ate-a-fatia-4.md), substituído na fatia 4).

## Estrutura

```text
src/goblinshift/
  entrypoints/       API (/api/v1), processos gs-worker e gs-maintenance, CLIs gs-admin, gs-csv-janitor e gs-export-openapi
  platform/          configuração, banco, telemetria e compatibilidade de schema
  processing/        receitas (csv_janitor/, image_forge/, downloads_detox/, pdf_press/, media_mill/), empacotador e executor
  runs/              ciclo de vida da execução: aceitação, fila, fencing, worker, manutenção
  files/             storage, uploads, artefatos, usos, transferências e retenção
  catalog/           receitas e versões publicadas, schemas e defaults
  identity/          contas e chaves de API
  presets/           presets privados da conta, com revisão (criar, listar, substituir, excluir)
  webhooks/          endpoints assinados (HMAC-SHA256), criptografia AES-256-GCM, anti-SSRF e despachante
migrations/          Alembic (expand/contract)
docker/              imagens da aplicação, do executor e do Nginx com a SPA; OpenTelemetry Collector
deploy/              provisionamento da VPS, gVisor, publicação pelo Coolify, backup do banco, SLOs e alertas e teste de aceitação do ambiente
web/                 interface React (Vite + TypeScript); src/api é o único ponto que fala com a API
```

## Builds Docker e arquitetura

Use `make image` para construir e verificar imagens **nativas do daemon Docker ativo**.
O comando ignora uma seleção antiga em `DOCKER_DEFAULT_PLATFORM`; não fixa o projeto em AMD64 ou ARM64.

`make image-release` exporta arquivos em `.docker-artifacts/` com **linux/amd64 e linux/arm64**,
sem carregar uma imagem estrangeira sobre a tag local. `IMAGE_TAG=...` escolhe a tag dos artefatos.

Para builds personalizados, use `scripts/docker-build.sh local -f CAMINHO -t IMAGEM CONTEXTO`.
Para publicar quando autorizado, use `scripts/docker-build.sh publish -f CAMINHO -t REGISTRY/IMAGEM CONTEXTO`;
o comando verifica as duas plataformas no registry. Não substitua estes comandos por um build
AMD64 com `--load` no Mac: para uma entrega offline, use o modo `oci ARQUIVO.tar`.
A verificação isolada é `scripts/docker-build.sh check IMAGEM` (local) ou `published REGISTRY/IMAGEM` (release).
Para a pilha local, `make up` também seleciona a arquitetura nativa.
