# Observabilidade — revisão independente da composição documental

Data: 04/12/2026. Revisão de contrato, completude executável e consistência do desenho e dos quatro planos congelados. Parecer documental: não constitui execução de produto, teste de runtime ou autorização externa.

## Identidade revisada e corrente

A revisão integral inicial abrangeu o desenho SHA-256 `d88d1c05229f31d1458eda791b29c76d249e73d4e454badb5828dc449b1d3ff0` e os quatro planos abaixo; os cinco hashes permaneceram estáveis antes/depois daquela leitura. O adendo factual ao final registra a conferência incremental posterior. O manifesto corrente é:

| Documento | SHA-256 corrente conferido |
| --- | --- |
| [Desenho](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/specs/2026-12-04-observabilidade-design.md) | `c70474d113e8e273ac16032328069dc6beb3c78bb7cf280eb951b4ef70e7c5b4` |
| [Plano geral](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/plans/2026-12-04-observabilidade.md) | `190c44f393d272552f1c1c0d7307b6231c3cc86ec3ef506a7eb286198647e1a8` |
| [Collector](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/plans/2026-12-04-observabilidade-collector.md) | `8c18a43b10b3f287e09818f9cad30986bfc3843506daad89491450e00580cc01` |
| [Cliente/API](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/plans/2026-12-04-observabilidade-cliente.md) | `598c10e0860dcfec30ddbfb854fb748123371cad08543f664ff9a2593715577b` |
| [CI](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/plans/2026-12-04-observabilidade-ci.md) | `d454aa1591a438f575b34ac650fed9bb1601d39ccc4e7864d88d9211d50bd8e6` |

O HEAD `4471694f84f8f07ed85f786f2180b8831bd1eba5` é a base declarada nos documentos; o objeto deste parecer é o manifesto acima, sem presumir commit ou comportamento implementado.

## Conformidade

**Aprovado no alcance documental. Nenhum achado material.**

| Decisão confirmada | Cobertura prevista conferida |
| --- | --- |
| Diagnosticar falha, lentidão e conclusão por cenários concretos | Plano geral, linhas 110–121; Collector, linhas 81–98; cliente, linhas 147–158: cenários, correlação e provas de resultado/erro distinguem teste sintético, integração e produção. |
| Eventos obrigatórios de envio, processamento e obtenção de resultado no navegador | Cliente, linhas 43–67 e 126–145: contrato fechado, relógio observado, classificação de falha/rejeição/cancelamento e segmentos parciais, sem evento por polling/render. |
| Baseline antes da taxa e preservação dos eventos principais | Collector, linhas 100–161: baseline integral; ramo T4 condicionado a déficit atribuível; comparação 100/75/50/25 após baseline; maior retenção válida; essenciais/desconhecidos fora do sampler; déficit não resolvido permanece pendente. |
| Falha de exportação analítica da CI não altera gates | CI, linhas 20–23 e 103–123; geral, linhas 127–135: sem dependência externa no healthcheck, sem alteração de conclusões, skips ou checks obrigatórios. |
| Coleta da CI na VPS, main e Collector privado | CI, linhas 18–21 e 39–65: fonte/repositório/evento/tentativa validados, rede interna, destino fixo, credenciais por arquivo e metadados permitidos. |
| Download nativo com disponibilidade/início no navegador e transferência no servidor | Cliente, linhas 59–64, 141–145 e 157: início parcial de zero ms, sem inferir sucesso, duração de transferência ou gravação em disco a partir do clique. |

Privacidade e autorização permanecem consistentes: cliente não controla identidade, `main` ou SLO; ownership precede emissão; payloads brutos e campos livres não são persistidos; correlação do request ID relatado inclui `user.hash`; não há abertura pública de OTLP nem autorização de ativação inferida de Markdown. Conferência: desenho, linhas 39–51 e 93–138; cliente, linhas 19–27 e 58–67; CI, linhas 18–24 e 41–65.

## Qualidade

**Aprovado no alcance documental. Nenhum achado material de contrato, passo impossível ou lacuna executável que exija correção antes da próxima etapa autorizada.**

