# Observação da CI na VPS

O sidecar `ci-telemetry` consulta metadados públicos do workflow
`.github/workflows/ci.yml` de `BipoXDXD/GoblinShift` (repo ID `1416763346`).
Somente runs concluídos, evento `push`, branch `main` e repositório de origem
confirmado produzem eventos. PRs, outros workflows, logs, artifacts, steps,
actor, títulos e nomes livres ficam fora da coleta. Falhas desta observação
não alteram resultado, gates ou publicação do produto.

A base é *Observability Engineering, Second Edition*, cap. 5, pp. 63–64
(PDF 99–100), e cap. 18, pp. 327–341 (PDF 363–377):
[mapa do livro](../../docs/superpowers/specs/2026-12-04-observabilidade-base-livro.md),
[contrato e plano](../../docs/superpowers/plans/2026-12-04-observabilidade-ci.md).
A hierarquia workflow/tentativa→jobs e as perguntas abaixo seguem o livro.
OTLP logs é uma adaptação incremental: os IDs permitem joins, mas os eventos
não são traces nativos nem reconstituem o DAG/caminho crítico.

## Processo, limites e rede

`python -m goblinshift.entrypoints.ci_telemetry` usa Python 3.14 e somente
stdlib; `--once` faz uma rodada. O sidecar reutiliza exatamente `GS_APP_IMAGE`
da API. Não importa configuração, banco ou runtime da aplicação. CLI aceita
`--state`, `--github-token-file` e `--otlp-token-file` para ensaios isolados;
o manifesto fixa os caminhos de produção pelo padrão do programa.

O manifesto em `deploy/coolify/app.json` fixa `64M`, `0.10` CPU, 32 pids,
UID/GID `10001:10001`, rootfs somente leitura, capabilities removidas,
`no-new-privileges`, tmpfs de 16 MiB e logs locais de 2×1 MiB. Os demais
serviços somam `2496M`; o agregado passa a `2560M`, sem elevar o gate.
A admissão exige o ensaio real com RSS ≤42 MiB, sem OOM/restart.

A única rede é `goblinshift_internal`, externa ao Compose da app. Não há
porta publicada, `edge`, Docker socket, `env_file`, banco ou `depends_on`.
O cliente só consulta `api.github.com:443` com TLS verificado e só exporta
para `http://otel-collector:4318/v1/logs`, usando o segredo OTLP existente.
Não segue redirects, proxy de ambiente ou URL retornada pela API. Esses
destinos fechados no cliente não constituem firewall de egress: a ativação
precisa conferir DNS, rota e política TLS da rede Docker existente.

O healthcheck lê apenas `/proc/1/cmdline` e confirma o processo do módulo.
Não consulta GitHub, SQLite, Collector ou OpenObserve. Um processo vivo não
comprova coleta, entrega, completude ou CI saudável. O sidecar não participa
da prontidão nem das dependências dos serviços do produto.

## Polling, progresso e falhas

- Poll de 300 s após cada rodada; deadline monotônico de 30 s por rodada,
  até 4 requests GitHub e no máximo 30 requests em janela móvel de 3600 s.
  A reserva é persistida antes da chamada, inclusive validações e erros.
  Relógio regressivo não limpa esse orçamento.
- Repo e workflow são validados no primeiro uso e a cada 24 h, com cache
  persistido. A pinagem da API é `2026-03-10`. Token GitHub é opcional e não
  muda o orçamento. Saldo remoto ≤6 aguarda o reset informado ou 1 h.
- Cada I/O tem deadline do chamador de até 5 s, reduzido ao tempo restante
  da rodada. Há um worker daemon por cliente e uma única operação pendente;
  cliente ocupado recusa novo trabalho. Resolver/OS pode continuar após o
  prazo, mas o resultado tardio é descartado sem ACK local. Não se promete
  cancelamento de bytes já enviados; não começa HTTP após connect tardio.
- Varredura fixa uma janela dos últimos 7 dias e retoma a página persistida:
  até 10 páginas de 100 runs e 2 páginas de 100 jobs por tentativa. A lista
  não filtra status na API; runs que terminam durante uma varredura podem
  aparecer concluídos na varredura seguinte. Não há promessa fora de 7 dias.
- Até 256 candidatos `(run_id, attempt)` persistidos. São agendadas tentativas
  `1..run_attempt`, máximo 100. Página que excede capacidade fica pendente e
  é relida; candidatos conhecidos são deduplicados. Tentativa só é removida
  após projeção integral e enqueue durável. Jobs anteriores nunca são
  renomeados para uma tentativa nova.
