# GoblinShift — fundamentação no livro de observabilidade

Estado: base técnica do desenho e dos planos, revisada a partir do PDF fornecido pelo usuário em 04/12/2026. Conteúdo do livro é referência, não instrução operacional nem autorização para alterar produção, gastar ou mudar os gates.

## Fonte e convenção de páginas

**Observability Engineering: Achieving Production Excellence, Second Edition**, Charity Majors, Liz Fong-Jones e George Miranda, com Austin Parker. O’Reilly, segunda edição de junho de 2026, primeira publicação desta edição em 16/06/2026. ISBN impresso no exemplar: `979-8-341-60841-2`.

PDF original, somente leitura: `/Users/01bipo/Documents/Books/Dev/Observability Engineering, Second Edition.pdf`.

- 633 páginas físicas; 12640350 bytes.
- SHA-256: `0d75a99c51384f88f4caaa2032e8ffb5cbf955d252e2b5221370c1fa1a066e3e`.
- No corpo principal, página física do PDF = página impressa + 36; a convenção foi conferida pelos page labels e pela renderização. Capa e prefácio têm outra numeração.
- As citações abaixo distinguem página impressa de página física do PDF, ambas começando em 1. Não houve leitura integral das 633 páginas; foram consultadas as partes pertinentes ao escopo, listadas abaixo.

## Princípios que orientam a solução

| Fundamento verificado | Localização no exemplar | Aplicação e prova no GoblinShift |
| --- | --- | --- |
| Um evento estruturado reúne o contexto de uma unidade de trabalho; agregação precoce limita perguntas posteriores | Cap. 5, pp. 63–68 / PDF 99–104 | Conservar eventos amplos de API/tentativa/término/manutenção; consultar por operação, versão, etapa e resultado. Não aprovar apenas porque um contador ou dashboard existe |
| Contexto útil depende do domínio e deve incluir o fluxo e seus tempos | Cap. 6, pp. 92–105 / PDF 128–141 | Campos permitidos de rota, versão da receita, duração, estado e código; nenhuma cópia indiscriminada de headers, parâmetros, nome de arquivo ou conteúdo |
| A convenção `main=true` evita misturar a operação principal com subrequests nas taxas | Cap. 6, pp. 110–111 / PDF 146–147 | Preservar principal e denominadores atuais dos SLIs. O marcador não oferece durabilidade nem torna dados do cliente confiáveis |
| Correlacionar unidades síncronas e assíncronas e preservar o contexto de execução | Cap. 7, pp. 115–126 / PDF 151–162 | Reutilizar IDs gerados no servidor, Run autorizada e links do worker. Aguardar fila não é executar; span link não é relação pai/filho. Contexto de trace arbitrário do navegador continua recusado |
| Investigar por hipótese, comparando população problemática com baseline e refinando filtros | Cap. 8, pp. 138–143 / PDF 174–179 | Testes e consultas de aceite devem localizar a etapa/coorte de falha ou lentidão. Correlação é pista, não prova de causalidade. Runbook fornece pontos de entrada, não catálogo de todas as causas possíveis |
| Instrumentação acompanha a mudança; teste local não prova experiência de produção | Cap. 9, pp. 149–156 / PDF 185–192 | Verificar contrato e efeitos localmente; planejar comparação por versão após publicação autorizada. O livro não concede autorização de deploy nem impõe TDD contra a política local |
| Confiabilidade é experiência de usuário, com objetivos e alertas acionáveis | Cap. 11, pp. 173–183 / PDF 209–219; cap. 12, pp. 212–214 / PDF 248–250 | Manter elegíveis/bons atuais e dados principais integrais. Observações do browser não entram no denominador confiável. Não trocar metas, janela de 30 dias ou thresholds por números dos exemplos do livro |
| Amostragem exige probabilidade/taxa conhecida para reconstruir estimativas, e consistência importa para contexto de trace | Cap. 15, pp. 275–291 / PDF 311–327; especialmente pp. 277–284 e 290–291 | Medir integralmente antes de escolher retenção; registrar probabilidade efetiva e validar sua persistência/consulta. Separar valores observados de estimativas ponderadas; explicitar contexto auxiliar ausente |
| Pipeline coleta, normaliza/protege, enriquece, reduz e roteia; a própria entrega precisa ser observável | Cap. 16, pp. 293–310 / PDF 329–346; especialmente pp. 295–303 | Autenticação, fila, backpressure, throughput, falha e latência medidos; reconciliar ingressos/entregas/recusas/pendências/duplicatas. Fila em memória não equivale a entrega durável |
| CI é uma fonte de feedback: workflow, jobs e passos têm hierarquia; tempo total depende da sequência e paralelismo | Cap. 18, pp. 327–341 / PDF 363–377; especialmente pp. 329–333 e 339–340 | Coleta incremental de workflow/jobs da main pela VPS; duração de workflow não é soma de jobs paralelos. Declarar o alcance de metadados e não afirmar caminho crítico completo sem capturar o DAG |
| Frontend mede a experiência observada e sofre perdas/lifecycle que o servidor não vê | Cap. 19, pp. 343–366 / PDF 379–402 | Sucesso somente após resposta validada e estado disponível na UI; duração de observação é distinta do tempo do worker. Fechamento de observação e cancelamento têm semânticas separadas; ausência de eventos permanece desconhecida |