- **Interfaces e autoria:** plano geral, linhas 46–106, distingue quatro implementadores em ondas, áreas exclusivas e cessão de arquivos compartilhados. Cliente, linhas 69–88 e 108–134, define DTO, receptor, transporte e observações; CI, linhas 67–101 e 125–130, define a sequência D1→D2→D3, estado de retomada e transporte; Collector, linhas 61–66 e 142–151, define harness e candidatos. A integração CI consome a fixture real mediante transferência de contrato, sem exigir escrita concorrente.
- **Caminhos:** conferidos por existência os alvos existentes de API/Web, fixtures, testes/gates, manifests, scripts e referências locais necessários ao plano. Os módulos/rotas/testes declarados novos ainda não existem, conforme esperado. O recibo futuro `2026-12-04-observabilidade-verificacao.md` é evidência de encerramento, não dependência de construção.
- **Orçamento CI:** a soma dos serviços contínuos foi recalculada diretamente de `app.json` e `infra.json`, seguindo a exclusão dos serviços `restart="no"`: `2496 + 64 = 2560 MiB`, igual ao gate de `tests/test_coolify_resource_limits.py:33`. Desenho, linha 130, e CI, linhas 45 e 107–110, concordam em 64M, RSS máximo de 42 MiB, ensaio adversarial na imagem real, ausência de OOM/restart e proibição de ampliar teto ou reduzir outro serviço. A soma estática não é prova de capacidade da VPS.
- **Estado, limites e erro:** CI, linhas 47–65 e 85–110, limita corpo/complexidade JSON, chamadas, paginação e estado; separa cursor de descoberta e ack; preserva pendentes em crash/saturação; distingue retry de quarentena. A reserva de filesystem de 96 MiB é explicitamente um orçamento sujeito a medição, sem alegar cap de pico de journal.
- **Critérios verificáveis:** Collector, linhas 87–98 e 153–159, compara IDs/atributos/SLIs, chegada tardia, pressão, 503 e ACK perdido; os valores `(6,2)`, `(6,3)`, `(8,3)` e `(2,1)` conferem com `tests/openobserve/test_sql.py:79`, `:97`, `:116` e `:132`. Cliente, linhas 98–101 e 122–157, cobre bytes/chunks, auth/CSRF/ownership, cota, sessão, falhas e efeitos no produto. Geral, linha 117, exige nova verificação de capacidade para o volume agregado de cliente/CI.

## Evidências e limites

- **Concluído:** leitura dos cinco documentos por `nl -ba`/`sed`; buscas locais por `rg`/`rg --files`; conferência de existência com `test -f`/`test -e`; SHA-256 com `shasum -a 256`; cálculo somente de JSON dos manifests por Python stdlib isolado (`python3 -I -S`). Também foram lidos trechos pontuais de scripts, Dockerfile, contratos e testes existentes para comprovar referências.
- **Corrigido durante a inspeção:** uma chamada de leitura usou a variável especial `path` do zsh e impediu seus comandos finais de serem encontrados. A chamada foi repetida com `GS_AUDIT_FILE`, com saída concluída; não houve escrita de produto nem alteração persistente de ambiente. As localizações efetivas são `docker/app.Dockerfile` e `web/.nvmrc`.
- **Não executado:** bootstrap, instalações, código de produto, testes unitários/integrados/E2E, lint, migrations, build, benchmark, serviços, CI remoto e produção. Os comandos com checkboxes continuam planejados; não são resultados deste parecer. RSS de 42 MiB, OOM, duração, privacidade em runtime e ganhos de sampling ainda exigem suas provas previstas.
- **Preservação/limpeza:** somente este relatório foi escrito por este revisor nesta etapa. Nenhum ambiente, cache ou gerado reconstruível foi criado; nenhuma limpeza de recursos compartilhados foi iniciada. Este parecer permanece como evidência sob responsabilidade do coordenador. Mudanças nos cinco hashes exigem revisar novamente o alcance invalidado.

## Adendo factual — 04/12/2026

**Conferência incremental concluída, sem achado material.** Leitura limitada ao parágrafo factual da linha 25 do desenho e à identidade dos cinco documentos. Desenho corrente: `c70474d113e8e273ac16032328069dc6beb3c78bb7cf280eb951b4ef70e7c5b4`; os quatro planos conservam exatamente os hashes da revisão integral inicial.

A linha 25 agora distingue **47 entradas no status resumido inicial** de uma contagem recursiva de arquivos e informa sua preservação. Isso corresponde ao resultado da comparação `planning_init_0` versus status final comunicado pelo coordenador: 47 entradas anteriores, nenhuma ausente; a contagem anterior de 49 foi corrigida. Esta conferência não reexecutou aquela comparação histórica e não transforma entradas de diretório em quantidade de arquivos. O recibo de verificação do coordenador registra a evidência da preservação.

O mesmo parágrafo distingue a consulta pública de GitHub realizada para o plano CI da revalidação de deploy, gates remotos ou produção. O esclarecimento não amplia autorizações nem constitui prova operacional. Os pareceres documentais de conformidade e qualidade acima permanecem aplicáveis, com a referência preservada ao desenho da revisão integral; este adendo não é nova rodada de arquitetura nem teste de runtime. Nesta conferência, somente este relatório foi atualizado; nenhum gerado ou ambiente novo foi criado.