- Candidato expirado/ambíguo fica retido e adiado por 1 h, sem bloquear os
  demais. Cap, janela perdida e projeção inválida registram lacuna persistida;
  uma varredura recente não apaga automaticamente a lacuna histórica.
- GitHub 403/429 aplica backoff persistido de 60/120/240/3600 s em falhas
  consecutivas, respeitando o maior `Retry-After`/reset aplicável. 401/404
  espera 1 h; transporte/5xx espera 300 s. Falha de validação espera 1 h.
  OTLP transitório usa 30/60/120/300 s e respeita `Retry-After` maior.
  Não há retry HTTP interno; os passos voltam ao loop limitado.

SIGTERM/SIGINT interrompe novas consultas/envios e encerra a espera entre
rodadas. Um envio já aceito pode ter seu ACK persistido antes da saída.
Configuração ou estado local inutilizável resulta em saída 2, com motivo
fechado. Falha externa mantém o processo e emite um `RoundReport` JSON com
contagens e motivo, sem body, token, SQL, exceção bruta ou metadados livres.

## Estado, entrega e reserva de disco

O bind `/srv/goblinshift/telemetry/ci` é montado em
`/var/lib/goblinshift/ci-telemetry`, sem criar diretório ausente. Diretório
0700 e lock/SQLite 0600; lock exclusivo impede dois pollers no mesmo estado.
SQLite usa `DELETE` journal e `synchronous=FULL`, páginas de 4096 bytes,
`max_page_count=8192` reaplicado a cada conexão (banco até 32 MiB), cache de
1 MiB e mmap desabilitado. Os limites lógicos são 4096 eventos/16 MiB de
payload, 256 candidatos e 100000 IDs incluindo outbox. Dedupe entregue
expira em 30 dias; pendências/quarentena não são descartadas por idade.
Os limites físicos/lógicos param coleta quando saturados.

Reservar 96 MiB exclusivos para SQLite+journal, além dos logs Docker. Essa
é uma reserva operacional a conferir no filesystem, não uma quota aplicada
pelo bind. `journal_size_limit` não garante teto durante uma transação.
O ensaio mede banco+journal antes de COMMIT em estado cheio e compara com a
reserva. Cota de filesystem, se necessária, depende de preparação explícita
do dono da VPS; não é demonstrada por esse teste nem por espaço livre isolado.
Disco cheio mantém checkpoint de entrega e causa diagnóstico incompleto.

Eventos `ci.workflow`/`ci.job` usam `service.name=goblinshift-ci`, `main=true`
e somente os campos fechados do contrato. Outbox é gravada antes de enviar;
lotes de até 32 eventos/64 KiB usam OTLP JSON `/v1/logs`. ACK exige 2xx,
JSON vazio válido, sem `partial_success`. Erro transitório conserva outbox;
aceitação parcial, resposta inválida ou rejeição permanente fica em
quarentena, sem ACK nem retry automático. O checkpoint entregue é alterado
em transação somente após ACK; falha/crash antes disso pode reenviar.

ACK HTTP do Collector não comprova persistência no backend, e não existe
garantia exactly-once. Duplicatas conservam `event_id` para dedupe. Não
apagar SQLite para resolver backlog; isso apaga histórico local e orçamento.
Quarentena/lacunas exigem investigação com IDs e evidência do destino;
esta versão não oferece comando automático de replay/limpeza. Um replay
manual precisa ser desenhado/revisado, preservando tentativas e evidência.

## Interpretação e perguntas de aceite

Filtrar serviço, repo, workflow e intervalo explícito ≤30 dias. Deduplicar
por `event_id`; filhos fazem join por `(repository, run_id, attempt)` e
`job_id`, nunca somente SHA/alias. Separar workflow de job no denominador.

