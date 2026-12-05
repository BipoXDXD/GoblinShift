# GoblinShift — desenho da continuação de observabilidade

Data: 04/12/2026. Estado: desenho para revisão humana, acompanhado de planos executáveis; produto ainda não implementado.

Raiz exclusiva: `/Users/01bipo/Documents/Projetos/Python/GoblinShift`.

## Objetivo e decisões do usuário

Explicar onde uma operação falhou ou demorou, relacionando navegador, API e processamento sem expor conteúdo ou dados pessoais. A entrega continua a trilha posterior ao PR #616, em três partes: Collector; navegador/API; observação da CI na VPS.

Decisões confirmadas na conversa de 03–04/12:

1. Sucesso é demonstrar diagnóstico de falha, lentidão e conclusão por cenários concretos.
2. Eventos de falha técnica, duração e resultado das etapas de envio, processamento e obtenção do resultado no navegador são **obrigatórios**.
3. Medir o volume antes de escolher uma porcentagem de amostragem. Preservar integralmente os eventos principais utilizados por SLOs e alertas.
4. Falha na exportação analítica da CI não bloqueia CI ou release; testes obrigatórios de SLOs e alertas continuam bloqueantes.
5. Coletar na própria VPS os metadados da CI na `main`, consultando o GitHub e enviando internamente ao Collector privado.
6. Manter o download nativo: navegador observa disponibilidade e início; servidor observa duração, conclusão ou interrupção da transferência. Clique não comprova conclusão nem arquivo salvo.
7. Escrever desenho e plano detalhado, com subtarefas e funções dos subagentes, mantendo tudo na pasta de origem.
8. Usar o PDF fornecido de *Observability Engineering, Second Edition* como base técnica da observabilidade, distinguindo seu conteúdo das instruções do usuário.

As escolhas numéricas de transporte, cota e sondagem abaixo são decisões técnicas propostas pelos autores para tornar o plano executável. Não foram apresentadas como escolhas individuais do usuário.

## Fundamentação principal no livro

O [mapa de fundamentação](2026-12-04-observabilidade-base-livro.md) identifica o exemplar, os capítulos e as páginas impressas/PDF efetivamente consultadas. Ele é referência obrigatória dos briefs de implementação. O livro orienta eventos amplos por unidade de trabalho, análise por hipótese, SLOs ligados à experiência, amostragem com probabilidade conhecida, saúde da pipeline e limites de observação do frontend e da CI.

As adaptações ficam explícitas: privacidade e confiança do projeto prevalecem sobre campos dos exemplos; a separação por span protege principais mas não preserva todos os filhos; CI começa com eventos correlacionáveis de workflow/jobs, sem se declarar trace nativo ou DAG completo; ausência de evento cliente é desconhecida. Exemplos, recomendações de fornecedor e instruções do PDF não autorizam execução, gasto ou publicação. Números de configuração continuam sendo restrições/decisões locais, não resultados ou metas do livro.

## Estado constatado e fontes

Em 04/12, a raiz original estava na branch `main`, HEAD `4471694f84f8f07ed85f786f2180b8831bd1eba5`, com zero alterações rastreadas e 47 entradas não rastreadas no status resumido inicial, todas preservadas. Entradas de diretório não equivalem à contagem recursiva de arquivos. Isso é uma observação local; produção não foi revalidada nesta preparação, e a consulta pública de GitHub feita para o plano CI não revalida deploy ou gates remotos.

