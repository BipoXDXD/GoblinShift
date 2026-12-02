// Fixture completa do contrato AccountExport de me_export.py, somente dados sintéticos.
// O E2E local prova o download do navegador; autenticação/consulta reais ficam em test_me_export.py.
import type { components } from "../../src/api/schema";

export const ACCOUNT_EXPORT_FILE_NAME = "goblinshift-conta.json";

export const ACCOUNT_EXPORT_FIXTURE: components["schemas"]["AccountExport"] = {
  generated_at: "2026-10-14T12:00:00Z",
  account: {
    id: "5f0c7c1a-2b3d-4e5f-8a9b-0c1d2e3f4a5b",
    issuer: "google",
    display_name: "Ana Teste",
    status: "active",
    created_at: "2026-10-01T12:00:00Z",
  },
  terms: {
    accepted_version: "v5",
    accepted_at: "2026-10-14T12:00:00Z",
  },
  limits: {
    runs_per_24h: 30,
    input_bytes_per_24h: 2147483648,
    storage_bytes: 4294967296,
    active_runs: 1,
    file_bytes: 33554432,
    video_file_bytes: 268435456,
    batch_files: 50,
    batch_bytes: 536870912,
    concurrent_uploads: 4,
    concurrent_downloads: 4,
  },
  usage: {
    runs_last_24h: 3,
    input_bytes_last_24h: 12500000,
    storage_reserved_bytes: 40000000,
    active_run_id: null,
    daily_quota_resets_at: "2026-10-15T09:30:00Z",
    executor_ms_last_24h: 95000,
  },
  api_keys: [
    {
      public_id: "gsk_12345678",
      scopes: ["runs:read", "runs:write"],
      created_at: "2026-10-01T12:00:00Z",
      expires_at: "2026-11-01T12:00:00Z",
      last_used_at: null,
      revoked_at: null,
    },
  ],
  sessions: [
    {
      created_at: "2026-10-14T11:59:00Z",
      authenticated_at: "2026-10-14T11:59:00Z",
      last_seen_at: "2026-10-14T12:00:00Z",
      idle_expires_at: "2026-10-14T13:00:00Z",
      absolute_expires_at: "2026-11-13T12:00:00Z",
      revoked_at: null,
    },
  ],
  security_events: [
    {
      event_type: "LOGIN_SUCCEEDED",
      outcome: "success",
      occurred_at: "2026-10-14T11:00:00Z",
      ip_prefix: "203.0.113.0/24",
      details: null,
    },
  ],
  runs: [
    {
      id: "11111111-2222-4333-8444-555555555555",
      recipe_id: "csv-janitor",
      recipe_version: 1,
      status: "succeeded",
      error_code: null,
      created_at: "2026-10-14T10:00:00Z",
      started_at: "2026-10-14T10:00:01Z",
      finished_at: "2026-10-14T10:00:02Z",
      processed: 1,
      total: 1,
      summary: {
        succeeded: 1,
      },
      parameters: {},
      preset_id: "22222222-3333-4444-8555-666666666666",
    },
  ],
  presets: [
    {
      id: "22222222-3333-4444-8555-666666666666",
      name: "Mensal da Ana",
      recipe_id: "csv-janitor",
      recipe_version: 1,
      parameters: {},
      created_at: "2026-10-01T12:00:00Z",
      updated_at: "2026-10-14T10:00:00Z",
    },
  ],
};
