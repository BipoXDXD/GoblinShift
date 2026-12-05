# Observabilidade — revisão independente da fundamentação no livro

Data: 04/12/2026. Escopo: fundamentação real no exemplar fornecido, consistência dos contratos e qualidade executável das alterações documentais. Revisor independente dos autores. Esta aprovação é documental: não comprova runtime, desempenho, privacidade em execução, CI remoto ou produção e não concede autorização externa.

## Identidade e estabilidade

Hashes SHA-256 calculados antes da leitura e após a conferência de fonte/contratos; os sete documentos permaneceram iguais:

| Documento | Antes | Depois |
| --- | --- | --- |
| [Referências](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/GoblinShiftReferencias.md) | `08e111b266f978b7ff5056d5a9b7101cc9abcaae51f6e8151b11d67bda25101a` | `08e111b266f978b7ff5056d5a9b7101cc9abcaae51f6e8151b11d67bda25101a` |
| [Base no livro](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/specs/2026-12-04-observabilidade-base-livro.md) | `d2dec63f8ee726268ee84ed496490412acd16d7899f2f1431c68a9ad949f69a9` | `d2dec63f8ee726268ee84ed496490412acd16d7899f2f1431c68a9ad949f69a9` |
| [Desenho](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/specs/2026-12-04-observabilidade-design.md) | `ba65dd039ea97f0d9db5d2bd647d3ef94641cb16dbc7a1f9bbd91acf2d183a5f` | `ba65dd039ea97f0d9db5d2bd647d3ef94641cb16dbc7a1f9bbd91acf2d183a5f` |
| [Plano geral](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/plans/2026-12-04-observabilidade.md) | `095a1c8f311053431305418f61c7ae111b7822b78698ff5be2f7d2ea5b921d5d` | `095a1c8f311053431305418f61c7ae111b7822b78698ff5be2f7d2ea5b921d5d` |
| [Collector](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/plans/2026-12-04-observabilidade-collector.md) | `46cb285b491c0e4ee32c4f15e4311d8d93118512993151671add0dfb4f5e174f` | `46cb285b491c0e4ee32c4f15e4311d8d93118512993151671add0dfb4f5e174f` |
| [Cliente/API](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/plans/2026-12-04-observabilidade-cliente.md) | `18b6590031eacb2d7f5f0dcbc6380981521e461e178e1d2437cdae68707c68ca` | `18b6590031eacb2d7f5f0dcbc6380981521e461e178e1d2437cdae68707c68ca` |
| [CI](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/plans/2026-12-04-observabilidade-ci.md) | `e6c6360c19c29b4e1e94b8faba793ac11a647b708bf362cb0737260179310029` | `e6c6360c19c29b4e1e94b8faba793ac11a647b708bf362cb0737260179310029` |

Fonte: [exemplar PDF fornecido](</Users/01bipo/Documents/Books/Dev/Observability Engineering, Second Edition.pdf>), 633 páginas físicas, 12640350 bytes. SHA-256 antes/depois: `0d75a99c51384f88f4caaa2032e8ffb5cbf955d252e2b5221370c1fa1a066e3e`. O PDF permaneceu somente leitura.

## Conferência direta da fonte

Leitura seletiva de páginas completas por `pdftotext`, não apenas dos resumos dos autores. As páginas impressas foram confrontadas com os rodapés extraídos; a Tabela 6-21 e a página impressa 110/PDF 146 também foram renderizadas e inspecionadas em memória, sem arquivo intermediário. Não houve leitura integral das 633 páginas.

| Conteúdo conferido no PDF | Páginas impressas / físicas efetivamente lidas |
| --- | --- |
| Edição, autoria, data e ISBN | Folha de rosto/copyright, PDF 7–8: segunda edição de junho de 2026, primeira publicação em 16/06/2026 e ISBN 979-8-341-60841-2; correspondem ao mapa e B30. |
| Eventos, contexto de domínio e filtro de principais | Cap. 5, p. 64/PDF 100; cap. 6, pp. 92, 110–111/PDF 128, 146–147; cap. 7, pp. 115, 122/PDF 151, 158. A convenção `main` distingue a unidade principal de subrequests; não oferece garantia de retenção. |
| Hipóteses, feedback e experiência do usuário | Cap. 8, p. 139/PDF 175; cap. 9, pp. 153–154/PDF 189–190; cap. 11, p. 178/PDF 214; cap. 12, p. 213/PDF 249. A abordagem depende de contexto, comparação e investigação, além de coleta. |
| Sampling e contexto | Cap. 4, p. 61/PDF 97; cap. 15, pp. 277–284 e 290–291/PDF 313–320 e 326–327. Conferidos taxa vigente por evento, ponderação de contagens/somas, efeito de misturas sobre distribuições, eventos raros e consistência entre spans. |
| Pipeline e contribuição de fornecedor | Cap. 16, pp. 293, 298–299, 303/PDF 329, 334–335, 339. Conferidos autoria de Mike Kelly, filas/persistência opcional, retries/backpressure e visibilidade da própria pipeline; relatos comerciais não viram medição local. |
| CI incremental e limites de jobs isolados | Cap. 18, pp. 327, 329, 331–332, 339/PDF 363, 365, 367–368, 375. Conferidos autoria, ontologia, DAG, paralelismo e início incremental; lista de jobs não demonstra caminho crítico. |
| Frontend, perdas e viés | Cap. 19, pp. 343, 352–354, 364–365/PDF 379, 388–390, 400–401. Conferidos autoria de Hanson Ho/seção de Matt Klein, execução desconectada, perda mais provável nas falhas, HTTP200 com corpo inválido, início/fim independentes e viés de coortes. |

## Conformidade ao pedido

