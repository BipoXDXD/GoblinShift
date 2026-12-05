# Observabilidade — builder-check independente do desenho

Data: 04/12/2026. Escopo: identificar perguntas materiais ainda necessárias para planejar a construção, sem consultar o autor e sem revisar implementação.

Desenho lido integralmente: [2026-12-04-observabilidade-design.md](/Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/specs/2026-12-04-observabilidade-design.md).

SHA-256 verificado antes e depois da leitura final: `d319ffe6b23b0448c34851bdb6dc35854943a61f251f927433f82c8e480a3f73`.

## Perguntas materiais

nothing important left.

## Fundamento e alcance

O desenho define resultado e decisões confirmadas nas linhas 7–21; preservação, baseline e critério para redução auxiliar nas linhas 77–89; contrato fechado, correlação, falhas e fronteira do download nas linhas 91–116; origem, confiança, deduplicação, limites e falhas da CI nas linhas 118–138. Os critérios de aceite e a liberdade de implementação estão delimitados nas linhas 140–156. Não identifiquei escolha de requisito em que adivinhar errado mudaria a entrega.

Os planos geral, cliente, Collector e CI foram consultados pontualmente para distinguir contratos já definidos de decisões internas do builder. O candidato CI de 64M e seu ensaio de RSS estão explícitos na linha 130 do desenho. A sincronização dos planos e o detalhamento do ramo condicional de redução auxiliar estavam em andamento; este parecer não os declara revisados em suas versões futuras nem substitui a revisão final da composição documental.

## Verificação e encerramento

- **Concluído:** leitura documental por `nl -ba`, `sed` e `rg`; identidade do desenho por `shasum -a 256`, estável na leitura final.
- **Não executado:** código, testes de produto, bootstrap, instalações, mutações Git e produção. Este parecer não comprova comportamento ou desempenho.
- **Limpeza:** nenhum ambiente, cache ou artefato reconstruível foi criado. O único arquivo escrito por este revisor é este relatório, retido como evidência sob responsabilidade do coordenador. Nenhuma limpeza de recursos compartilhados foi iniciada.
