# ADR 026. Auditoria sobrevive à exclusão da conta

- **Estado:** aceito na Fase 0 da fatia 6 (2026-10-14), decisão D-7 do plano da fatia
- **Plano:** [1.8](../GoblinShiftPlan.md#s1-8), [3.3](../GoblinShiftPlan.md#s3-3), [3.6](../GoblinShiftPlan.md#s3-6)

## Contexto

`DELETE /me` remove a conta e todos os seus dados em até 24 horas (1.8). Os eventos de segurança (login, CSRF recusado, emissão de chave, bloqueio) servem à defesa do próprio serviço e ficam 90 dias com IP truncado, como o aviso de privacidade declara.

## Decisão

- `audit_event.user_id` **não tem FK** para `app_user`. A purga apaga a conta e os eventos ficam até completar 90 dias, quando a manutenção os remove em lotes.
- O evento guarda só tipo, resultado, momento, `user_id` e o IP truncado (/24 em IPv4, /48 em IPv6, imposto por CHECK no banco). Nada de nome de arquivo, conteúdo, token ou nome de exibição.
  - Complemento (migração 0016): o `ACCOUNT_LIMITS_CHANGED` do `gs-admin set-limits` guarda também `details`, com os valores antigos e novos dos limites citados. Só números e nomes fixos; um CHECK impede `details` nos outros tipos, e a linha sai inteira aos 90 dias, sem anulação própria.
  - Complemento (migração 0033): `actor` diz quem agiu, `user` (titular, pela API ou pelo login), `admin` (`gs-admin`, sempre sem IP) ou `system`, por CHECK. Nulo é evento anterior à migração; nenhum papel de runtime tem UPDATE na tabela, então o passado não é preenchido. O `gs-admin` também audita `create-user` (`ACCOUNT_CREATED`), `find-user` (`ACCOUNT_LOOKED_UP`, que reidentifica o `user.hash`) e `approve` (`ACCOUNT_APPROVED`).
- Só são auditados eventos de quem tem credencial válida, além do login, já limitado por IP no Nginx; um atacante sem credencial cai no 401 e não inunda a tabela.

## Alternativas descartadas

| Alternativa | Motivo |
|---|---|
| Apagar os eventos junto com a conta | Perde o rastro de abuso justamente de quem apaga a conta para sumir |
| Trocar `user_id` por HMAC | Mais uma chave para gerir; depois da purga o UUID já não identifica ninguém sem `app_user` |

## Consequências

- O aviso de privacidade precisa citar a retenção de 90 dias dos eventos de segurança após a exclusão.
- Consultas da auditoria não fazem JOIN obrigatório com `app_user`.

## Como verificar

- `tests/test_schema_fatia_6.py`: evento de conta inexistente é aceito; apagar a conta mantém os eventos; IP fora de /24 ou /48 é recusado.
- `tests/identity/test_audit.py`: `truncate_ip` (IPv4, IPv6, IPv4 mapeado, inválido) e `record`.
- Frente C: `test_auditoria_sobrevive_a_purga_sem_identificar`.
- `tests/test_migration_0016.py` e `tests/identity/test_admin_cli.py`: `details` só no `ACCOUNT_LIMITS_CHANGED`, sempre objeto; `set-limits` grava antes e depois na mesma transação da mudança.
- `tests/test_migration_0033.py` e `tests/identity/test_admin_cli.py`: `actor` fora da lista é recusado, evento antigo fica nulo, e o `gs-admin` grava `actor = 'admin'`.

## Publicações separadas dos tetos (R5)

O PR #557 publica os CHECKs de teto como `NOT VALID`. A validação desses CHECKs pertence à publicação posterior do PR #503, junto das validações de constraints daquele PR. O `migrate` continua executando somente `upgrade head`: a separação é feita pelo conteúdo das imagens, sem target parcial ou alteração de workflow. O #503 depende da publicação concluída do #557; os dois PRs não podem compartilhar uma única publicação final. A leitura R5 é evidência temporal de preflight, não prova de validação aplicada.