**Aprovado no alcance documental. Nenhum achado material.** A fundamentação é verificável no exemplar real e foi incorporada aos contratos e aos critérios de aceite, sem usar o livro como autorização.

- **Princípio versus adaptação:** mapa, linhas 34–68 e 80–86; desenho, linhas 24–28; Collector, linhas 59–72; cliente, linhas 24 e 40–51; CI, linhas 13–36. Privacidade, principais integrais, logs correlacionados e números locais são identificados como decisões do projeto. Exemplos do livro não autorizam campos livres, replay, persistência cliente, novos serviços, gasto, mudança de gates ou deploy.
- **Sampling e perda:** mapa, linhas 42–48 e 75; Collector, linhas 122–150 e 160–180. Baseline integral precede retenção; essenciais/desconhecidos ficam fora do sampler. O plano exige probabilidade recuperável no backend, distingue observado/estimado, preserva SLIs principais e declara filhos ausentes. Perda não reconciliada não é rebatizada como sampling; predominância de erro não autoriza reduzir os protegidos.
- **Frontend:** desenho, linhas 109–127; cliente, linhas 60–84, 117, 152–166 e 180–201. `observation_ended` está sincronizado entre DTO, validação API, classificação, lifecycle e testes previstos, sempre parcial/sem erro. Sucesso exige conteúdo validado e estado correspondente na UI; fim de medição, cancelamento, tempo do worker e paint não são confundidos. Ausência continua desconhecida, sem funil/abandono ou coorte de build inventados.
- **CI:** desenho, linhas 135–137; CI, linhas 18–36, 82 e 144–161. Logs preservam hierarquia lógica por IDs como adaptação incremental, sem alegar trace nativo ou DAG. Wall time visível não é soma de jobs nem feedback ponta a ponta. Retry bem-sucedido é recuperação observada, não prova causal de flakiness; cobertura incompleta não vira CI saudável.
- **Escopo e gates:** geral, linhas 17–29 e 117–139; CI, linhas 40–50 e 135–162. Continuam raiz original, orçamento 64M/42MiB/2560M, privacidade, Collector privado, revisão e gates obrigatórios. A validação após publicação continua dependente da autorização específica; a fonte não libera produção.

## Qualidade executável

**Aprovado no alcance documental. Nenhum achado material que exija correção.** As mudanças de fundamentação produzem verificações concretas e contratos compatíveis:

1. `CapturedSpan.trace_state` foi acrescentado ao harness (Collector, linha 80) e é consumido por `sampling_probability` e pelas provas de backend (linhas 164, 168, 173–174). A fixture de 8 principais integrais e 2 auxiliares com p=0.25 separa 10 observados, estimativa de 16 e soma auxiliar estimada de 80ms; isso testa aritmética sem prometer reconstrução exata de uma amostra real. Metadado ausente/inválido, proveniência incompatível e perda de contexto necessário bloqueiam adoção.
2. A compatibilidade conceitual com a versão fixada foi conferida no [README oficial do sampler 0.162.0](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.162.0/processor/probabilisticsamplerprocessor/README.md) e no [código de traces](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.162.0/processor/probabilisticsamplerprocessor/tracesprocessor.go): modos/precisão/metadado nativo estão documentados. Isso não prova a configuração nem o suporte do OpenObserve. O plano conserva ensaios no binário e no destino como gates futuros e invalida corpus previamente amostrado sem proveniência compatível.
3. Cliente, linhas 117 e 165–166, prevê prova API do novo outcome e cenários de fronteira UI20ms/80ms, reload, suspensão além do teto, cancelamento explícito e callback ausente. A origem monotônica/documento e a sessão são verificadas antes de reutilizar marco; a semântica não depende de tratar todo AbortError como cancelamento.
4. Cliente, linha 180, e geral, linhas 119–122, mantêm fatos servidor constantes ao reduzir observações recebidas, expondo viés e cobertura sem interpretar melhora aparente como sucesso. As perguntas de análise e a validação por versão usam fatos disponíveis, sem atribuir `service.version` do receptor ao bundle do frontend.
5. CI, linhas 24–36 e 144–151, define cinco receitas com filtros, joins, dedupe, coorte, n e exclusões, mais cenários de tentativas falha→sucesso, tendência por SHA/job, jobs paralelos e ausência/quarentena. As saídas respondem ao escopo aceito e explicitam as perguntas sem resposta, sem ampliar coleta por inferência.

## Evidências, limitações e encerramento

- **Executado:** leitura dos documentos/trechos por `nl -ba`, `sed` e `rg`; `pdfinfo`; `stat -f`; `shasum -a 256`; extração para stdout por `pdftotext -f N -l N -layout`; renderização da página PDF146 por `pdftoppm` para stdout/base64 e inspeção visual em memória; consulta às duas fontes oficiais versionadas acima. Nenhuma extração foi salva no disco.
- **Não executado:** implementação, testes de produto, lint, bootstrap, instalação, migration, build, baseline, comparação de retenção, serviços, CI remoto ou produção. Os resultados/ganhos de runtime continuam previstos, não comprovados. A verificação do livro não substitui as provas de probabilidade no backend, capacidade, perda, UI, privacidade ou entrega.
- **Preservação:** única escrita deste revisor nesta rodada é este relatório; documentos-alvo, pareceres anteriores e PDF permaneceram intactos. Nenhum ambiente/cache/artefato reconstruível foi criado; nenhuma limpeza compartilhada foi iniciada. Relatório retido como evidência sob responsabilidade do coordenador.
- **Alcance:** pareceres anteriores continuam históricos, limitados aos próprios hashes. O futuro `2026-12-04-observabilidade-livro-verificacao.md` é recibo de encerramento, não dependência de construção. Mudanças no manifesto acima exigem revalidar o alcance afetado.