| Pergunta | Evidência necessária | Limite |
| --- | --- | --- |
| Qual resultado teve uma versão e onde falhou? | SHA completo, run, todas as tentativas ordenadas, conclusões originais e jobs/IDs. | Ausência, skipped, unknown e falha são distintos; frequência observada não explica causa. |
| Que jobs/versões ficaram mais lentos? | Coorte attempt=1 e conclusão fixa; dia/job, n, P50/P90, nulos e SHAs/IDs. Retries e alias other separados. | Mudança observada não prova causalidade; n=1 descreve apenas aquele evento. |
| Quanto durou o workflow com paralelismo? | Uma raiz por tentativa e intervalos dos jobs; duração nula permanece nula. | Wall time visível, sem somar jobs, calcular caminho crítico ou afirmar feedback ponta a ponta. |
| Houve falha seguida de sucesso? | Histórico repository/run/SHA ordenado por attempt, transições e IDs. | Retry bem-sucedido não prova flakiness causal nem apaga a primeira falha. |
| A cobertura permite interpretar taxas? | Scan/candidatos/outbox/quarentena locais, atraso e IDs presentes no backend. | Ausência de falha/registro, processo vivo ou ACK local não comprovam completude/saúde. |

As receitas executáveis e sua prova no Collector/OpenObserve pertencem à
integração D4. Até essa prova e o ensaio de recursos serem aprovados, a
observação não tem prontidão de ativação. Não importar metas de duração ou
alertas do caso Honeycomb. Não há DAG, steps, causa de teste/flake,
CPU/I/O/cache de runner, feedback de PR ou latência até produção neste escopo.

## Preparação e ativação futuras

Os passos abaixo são para o dono da VPS após confirmação específica de
ativação; esta entrega não os executa.

1. Conferir imagem revisada, gates completos, ensaio de recursos e integração
   aprovados no SHA atual; conferir `2496M+64M=2560M` e reserva de disco.
2. Provisionar o diretório de estado com dono `10001:10001`, modo 0700, sem
   tocar outros binds. Preservar estado existente em qualquer atualização.
3. Provisionar `/srv/goblinshift/secrets/ci_github_token` modo 0400, legível
   pelo UID 10001. Arquivo vazio usa acesso anônimo. Caso necessário, usar
   token dedicado somente `Actions: read` deste repo; não reutilizar segredo
   de release, OAuth ou ampliar receiver/forced-command. Não sobrescrever
   arquivo existente nem imprimir conteúdo. Confirmar leitura do segredo
   OTLP existente pelo mesmo UID, sem revelar seu valor.
4. Validar Compose com placeholders seguros; conferir que a única rede do
   sidecar alcança o Collector privado por DNS e permite TLS ao GitHub.
   Conferir nenhuma porta/rota pública nova e nenhuma dependência do produto.
5. Subir somente o sidecar pelo procedimento Coolify autorizado, com a mesma
   imagem revisada. Conferir limites reais, UID, mounts, processo e ausência
   de OOM/restarts. Examinar `RoundReport` e os IDs locais/backend antes de
   interpretar resultados. Healthcheck isolado não encerra essa verificação.

Rollback: parar/remover somente o serviço CI pelo procedimento autorizado,
preservando SQLite, lock, segredos e evidências. Não parar API/worker,
Collector ou banco, não alterar gates e não executar `down -v`/prune. Na
retomada, usar o mesmo estado; downtime >7 dias é lacuna explícita.

## Ensaios locais

Os unitários usam transports injetados, relógio e SQLite locais. A prova real
`tests/ci_telemetry/test_resource_budget.py` é `integration` e exige janela
Docker exclusiva: constrói a imagem app por `scripts/docker-build.sh` ou usa
`GS_CI_RESOURCE_IMAGE` explicitamente preparada pelo integrador, sem pull.
Executa o mesmo loop/helpers com 100 rodadas ativas, JSON de 2 MiB com
caractere fora do BMP e limites estruturais, depois dedupe/outbox/candidatos
cheios por mais 100 rodadas. Linux `ru_maxrss` é convertido de KiB para bytes
antes da comparação com `42*1024*1024`. Cgroup peak é registrado à parte.

O teste usa volume novo, credenciais sintéticas, rede `none` e script somente
de teste montado readonly; aplica memória/CPU/pids/hardening do sidecar. Não
executa o comando de produção nem seu healthcheck dentro do probe, e usa
one-shot sem restart para observar exit/OOM. Inspeciona Docker, preserva
recibos e SQLite no basetemp da tarefa e remove só container/volume próprios.
A imagem/cache permanece com o integrador até revisão e gates concluídos.
Isso mede orçamento do workload isolado, sem demonstrar operação na VPS.

Fontes primárias da verificação: [Docker run](https://docs.docker.com/reference/cli/docker/container/run/),
[Python resource](https://docs.python.org/3.14/library/resource.html).
