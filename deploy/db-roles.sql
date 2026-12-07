-- Papéis de runtime do banco (ADR 055, proposto; issue #366).
--
-- NÃO roda sozinho: nenhum workflow, Compose, JSON do Coolify, entrypoint, script de deploy ou
-- migration o chama (tests/test_db_roles.py confere). O dono roda à mão, conectado como o papel
-- dono do esquema (o mesmo do `migrate`), na ordem do ADR 055:
--
--   docker exec -i goblinshift-postgres-1 \
--     psql -U goblinshift -d goblinshift -v ON_ERROR_STOP=1 < deploy/db-roles.sql
--
-- Idempotente: rodar de novo reaplica os mesmos atributos e privilégios. Sem senha aqui; depois
-- do script, `\password gs_app` e `\password gs_maintenance` no psql, que mandam só o hash.
--
-- gs_runtime  grupo sem login: lê e escreve as tabelas da aplicação, sem DDL nem atributo especial
-- gs_app      login da api e do worker (herda gs_runtime)
-- gs_maintenance  login da manutenção (herda gs_runtime e apaga retenções, expurgos e audit_event)
--
-- O conteúdo do audit_event não muda por nenhum papel de runtime, e só a manutenção apaga dele;
-- o alembic_version é só leitura.

BEGIN;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT FROM pg_tables
    WHERE schemaname = 'public' AND tablename = 'alembic_version' AND tableowner = current_user
  ) THEN
    RAISE EXCEPTION 'rode como o dono do esquema (o papel do migrate), não como %', current_user;
  END IF;
END
$$;

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gs_runtime') THEN
    CREATE ROLE gs_runtime NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gs_app') THEN
    CREATE ROLE gs_app LOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gs_maintenance') THEN
    CREATE ROLE gs_maintenance LOGIN;
  END IF;
END
$$;

ALTER ROLE gs_runtime NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE gs_app LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE gs_maintenance LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
  NOBYPASSRLS;
GRANT gs_runtime TO gs_app, gs_maintenance;
-- Timeouts da aplicação (3.2) no próprio papel: valem para qualquer sessão, inclusive um `psql`
-- esquecido em BEGIN; as `options` da aplicação continuam por cima. Em ms.
ALTER ROLE gs_app SET lock_timeout = 2000;
ALTER ROLE gs_app SET idle_in_transaction_session_timeout = 30000;
ALTER ROLE gs_maintenance SET lock_timeout = 2000;
ALTER ROLE gs_maintenance SET idle_in_transaction_session_timeout = 30000;
-- Parte do zero: um privilégio dado antes (versão anterior do script ou à mão) não sobrevive;
-- os GRANTs abaixo reconstroem o estado pretendido.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM gs_runtime, gs_app, gs_maintenance;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM gs_runtime, gs_app, gs_maintenance;
REVOKE CREATE ON SCHEMA public FROM gs_runtime, gs_app, gs_maintenance;

DO $$
BEGIN
  EXECUTE format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO gs_runtime', current_database());
END
$$;
GRANT USAGE ON SCHEMA public TO gs_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO gs_runtime;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO gs_runtime;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON alembic_version
  FROM gs_runtime, gs_app, gs_maintenance;
-- Apenas as 5 tabelas onde a API ou o worker apagam linhas mantêm DELETE no gs_runtime/gs_app;
-- as demais 19 só têm linhas removidas pela manutenção (expurgo/retenção).
REVOKE DELETE ON
  app_user,
  api_key,
  web_session,
  audit_event,
  channel_request_window,
  request_window,
  capacity_pool,
  resource_reservation,
  upload,
  artifact,
  object_use,
  run,
  run_input,
  attempt,
  run_output,
  idempotency_record,
  account_quota,
  webhook_endpoint,
  webhook_delivery
FROM gs_runtime, gs_app;
-- Também dos logins, direto: um UPDATE de coluna dado por uma versão anterior do script, ou à
-- mão, sobreviveria ao REVOKE só no grupo. O REVOKE na tabela leva junto os de coluna.
REVOKE UPDATE, DELETE, TRUNCATE ON audit_event FROM gs_runtime, gs_app, gs_maintenance;
-- Retenção e expurgos (1.7): só a manutenção apaga das tabelas operacionais e do audit_event
-- (sem alembic_version), e nenhum papel de runtime tem UPDATE em coluna alguma do audit_event.
-- Por isso o lote da retenção escolhe as linhas sem `FOR UPDATE` (identity/purge.py), que
-- exigiria UPDATE.
GRANT DELETE ON ALL TABLES IN SCHEMA public TO gs_maintenance;
REVOKE DELETE ON alembic_version FROM gs_maintenance;

-- Tabelas e sequências que as próximas migrations criarem com este papel já nascem acessíveis.
-- Uma migration que recriar o audit_event ou criar tabela sem DELETE da API volta a dar DELETE:
-- rode este script de novo.
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO gs_runtime;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO gs_runtime;

COMMIT;
