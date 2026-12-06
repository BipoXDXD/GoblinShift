# Roteiro de restauração do PostgreSQL em produção

Como restaurar o banco de dados em produção a partir de um dump diário cifrado no Backblaze B2 sem perder a consistência com o storage, as exclusões de conta posteriores ao dump nem a proteção da varredura de ausentes. Base: [plano, 3.8](../GoblinShiftPlan.md#s3-8), [ADR 022](../adr/022-backup-externo.md), [roteiro de rollback](rollback.md) e [`deploy/openobserve/README.md`](../../deploy/openobserve/README.md).

> **Perigo: não opere pela cópia parada em `/srv/goblinshift/app`.** Todos os comandos na VPS vão direto aos containers publicados pelo Coolify (`goblinshift-*`) ou de um checkout temporário da `main`, nunca pelo `deploy/compose.sh` de `/srv/goblinshift/app` ([README](../../README.md#comandos-manuais-na-vps)).

> **Sem backup do storage:** uploads e artefatos não têm backup externo (expiram em até 48 h). Tudo o que foi gravado no banco depois do dump é perdido; arquivos que passaram a não ter linha em `stored_object` viram órfãos e são limpos na etapa 7, e linhas antigas cujo arquivo já sumiu do disco são marcadas `missing` pela manutenção na etapa 5.

Defina estes atalhos no shell com `sudo` na VPS durante o procedimento:

```bash
gs_admin() { sudo docker exec -i goblinshift-api-1 gs-admin "$@"; }
psql_gs() { sudo docker exec -i goblinshift-postgres-1 psql -U goblinshift -d goblinshift -v ON_ERROR_STOP=1 "$@"; }
```

## 1. Decidir restaurar e registrar o instante exato do dump

Antes de parar qualquer serviço, registre a decisão, o motivo (por exemplo, rollback de migração `# contract:` ou corrupção/perda do volume do banco) e o dump alvo:

1. Liste os objetos sob o prefixo `pg/` no bucket do B2 usando a chave de leitura/listagem guardada fora da VPS.
2. Escolha o dump pelo instante `LastModified` gravado pelo S3 (o nome `goblinshift-<instante>-<32 hex>.dump.age` ordena por instante UTC, mas o `LastModified` é a referência confiável; ver [ADR 022](../adr/022-backup-externo.md)) e garanta que o schema dele é compatível com a revisão da aplicação que vai ficar no ar.
3. Anote o **instante UTC exato do dump** (por exemplo `2026-12-05T03:05:42Z`) e converta para microssegundos desde a época (`dump_us`, usado na consulta da etapa 6 e no aviso da etapa 8):

   ```bash
   dump_iso='2026-12-05T03:05:42Z'
   dump_us="$(date -u -d "$dump_iso" +%s)000000"
   echo "$dump_us"
   ```

## 2. Parar a aplicação no Coolify mantendo banco e observabilidade ativos

No painel do Coolify, pare o recurso da aplicação (`api`, `worker`, `maintenance`, `nginx` — definidos em [`deploy/coolify/app.json`](../../deploy/coolify/app.json)), **mantendo ativo** o recurso de infraestrutura (`goblinshift-postgres-1`, `goblinshift-otel-collector-1` e `goblinshift-openobserve-1` — [`deploy/coolify/infra.json`](../../deploy/coolify/infra.json)).

Confira na VPS que nenhum container da aplicação continua gravando no banco e que os três serviços de infraestrutura continuam saudáveis:

```bash
sudo docker ps --all --filter name=goblinshift-
```

Se algum container da aplicação ainda estiver de pé, pare explicitamente antes de tocar no banco:

```bash
sudo docker stop goblinshift-api-1 goblinshift-worker-1 goblinshift-maintenance-1 goblinshift-nginx-1
```

Se a restauração fizer parte de um rollback de código ([roteiro de rollback](rollback.md)), garanta que o PR de `git revert` já está na `main` antes de republicar na etapa 5.

## 3. Baixar o dump do B2 e decifrar com `age` em diretório `0700` temporário

Crie um diretório temporário privado, com limpeza automática ao sair, e mantenha a identidade privada `age` e as credenciais do B2 fora da linha de comando e fora de logs:

```bash
umask 077
workdir="$(mktemp -d /tmp/gs-restore.XXXXXX)"
chmod 700 "$workdir"
trap 'rm -rf "$workdir"' EXIT
```

1. Com as credenciais só de leitura/listagem do B2 (`BACKUP_S3_KEY_ID` e `BACKUP_S3_SECRET` lidas sem ecoar, por `read -rs`, nunca passadas como argumento na linha de comando) e usando `curl --config - --aws-sigv4 "aws:amz:<região>:s3"`, baixe o objeto escolhido para `"$workdir/dump.age"`.
2. Com a identidade privada `age` (`BACKUP_AGE_IDENTITY`, mantida em local seguro fora da VPS), decifre o dump para o arquivo temporário:

   ```bash
   age --decrypt --identity "$age_key_file" --output "$workdir/dump" "$workdir/dump.age"
   ```

3. Se copiou a identidade privada temporariamente para a máquina apenas para este passo, apague a cópia assim que o `age --decrypt` terminar; não deixe o dump nem a chave privada fora de `"$workdir"`.

## 4. Restaurar no `goblinshift-postgres-1` e conferir o banco

Confirme que não há conexões abertas da aplicação e restaure o dump customizado sobre o banco `goblinshift`:

```bash
sudo docker exec -i goblinshift-postgres-1 \
  pg_restore --clean --if-exists --no-owner --no-privileges --exit-on-error \
  -U goblinshift -d goblinshift < "$workdir/dump"
```

Se os papéis de menor privilégio do [ADR 055](../adr/055-papeis-do-banco-com-menor-privilegio.md) já estiverem ligados em produção (`gs_app` / `gs_maintenance`), reaplique [`deploy/db-roles.sql`](../../deploy/db-roles.sql) a partir de um [checkout temporário](../../README.md#checkout-temporário-na-vps) da `main` para recompor os privilégios nas tabelas recriadas pelo `--clean`.

Em seguida, confira `alembic_version` e a contagem de contas e execuções:

```bash
psql_gs <<'SQL'
SELECT version_num FROM alembic_version;
SELECT COUNT(*) AS contas FROM app_user;
SELECT COUNT(*) AS execucoes FROM run;
SQL
```

Só prossiga quando `alembic_version` corresponder à revisão esperada pela imagem da aplicação e `app_user` trouxer a contagem compatível com o dump escolhido. Em seguida, remova o diretório temporário (`rm -rf "$workdir"`, ou encerre o shell com `trap`) para não deixar dump em claro no disco.

## 5. Definir `GS_MISSING_SWEEP_MAX_ABSENT_RATIO=1` no app e publicar

Arquivos criados antes ou depois do dump podem já ter sido expirados e removidos do storage. Sem ajuste temporário, a varredura de ausentes da manutenção para ao encontrar ausentes acima da metade do lote e dispara `gs-causa-limitador-de-ausentes` ([`deploy/openobserve/README.md`](../../deploy/openobserve/README.md#roteiro-das-causas-da-manutenção)).

1. No recurso da aplicação no Coolify, defina a variável de ambiente `GS_MISSING_SWEEP_MAX_ABSENT_RATIO=1` (o `deploy/coolify/app.json` a repassa à `maintenance`; erros reais de disco continuam travando a varredura).
2. Inicie/publique o recurso da aplicação pelo Coolify.
3. Confirme que os containers subiram saudáveis e a API responde:

   ```bash
   curl -fsS https://goblinshift.dev/readyz
   ```

## 6. Refazer exclusões posteriores ao dump pela telemetria do OpenObserve

Contas que pediram `DELETE /api/v1/me` depois do instante do dump voltaram a existir no banco restaurado. O OpenObserve preserva a telemetria por 30 dias e registra o `user.hash` dessas requisições (sem dados pessoais diretos).

1. Abra o túnel SSH para o OpenObserve, que só escuta em `127.0.0.1:5080` na VPS ([`deploy/openobserve/README.md`](../../deploy/openobserve/README.md)):

   ```bash
   ssh -N -L 5080:127.0.0.1:5080 <usuário>@<vps>
   ```

2. No stream de traces `default`, busque todos os pedidos de exclusão aceitos (`http.route = '/api/v1/me'`, método `DELETE`, status `202`) depois de `dump_us` (no OpenObserve, pontos nos nomes de atributos viram `_`, então a consulta usa `http_route`, `http_method` e `http_status_code`):

   ```sql
   SELECT user_hash, _timestamp
   FROM "default"
   WHERE main = 'true'
     AND http_route = '/api/v1/me'
     AND http_method = 'DELETE'
     AND TRY_CAST(http_status_code AS BIGINT) = 202
     AND _timestamp >= <dump_us>
   ORDER BY _timestamp
   ```

3. Para cada `user_hash` retornado, traduza o identificador na VPS passando o hash pela entrada padrão (`--user-hash -`, nunca na linha de comando) e reaplique o pedido de exclusão:

   ```bash
   user_hash='<64 caracteres hexadecimais do evento>'
   owner_id="$(printf '%s' "$user_hash" | gs_admin find-user --user-hash -)"
   gs_admin request-deletion --user "$owner_id" --dry-run
   gs_admin request-deletion --user "$owner_id" --yes
   ```

Se `gs-admin find-user --user-hash -` sair com código `1` ("nenhuma conta tem esse user.hash"), a conta foi criada **depois** do dump restaurado e portanto já não existe no banco. Para as contas encontradas, `gs-admin request-deletion --user <id> --yes` marca o pedido, revoga credenciais, grava `ACCOUNT_DELETION_REQUESTED` e cancela eventual execução ativa; a manutenção conclui a purga em até 24 h.

## 7. Limpar arquivos órfãos no storage em dois ciclos consecutivos

Uploads e candidatos gravados no storage depois do dump deixam de ter linha correspondente em `stored_object`. Como o expurgo da manutenção roda em paralelo e uma chave em transição pode aparecer numa única foto, faça duas leituras consecutivas espaçadas por pelo menos um ciclo da manutenção (30 s; aguarde cerca de 1 minuto) e compare a interseção de chaves `sem-linha` ([README](../../README.md#arquivos-órfãos-no-storage)):

```bash
gs_admin orphan-files --min-age-hours 6 --limit 200 > orfaos-1.tsv
# aguarde pelo menos um ciclo completo da manutenção (~1 min)
gs_admin orphan-files --min-age-hours 6 --limit 200 > orfaos-2.tsv
comm -12 \
  <(awk -F'\t' '$4 == "sem-linha" {print $1}' orfaos-1.tsv | sort -u) \
  <(awk -F'\t' '$4 == "sem-linha" {print $1}' orfaos-2.tsv | sort -u) > orfaos-confirmados.txt
```

Confira que só chaves `sem-linha` esperadas aparecem (nunca apague `desconhecido` nem `marcado-removido-mas-presente` sem inspeção) e execute a remoção confirmada:

```bash
gs_admin orphan-files --min-age-hours 6 --limit 200 --delete-orphans --yes > apagados.tsv
```

- Se o stderr imprimir `chegou ao limite de 200 e sobrou órfão; rode de novo`, repita `gs-admin orphan-files --delete-orphans --yes` até a mensagem não aparecer mais.
- Arquivos modificados nas últimas 6 horas (o `--min-age-hours` padrão) ficam de fora nessa passada: rode de novo depois de 6 horas, ou já com um `--min-age-hours` menor, mas só com `api`, `worker` e `maintenance` parados, para nenhuma gravação em curso passar por órfã.
- Apague os arquivos temporários de listagem ao terminar (`rm -f orfaos-1.tsv orfaos-2.tsv orfaos-confirmados.txt apagados.tsv`).

## 8. Publicar aviso global com a data do dump

Edite [`web/src/notice/notice.json`](../../web/src/notice/notice.json) por PR na `main` com `kind: "incident"` (validado por [`web/src/notice/notice.ts`](../../web/src/notice/notice.ts)), informando a data e a hora UTC do dump restaurado para dar transparência a quem criou conta, enviou arquivos ou iniciou execuções depois desse instante:

```json
{
  "notice": {
    "id": "restauracao-2026-12-05",
    "kind": "incident",
    "title": "Banco restaurado para o backup de 2026-12-05T03:05Z",
    "body": "Precisamos restaurar o banco de dados para o backup de 2026-12-05 às 03:05 UTC. Contas, execuções e ajustes criados depois desse horário foram perdidos; pedidos de exclusão posteriores já estão sendo reaplicados.",
    "from": "2026-12-05T12:00:00Z",
    "until": "2026-12-12T12:00:00Z"
  }
}
```

## 9. Remover `GS_MISSING_SWEEP_MAX_ABSENT_RATIO=1` e publicar novamente

Depois que a varredura de ausentes concluir a volta sobre os objetos restaurados (confira nos spans `maintenance.cycle` do OpenObserve que a marcação estabilizou e `gs-causa-limitador-de-ausentes` não está disparando):

1. Remova a variável `GS_MISSING_SWEEP_MAX_ABSENT_RATIO` do recurso da aplicação no Coolify para reativar o limitador de ausentes padrão.
2. Publique novamente o recurso da aplicação pelo Coolify.
3. Confirme `curl -fsS https://goblinshift.dev/readyz` (`200`), saúde dos containers e normalização dos alertas `gs-causa-*` no OpenObserve.

## 10. Registrar o incidente no histórico

Anote no registro operacional do projeto (fora de código e sem segredos):

- data/hora do incidente e da decisão de restaurar;
- motivo da restauração e instante UTC exato do dump utilizado;
- revisão `alembic_version` confirmada após o `pg_restore`;
- quantidade de pedidos `DELETE /api/v1/me` reaplicados com `gs-admin request-deletion` e de arquivos órfãos `sem-linha` removidos;
- PR/commit do aviso em `web/src/notice/notice.json` e confirmação da remoção de `GS_MISSING_SWEEP_MAX_ABSENT_RATIO=1`.
