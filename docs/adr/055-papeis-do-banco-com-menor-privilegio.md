# ADR 055. Papéis do banco com menor privilégio: dono só no `migrate`, runtime só com DML

- **Estado:** aceito (2026-12-05; implantado em produção na issue #366 — `deploy/coolify/app.json` com `gs_app` em `api`/`worker`, `gs_maintenance` em `maintenance` e `goblinshift` apenas no `migrate`)
- **Plano:** [3.6](../GoblinShiftPlan.md#s3-6) (arquivos e isolamento) e retenção do `audit_event` em [1.7](../GoblinShiftPlan.md#s1-7)
- **Relacionado:** issue #366, `deploy/db-roles.sql`, `tests/test_db_roles.py`

## Contexto

Hoje `migrate`, `api`, `worker` e `maintenance` conectam como o mesmo papel, `goblinshift`, criado pela imagem oficial do PostgreSQL com `POSTGRES_USER`. Esse papel é SUPERUSER e dono do esquema. Uma injeção de SQL ou um processo comprometido na API ganharia tudo: DDL, `COPY ... PROGRAM` (execução de comando no container do banco), leitura de qualquer tabela e reescrita do `audit_event`, que é justamente o registro que deveria sobreviver a um incidente.

A aplicação, em runtime, só faz DML: `SELECT`, `INSERT`, `UPDATE` e `DELETE` nas próprias tabelas, mais advisory locks e `LISTEN/NOTIFY`, que não pedem privilégio. DDL só acontece no `migrate`.

O `audit_event` tem um detalhe: a manutenção apaga os eventos depois da retenção de 90 dias ([1.7](../GoblinShiftPlan.md#s1-7); `identity_purge.delete_old_audit_events`), e escolhia o lote com `SELECT ... FOR UPDATE SKIP LOCKED`, como os outros lotes de manutenção. O PostgreSQL só aceita `FOR UPDATE` de quem tem UPDATE em pelo menos uma coluna da tabela, e um UPDATE de coluna, mesmo só no `id`, deixa trocar o `id` de um evento com `SET id = DEFAULT`.

## Alternativas

| Alternativa | Prós | Contras |
|-------------|------|---------|
| **A. Papel único** (status quo) | Nada a fazer | SUPERUSER exposto à API; `COPY ... PROGRAM` vira execução de comando; o `audit_event` pode ser reescrito ou apagado por quem invadir a API |
| **B. Um papel de runtime para os três serviços, com DELETE no `audit_event`** | Um segredo novo só | A API e o worker também apagariam a trilha de auditoria; a issue pede o contrário |
| **C. Grupo `gs_runtime` sem atributo especial; login `gs_app` (api, worker) sem UPDATE/DELETE no `audit_event`; login `gs_maintenance` só com DELETE; retenção sem trava de linha** (escolhida) | Nenhum serviço de runtime tem DDL nem atributo especial; a API e o worker só inserem e leem auditoria; só a manutenção apaga, e nenhum papel de runtime tem UPDATE em coluna alguma do `audit_event` | Uma mudança pequena no lote da retenção; dois segredos novos; o script precisa rodar de novo se uma migration recriar o `audit_event` |
| **D. Função `SECURITY DEFINER` de expurgo, com piso de 90 dias, e nenhum DELETE para o runtime** | Nem a manutenção apaga um evento recente | Exige migration e mudança de código; a função vira código privilegiado a revisar. Fica como evolução se a C se mostrar insuficiente |
| **E. Dono do esquema também sem SUPERUSER** (`REASSIGN OWNED` para um papel dono comum) | Tira o SUPERUSER até do `migrate` | Mexe na posse de todos os objetos de uma vez e no papel que a imagem cria; risco maior num único passo. Fica para uma segunda fase |

## Decisão

Opção C, em duas fases. Esta decisão cobre a primeira.

- **Dono.** `goblinshift` continua dono do esquema e só o `migrate` conecta com ele. A posse e o SUPERUSER dele saem numa fase futura (alternativa E), com ADR próprio.
- **Runtime.** `deploy/db-roles.sql` cria `gs_runtime` (NOLOGIN) e os logins `gs_app` e `gs_maintenance`, que herdam dele. Os três ficam com NOSUPERUSER, NOCREATEDB, NOCREATEROLE, NOREPLICATION e NOBYPASSRLS. Recebem CONNECT e TEMPORARY no banco, USAGE no esquema `public`, DML nas tabelas e USAGE/SELECT nas sequências. Nada de CREATE no esquema, de TRUNCATE nem de posse de objeto.
- **Versão do esquema.** `alembic_version` é só leitura para o runtime.
- **Auditoria.** `gs_runtime` lê e insere no `audit_event`, sem UPDATE, DELETE ou TRUNCATE. `gs_maintenance` recebe só DELETE, e nenhum papel de runtime tem UPDATE em coluna alguma da tabela. Para isso, `delete_old_audit_events` escolhe o lote numa CTE materializada com `LIMIT`, sem `FOR UPDATE`: ninguém altera um evento, então não há trava a pular, e duas manutenções simultâneas só disputam o mesmo `DELETE`, que a segunda encontra já feito. Essa mudança de código vale também com o papel único e entra antes da troca de papéis. Uma função `SECURITY DEFINER` (alternativa D) foi descartada por exigir migration e mais código para o mesmo efeito.
- **Migrations futuras.** `ALTER DEFAULT PRIVILEGES` do dono faz tabelas e sequências novas já nascerem com DML para `gs_runtime`. Uma migration que recriar o `audit_event` ou o `alembic_version` volta a dar DML neles: o script precisa rodar de novo depois dela, e a migration deve dizer isso.
- **Execução.** O script é idempotente, roda numa transação e só como o dono do esquema (recusa outro papel). Não tem senha: o dono define com `\password`, que manda só o hash. **Nada no repositório o executa** (workflow, Compose, JSON do Coolify, entrypoint, script de deploy ou migration), e `tests/test_db_roles.py` falha se algum passar a chamá-lo.
- **Troca no deploy.** Com os segredos provisionados e `deploy/db-roles.sql` aplicado em produção (2026-12-05): `api` e `worker` usam `GS_DB_USER=gs_app` e o segredo `db_password_app`, `maintenance` usa `GS_DB_USER=gs_maintenance` e `db_password_maintenance`, e o `migrate` permanece como está (`goblinshift` e `db_password`). Os passos manuais estão na issue #366.

## Consequências

- Uma injeção de SQL na API deixa de dar DDL, `COPY ... PROGRAM`, criação de papel ou reescrita da auditoria. Continua dando DML nas tabelas da aplicação, que é o que a API precisa.
- `tests/test_db_roles.py` aplica o script duas vezes num PostgreSQL real e confirma o que a aplicação faz com os papéis novos: um ciclo completo de Run (conta, upload, fila, claim, executor e conclusão) como `gs_app`, e os ciclos de manutenção e de contas como `gs_maintenance`, incluindo apagar um evento vencido. Também confirma as recusas: UPDATE, DELETE e TRUNCATE no `audit_event` pelo `gs_app`, UPDATE de conteúdo pela manutenção, escrita no `alembic_version` e DDL por qualquer papel de runtime.
- `gs_app` e `gs_maintenance` trazem no próprio papel os timeouts da aplicação (`lock_timeout` 2 s, `idle_in_transaction_session_timeout` 30 s): um `psql` esquecido em `BEGIN` como um deles não segura lock sem limite. Uma manutenção manual que precise esperar mais por um lock faz `SET lock_timeout` na sessão. Mudar esses defaults em `Settings` exige mudar o script e rodá-lo de novo.
- Dois segredos novos para guardar e girar.
- Reverter é só voltar o `GS_DB_USER` e a senha para os de antes. Os papéis podem ficar no banco sem efeito, ou sair com `DROP OWNED BY` e `DROP ROLE`.

## Compliance

- `tests/test_db_roles.py`: nenhum arquivo de automação cita o script; o script não traz senha e é uma transação só; atributos, matriz de privilégios por tabela, nenhum UPDATE por coluna no `audit_event` (inclusive `SET id = DEFAULT` e `FOR UPDATE` recusados), fluxo real da aplicação e recusas, contra PostgreSQL real.
- `tests/test_compose_secrets.py`: exige em `deploy/coolify/app.json` os papéis e segredos de runtime (`gs_app`/`db_password_app` em `api` e `worker`, `gs_maintenance`/`db_password_maintenance` em `maintenance`) e o papel dono (`goblinshift`/`db_password`) apenas no `migrate`.