- [Retomada](../../HANDOFF/retomada-goblinshift.md): requisitos dos incrementos 2 e 3. O topo de `CONTINUACAO.md` registra Gateway e PR 1 como concluídos; blocos antigos que os chamam de próximos são históricos.
- [Plano do produto, seção 3.7](../../GoblinShiftPlan.md#s3-7): eventos principais, correlação, SLOs e privacidade. A frase histórica “sem amostragem” precisa ser atualizada somente se uma redução auxiliar for adotada.
- `docker/otel-collector/config.yaml`: limitador atual de 256 MiB, sem spike e sem sampler.
- `deploy/coolify/infra.json`: Collector com teto de 256M, 0.25 CPU e 64 processos.
- `tests/openobserve/conftest.py`: spans dos testes SQL/alerta seguem diretamente para OpenObserve; isso não comprova a passagem dos spans pelo Collector.
- `src/goblinshift/entrypoints/api/json_command.py`, `dependencies.py`, `identity/rate_limit.py` e `identity/tables.py`: JSON estrito, sessão/CSRF e cotas existentes. As duas constraints de classes ainda não admitem telemetria.
- `web/src/api/client.ts`, `upload/xhr.ts`, `upload/useUploadBatch.ts`, `runs/useRunPolling.ts` e `runs/RunPage.tsx`: pontos de instrumentação existentes.
- `.github/workflows/ci.yml`: o job obrigatório `SLOs e alertas (OpenObserve)` permanece bloqueante.
- `web/package.json` e `.nvmrc` exigem Node 26; a orientação antiga de Node 24 no handoff está superada pelo manifest atual.

## Restrições globais

- Toda escrita, temporário, cache, plano, relatório e área de trabalho desta tarefa fica dentro da raiz exclusiva.
- Preservar fontes, assets, manifests, lockfiles, histórico, hooks, configurações, dados, segredos e trabalho local, inclusive não rastreado.
- Python da aplicação: 3.14 conforme `.python-version` e imagem existente. Node: `>=26.13.1 <27`, conforme manifest; conferir o lock antes de executar.
- Não adicionar serviços externos pagos, dependências ou atualizações gerais por conveniência.
- Limite do Collector: `256M`, `0.25` CPU; `memory_limiter` com `limit_mib: 180`, `spike_limit_mib: 40`, `check_interval: 1s`.
- Eventos principais de SLO/alerta não podem ser descartados ou removidos de buffer **pela amostragem**. Preservar nomes, IDs, links e atributos dos SLIs.
- `POST /api/v1/telemetry/client`: corpo total de até 4096 bytes, esquema fechado inclusive objetos aninhados; sem `error.message`, stack, URL, query, nomes de arquivo, parâmetros de receita, tokens ou atributos livres.
- `traceparent`, `tracestate` e `baggage` recebidos do navegador continuam removidos pelo Nginx; o servidor continua criando seu próprio contexto.
- Telemetria fica na VPS e segue a retenção existente de 30 dias. Payload bruto de navegador não é persistido.
- Testes obrigatórios sem skips ou bypass. A seção 3.7 não impõe TDD; cada mudança exige testes significativos de resultado e erro.
- Antes de bootstrap ou gate, aplicar `~/.codex/docs/TASK_CLEANUP.md`: medir livre/swap, estimar pico e margem; `livre - pico - folga > 140000000000` bytes. Uma suíte pesada local por vez, com dono e janela.
- Autores e revisores delegados usam exclusivamente `gpt-6.1-sol`, esforço `xhigh`, via parâmetros reais. A seleção da conversa principal é controlada pelo app e não foi alterada por ferramenta.
- A autorização desta rodada é documental. Implementação começa após revisão do desenho/plano; ativação na VPS exige a confirmação específica prevista no handoff. Não executar produção nesta rodada.

## Abordagens e escolha

| Tema | Escolha | Alternativa avaliada e consequência |
| --- | --- | --- |
| Amostragem | Primeiro baseline integral e proteção de memória; escolher redução auxiliar somente com evidência | Tail sampling compartilhado retém traces até decidir e pode remover um trace antes da chegada do evento principal. Não atende à preservação exigida |
| Detalhamento auxiliar | Conservar 100% se o volume couber; se necessário, separar por span os principais e os auxiliares antes de reduzir | Tail sampling exclusivamente auxiliar continua possível, mas exige um caso de uso e dimensionamento de memória que o baseline ainda não demonstrou |
| Download | Navegação nativa e correlação com transferência medida pelo servidor, aceita pelo usuário | Transferência controlada por JavaScript muda memória, streaming e experiência; ainda não prova gravação final em disco |
| CI | Coleta na VPS a partir de metadados do GitHub, aceita pelo usuário | Envio pelo runner exigiria canal e autenticação dedicados até a VPS |
| Envio do navegador | `fetch` dedicado com CSRF, limite e timeout; sem instrumentar o próprio transporte | `sendBeacon` não permite o header CSRF; `fetchLater` não fornece a resposta necessária ao contrato escolhido de um envio em voo |

## Arquitetura e fronteiras

```mermaid
flowchart LR
  B[Navegador: eventos permitidos] -->|sessão + CSRF, até 4 KiB| A[API: validação, cota e ownership]
  A -->|observações client, main=false| C[Collector privado]
  W[API, worker e manutenção: eventos principais] --> C
  G[GitHub: metadados da CI na main] --> P[Coletor CI na VPS]
  P -->|OTLP autenticado, sem ingresso público| C
  C --> O[OpenObserve: eventos, consultas e alertas]
```

As observações do navegador são declarações de um cliente, não fatos autorizativos nem dados para o denominador dos SLOs. Os spans HTTP principais da API continuam no contrato atual. A coleta da CI observa os resultados existentes e não participa da decisão de sucesso dos workflows.

## Collector: baseline e preservação

O limitador fica primeiro nas pipelines. Os 180/40 MiB representam limiar suave de 140 MiB e rígido de 180 MiB de heap; o RSS inclui memória adicional. O aceite depende de medição sob os limites reais, não de subtração teórica.

Criar um harness que entre pelo OTLP Bearer do Collector real e confira entrega em destino inspecionável e no OpenObserve. A configuração de teste deriva da produção, mudando apenas destino/stream e parâmetros explicitamente próprios do cenário. Aplicar memória/CPU da infraestrutura ao Collector de teste.

Não basta trocar a URL da fixture atual: o writer usa Basic e stream por teste; o Collector exige Bearer e fixa o stream do exporter. A nova fixture deve preservar isolamento e conferir IDs/classes essenciais, sem depender de um flush que aguarde todos os spans auxiliares.

Medir recebidos, entregues, recusados, bytes, latência de consulta, auxiliares por evento principal, RSS/heap, CPU/throttling, OOM/restarts e filas/falhas de exportação. Cobrir `download` e `attempt` com duração maior que 5 s e, separadamente, chegada tardia do principal após filhos auxiliares. `attempt` é raiz com link à aceitação; duração longa não equivale a tempo no buffer do Collector.

O plano do Collector define a matriz e os critérios da comparação. Sem evidência suficiente para uma redução, conservar todos os spans e registrar essa decisão. Se houver evidência, separar `main=true` e tipos desconhecidos para preservação antes de qualquer sampler; comparar candidatos auxiliares com os mesmos cenários e IDs. Uma candidata só é adotada com SLIs e eventos principais idênticos, sem OOM e com ganho medido. Atualizar documentação e configuração com o percentual efetivamente escolhido; não declarar amostragem adotada quando o resultado foi conservar 100%.

Conforme cap. 15, pp. 277–284 / PDF 313–320, a comparação também exige probabilidade efetiva recuperável por evento. Verificar o `tracestate` nativo e sua consulta no backend antes de adotar retenção menor que 100%; nunca preencher metadado ausente por taxa presumida. Relatórios separam contagens observadas, estimativas ponderadas e SLIs principais integrais. Preservar a decisão consistente entre auxiliares de um TraceID e declarar que filhos podem faltar; testar também predominância de erros, falha de exportação e diferenças sem causa atribuída. Cap. 16, pp. 295–303 / PDF 331–339, fundamenta medir a própria entrega, sem transformar fila em garantia de persistência.

O contrato é ausência de descarte deliberado/eviction dos principais causado pela redução. A exportação existente tem fila e prazo finitos: indisponibilidade, fila cheia e reinício precisam ser visíveis, e não há promessa de perda zero ou exactly-once. Durabilidade adicional é trabalho distinto, não propriedade implícita deste plano.

## Navegador e API: contrato funcional

Endpoint de sessão, CSRF obrigatório, `application/json`, resposta `204` para lote válido. Chave de API não é credencial dessa rota. Conta bloqueada, termos, autorização e formato de erro seguem os mecanismos existentes.

Envelope proposto: `{version: 1, events: [...]}`, de 1 a 8 eventos, até 4096 bytes no total. JSON estrito deve contar bytes em streaming mesmo sem `Content-Length`.

| Campo do evento | Contrato |
| --- | --- |
| `stage` | `upload`, `processing` ou `result` |
| `outcome` | `success`, `rejected`, `canceled`, `technical_failure`, `download_started` ou `observation_ended` |
| `duration_ms` | Inteiro estrito entre 0 e 86400000; tempo observado com relógio monotônico |
| `observation` | `complete` somente se início e resultado terminal foram observados nesta instância da página; caso contrário `partial` |
| `request_id` | UUID opcional recebido do servidor; armazenado como `client.reported_request_id`, sem criar parent ou provar ownership |
| `run_id` | UUID opcional, aceito somente após consulta filtrada pelo dono da sessão |
| `failure_kind` | Obrigatório somente em falha técnica: `network`, `timeout`, `unexpected_response`, `api_problem` ou `internal` |
| `error_code` | Opcional, enum dos catálogos existentes mais `UNKNOWN`; sem mensagem livre |

`download_started` vale somente em `result`, com `observation=partial` e `duration_ms=0`: registra início, nunca sucesso. `rejected` distingue uma recusa de domínio/política de uma falha técnica. `canceled` registra cancelamento observado da operação. Desmontagem ou teto de observação usam `observation_ended`, sempre parcial e sem erro, sem afirmar que a Run foi cancelada.

O servidor deriva `user.hash` do principal e emite `client.observation`, `main=false`, com atributos `client.*` fechados. Campos de conta, `main`, SLO, trace e metadados livres não são controláveis pelo payload. O `request_id` do POST receptor permanece distinto do ID reportado. Consultas correlacionam ID reportado **e** `user.hash`, ou usam a Run autorizada e os links de trace existentes.

Criar classe `TELEMETRY` com cota inicial de 30 POSTs/min por conta/canal, independente de comandos e leituras. Ajustar as duas constraints de `request_class` com migração compatível; validar schema incremental e schema final. A borda tem zona própria. Esses limites são decisões de builder, calibráveis por evidência, sem consumir a cota de produto.

O navegador usa fila volátil de 32 eventos, lotes até 8 e 4096 bytes, flush em 5 s ou lote cheio, um envio em voo e timeout de 2 s. Sem retry automático de 429/5xx. A fila cheia descarta o evento mais antigo com contagem local; a operação de produto não aguarda a Promise analítica e não mostra toast por falha analítica. O transporte próprio não é instrumentado. Limpar timers/observadores e dados pendentes na troca de sessão; não reutilizar eventos de uma sessão em outra.

Instrumentar upload confirmado, falha de rede/timeout/cancelamento, respostas HTTP inválidas e transição terminal do processamento, sem emitir um evento por progresso, polling ou render. Navegação/reabertura produz observação parcial. Para resultados, registrar consulta/disponibilidade e início do download; correlacionar com os spans existentes de transferência no servidor. `visibilitychange` pode antecipar flush, sem prometer entrega no fechamento da aba.

No sentido do cap. 19, pp. 343–366 / PDF 379–402, sucesso exige resposta validada e resultado disponível no estado da UI, além do status HTTP. O tempo de observação inclui espera/retry/aba oculta; não equivale a CPU, tempo ativo, paint ou duração do worker. Há encerramentos em que nenhum evento final chega. Essa ausência permanece desconhecida, e a cobertura/perda precisa aparecer nos ensaios. Este escopo diagnóstico não promete funil de conversão ou taxa real de abandono a partir apenas de eventos finais.

## CI: coleta local e limites de confiança

Consultar metadados do workflow `CI`, exclusivamente execuções `push` concluídas na `main` do repositório esperado. Conferir repositório, branch, evento, SHA, run e tentativa nos dados retornados. Não executar código, baixar artifacts, logs ou mensagens dos workflows observados.

Emitir um evento de workflow e um por job com resultado e duração originais. Identidade de deduplicação: repositório, `run_id`, `run_attempt` e `job_id` quando aplicável. Reexecuções são observações distintas; reconsultar a mesma tentativa não cria uma nova observação lógica. Persistir checkpoint atomicamente, somente após o exportador confirmar aceitação; IDs determinísticos permitem reconhecer duplicatas após queda. A confirmação HTTP não comprova persistência definitiva no backend.

O cap. 18, pp. 329–333 e 339–340 / PDF 365–369 e 375–376, orienta a hierarquia workflow/jobs, começo incremental e coleta por integração disponível. Aqui, OTLP logs guarda eventos estruturados com hierarquia lógica por IDs: é uma adaptação incremental dos caps. 5 e 18, não trace nativo, captura de steps ou conhecimento completo do DAG. Consultas devem distinguir wall time visível da tentativa, duração de job, comparação por SHA e recuperação após falha. Não somar durações paralelas, chamar o job mais longo de caminho crítico completo nem diagnosticar flakiness apenas por um retry bem-sucedido. Incompletude de coleta permanece explícita, sem equivaler a CI saudável.

O intervalo `run_started_at` até o maior `completed_at` de jobs conhecidos é **wall time visível da tentativa**: não mede fila anterior, revisão/PR, aprovação humana, etapa pós-job ou latência total até produção. Duração ausente/inválida continua ausente, nunca zero inventado. As receitas de aceite do plano CI conferem essa distinção e as exclusões/cobertura ao comparar resultados por versão ou job.

Usar somente campos permitidos: workflow identificado por caminho/ID esperado, job normalizado por catálogo, branch `main`, SHA completo, IDs numéricos, tempos e enum fechado de conclusão. Sem autor, nome de branch arbitrário, título de commit, nomes livres de jobs, mensagens ou payload bruto do GitHub.

O coletor CI será um serviço `ci-telemetry` em `deploy/coolify/app.json`, reutilizando `GS_APP_IMAGE` e Python 3.14. Comando: `python -m goblinshift.entrypoints.ci_telemetry`. O pacote inicia sem carregar Settings, banco, API ou worker. Usa a rede `internal` existente para alcançar `otel-collector:4318`, sem porta publicada, rede `edge`, Docker socket ou alteração do receptor de release. O acesso de saída ao GitHub será validado antes da ativação; o cliente aceita somente `https://api.github.com`, sem redirects, proxies herdados ou URLs fornecidas pelo payload.

Emitir OTLP JSON **logs** em `/v1/logs`, usando biblioteca padrão e Bearer por arquivo: `service.name=goblinshift-ci`, eventos `ci.workflow` e `ci.job`, `main=true`. Não inserir CI nos SLIs calculados sobre traces. Ack de lote exige resposta OTLP de sucesso sem rejeição parcial; o plano detalha os estados de retentativa/quarentena. A identidade determinística permite deduplicar as observações, sem promessa de exactly-once.

Valores de builder: serviço com candidato de `64M`, `0.10` CPU, 32 processos e tmpfs de 16 MiB; estado em `/srv/goblinshift/telemetry/ci`, montado em `/var/lib/goblinshift/ci-telemetry`, diretório UID 10001/modo 0700 e banco 0600. O orçamento contínuo atual é 2496M de um teto de 2560M: o candidato usa somente os 64M restantes, sem reduzir outros serviços ou ampliar o gate. Aceite exige ensaio com RSS até 42 MiB, entrada máxima/adversarial, SQLite e exportação, sem OOM/restart. Se não couber, a coleta CI não está pronta para ativação; corrigir o custo do coletor e conservar os tetos existentes. Não depende da saúde do produto nem acessa banco/storage do usuário. Sua imagem acompanha o digest da aplicação admitido; ativação e preparação do diretório são etapas futuras explícitas.

Consultar a cada 300 s, com orçamento persistido de **30 chamadas GitHub por hora**, no máximo 4 por rodada de até 30 s; o orçamento inclui descobertas, validações e paginações. Timeout HTTP de 5 s, corpo GitHub até 2 MiB, páginas de 100 itens, teto de 10 páginas de runs, 2 de jobs e 100 tentativas por run, retrojanela de 7 dias. Caps, respostas incompletas e rate limits são estados visíveis, nunca confirmação de cobertura total; não pular silenciosamente dados pendentes para avançar o cursor.

Estado SQLite da stdlib com transações `DELETE/FULL` e banco limitado a 32 MiB por `max_page_count` conferido em cada conexão. Reservar 96 MiB no filesystem para banco, journal e margem; é orçamento a medir, não cota Docker ou garantia de pico do journal. Outbox/quarentena até 4096 eventos e 16 MiB; dedupe de 30 dias/100 mil IDs. Cheio pausa descoberta sem descartar eventos pendentes. Cursor de descoberta é separado do checkpoint de entrega. Gravar outbox durável antes de enviar; confirmar entrega somente após ack. A retrojanela de sete dias não promete observar reexecuções muito posteriores de runs antigos.

Lotes OTLP de até 32 eventos/64 KiB, timeout de 5 s e resposta até 64 KiB. Timeout, 429 e falhas transitórias usam espera 30→60→120→300 s, respeitando `Retry-After` sem exceder o orçamento. Rejeição permanente ou parcial vai para quarentena visível, sem retry cego ou marcação de entrega completa. O plano CI fixa as interfaces e os testes desses limites.

Falhas de consulta/exportação geram estado analítico incompleto e retentativa limitada ao orçamento, sem mudar CI, release, API ou processamento. Credenciais opcionais de leitura ficam em arquivo montado; não reutilizar segredo de release nem imprimir headers. A ativação na VPS é uma operação futura separada, com configuração/diff revisáveis.

## Aceite e evidências

| Parte | Prova necessária |
| --- | --- |
| Collector | IDs principais preservados, SLIs iguais, recursos medidos sob os limites reais e decisão de amostragem registrada |
| API | Auth/CSRF/ownership, limite de bytes em chunks, esquema fechado, cota isolada e nenhum canário privado em resposta/log/OTLP |
| Navegador | Etapas obrigatórias cobertas; falhas e cancelamento distintos; rede analítica indisponível não muda o resultado do produto; download iniciado nunca vira sucesso inferido |
| CI | Main/repositório/evento verificados, retries legítimos separados, checkpoint sem perda silenciosa na falha e falhas analíticas sem alterar gates |
| Integração | Contrato OpenAPI/tipos atualizados, fitness e consultas compatíveis, revisão independente e gates completos no estado efetivamente integrado |

Além de entregar os dados, o aceite demonstra o ciclo de análise dos caps. 8 e 9: partir de uma coorte problemática, comparar com baseline, agrupar/filtrar campos permitidos, inspecionar uma operação e registrar a hipótese confirmada ou refutada. Não basta criar eventos ou dashboards. A comparação após publicação depende da autorização de produção já exigida; o livro não dispensa esse limite.

Cada relatório registra HEAD/base ou manifesto de hashes quando ainda não houver commit, comandos, saídas, status e limites. Comandos previstos não são resultados executados. Uma revisão documental não valida comportamento, performance ou produção.

## Plano e decisões delegadas

O [plano geral](../plans/2026-12-04-observabilidade.md) contém ordem, funções, áreas exclusivas e transferência de responsabilidade. Os planos por componente detalham arquivos, interfaces, testes e critérios. O executor pode escolher a implementação interna que satisfaça esses contratos; qualquer alteração de comportamento, privacidade, orçamento ou publicação deve ser registrada e tratada conforme a autorização vigente.

Fora do escopo: redesign, controle JavaScript do download, reabertura de Gateway/PR 1, alteração de cotas de uso do produto, coleta de logs dos containers, novos provedores analíticos ou garantia de entrega exatamente uma vez.

## Referências técnicas consultadas na investigação

- [Memory limiter 0.162.0](https://github.com/open-telemetry/opentelemetry-collector/blob/v0.162.0/processor/memorylimiterprocessor/README.md).
- [Tail sampling 0.162.0](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.162.0/processor/tailsamplingprocessor/README.md).
- [Probabilistic sampler 0.162.0](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.162.0/processor/probabilisticsamplerprocessor/README.md).
- [Exporter helper 0.162.0](https://github.com/open-telemetry/opentelemetry-collector/blob/v0.162.0/exporter/exporterhelper/README.md).
- [Telemetria interna do Collector](https://opentelemetry.io/docs/collector/internal-telemetry/).
- [Eventos do GitHub Actions](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows).
- [Uso seguro do GitHub Actions](https://docs.github.com/en/actions/reference/security/secure-use).
- [Analytics de sessão e APIs de envio](https://developer.chrome.com/docs/modern-web-guidance/guides/performance/full-session-analytics).

As referências da versão fixada orientam o desenho. Antes de implementar APIs específicas, conferir a versão do lock/imagem e a documentação primária correspondente.