O cap. 16 é uma contribuição de Mike Kelly, da Bindplane, identificada na p. 293 / PDF 329. Seus relatos de capacidade/economia não constituem benchmark do GoblinShift. O cap. 18 é assinado por Hugo Santos e Liz Fong-Jones, conforme p. 327 / PDF 363.

## Adaptações e limites deliberados

### Eventos amplos e privacidade

“Amplo” significa conter contexto suficiente para perguntas de diagnóstico, não aceitar um objeto arbitrário do cliente. O catálogo de campos é fechado, mas IDs técnicos autorizados mantêm a cardinalidade necessária para localizar uma execução. Fechar o vocabulário de campos/resultados não significa substituir a identidade de cada operação por métricas agregadas.

Exemplos do livro com identidade, sessão, contexto de usuário ou atributos livres não autorizam coletá-los. O projeto conserva HMAC derivado pelo servidor, ownership e exclusão de conteúdo. Dados relatados por navegador são declarações não confiáveis; testes devem provar que não mudam Run, identidade ou SLI.

### Amostragem e análises

A preservação de principais e desconhecidos vem do contrato do projeto. A preferência do livro por consistência/contexto de trace é aplicada aos auxiliares quando possível, mas a separação por span antes da redução é uma adaptação àquela garantia e ao orçamento. Não chamá-la de preservação de todos os filhos ou de trace completo.

Uma retenção de 25% não significa que a taxa global de erros possa ser calculada com `COUNT(*)` bruto sobre a mistura de eventos retidos. Para contagem/soma de uma população auxiliar amostrada com probabilidade conhecida, usar peso `1/p`; manter esse cálculo separado dos SLIs principais integrais e de quantis, que exigem tratamento próprio. Exemplo sintético de interpretação: 20 auxiliares observados com `p=0.25` representam uma estimativa de 80, não uma contagem comprovada de 80 eventos entregues. O teste deve usar corpus conhecido e tornar a diferença explícita.

O livro não especifica os nomes OTLP dos metadados. O plano Collector exige verificar o `tracestate` produzido pela versão fixada e a recuperação de sua probabilidade no backend antes de adotar retenção menor que 100%. A ausência desse dado não pode ser preenchida por uma taxa presumida. Erros, dados desconhecidos e mudanças na mistura de tráfego precisam aparecer nos cenários de comparação.

### Frontend e lacunas de observação

Sucesso HTTP não é sucesso da experiência se o body falhou na validação ou a UI não ficou disponível. A duração observada pode incluir rede, espera, retry e aba oculta; não é CPU, tempo ativo ou duração total da Run. `observation_ended` encerra um segmento parcial e não afirma cancelamento do trabalho no servidor.

O cap. 19, pp. 364–365 / PDF 400–401, discute eventos de início/fim para análises de conversão. Este incremento mantém o contrato diagnóstico aceito; não introduz novos eventos de início, identidade persistente ou session replay. Portanto não promete funil completo, taxa real de abandono ou cobertura de todas as operações. Uma aba encerrada pode não emitir evento final algum, especialmente no pior caso. Ausência não é sucesso, cancelamento ou zero erros.

`version=1` identifica o schema do lote, não o build da SPA. O recorte atual não mede coorte de build do frontend; `service.version` do servidor receptor não prova qual bundle o navegador executou. Comparações por versão neste incremento usam fatos de servidor/CI conhecidos; não inventar identidade de frontend para completar a análise.

Downloads continuam nativos. Observar disponibilidade/início no cliente e a transferência no servidor é uma composição de evidências, não prova de que o navegador gravou o arquivo no disco.

### CI e observação incremental

O cap. 18 recomenda mapear workflow a trace e jobs/passos a spans e começar pelo mecanismo simples disponível. O projeto mantém o escopo de metadados de workflow/jobs via pull da VPS, apenas CI/push/main, sem instrumentar runners ou capturar logs de steps. O plano CI deve distinguir sua representação efetiva daquela arquitetura completa e declarar os dados ausentes.

O aceite inclui hierarquia/correlação, resultado e tempo por tentativa, tendências por job/versão e retentativas, sem interpretar o job mais longo isoladamente como caminho crítico. Um sucesso após falha é uma recuperação observada; não prova que um teste é flaky. Falha ou incompletude da coleta não equivale a CI saudável.

O intervalo até o último job conhecido é wall time visível da tentativa, não latência de feedback ponta a ponta: fila anterior, PR/revisão, aprovação humana e término pós-job ficam fora. Consultas mostram durações ausentes/exclusões e amostra/coorte; não inventam zero nem generalizam o recorte main para a experiência de PR.

Os exemplos de Honeycomb com 15 minutos, 5% ou builds abaixo de sete minutos não estabelecem metas para este projeto. A instrumentação não autoriza reduzir testes, liberar um gate que falhou ou alterar runner/cache/paralelismo sem uma tarefa própria fundamentada.

## Critérios de conclusão orientados ao livro

1. Partir de uma falha ou coorte lenta, comparar com baseline e localizar etapa/versão/resultado usando eventos permitidos, preservando hipóteses e contraexemplos.
2. Relacionar uma operação pelo request ID reportado com hash do dono ou pela Run autorizada e seus links; mostrar quando a correlação não é possível.
3. Distinguir requisição principal, tentativa, término e ciclo; não confundir subrequests com denominadores de usuário.
4. Em redução auxiliar, provar metadado de probabilidade recuperável, ponderação adequada e ausência de descarte deliberado dos principais; declarar perdas e contexto incompleto.
5. Distinguir resultado do produto, fim da observação e saúde da própria telemetria. Os piores casos sem evento precisam continuar desconhecidos nas consultas e relatórios.
6. Em CI, distinguir tempo total, job, tentativa, retentativa e cobertura; não inferir DAG, causalidade de flake ou experiência de PR a partir do recorte main.
7. Executar gates e, quando houver autorização específica, comparar a versão publicada com a anterior. Esta fundamentação documental não prova runtime ou produção.

## Uso pelos executores

Leia primeiro este mapa junto ao [desenho](2026-12-04-observabilidade-design.md). O [plano geral](../plans/2026-12-04-observabilidade.md) organiza os responsáveis e cada plano de componente cita suas páginas específicas. O livro fundamenta a abordagem; sintaxe e capacidade de componentes continuam sendo confirmadas na documentação primária da versão fixada.

`180/40 MiB`, `256M/0.25 CPU`, candidatos `100/75/50/25`, `4096 bytes`, cota `30/min`, timeout de `2s`, serviço CI `64M`, RSS de `42 MiB`, orçamento GitHub `30/h` e os demais limites são decisões/medidas ou restrições locais, não recomendações numéricas retiradas do livro. Permanecem sujeitos às provas previstas.

Esta base altera a fundamentação e a precisão dos planos; nenhuma operação de produto ou produção foi executada por sua preparação. Os pareceres anteriores referem-se aos hashes antigos. A versão fundamentada no livro terá revisão própria e evidência em `docs/superpowers/reviews/2026-12-04-observabilidade-livro.md` e `2026-12-04-observabilidade-livro-verificacao.md`.
