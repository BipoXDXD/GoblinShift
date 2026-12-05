import { describe, expect, it, vi } from "vitest";

import { FakeXhr } from "../test/fakeXhr";
import { createContentUploader, type UploadObservation } from "./xhr";

const REQUEST = "00000000-0000-4000-8000-000000000001";
const content = { method: "PUT", url: "/api/v1/uploads/content", headers: {} } as const;
const received = { id: REQUEST, state: "ready", size: 4, sha256: "a".repeat(64) };

describe("observação XHR separada da confirmação de UI", () => {
  it("observador que falha não transforma upload válido em erro", async () => {
    const xhr = new FakeXhr();
    const uploader = createContentUploader({
      createXhr: () => xhr,
      csrfToken: () => null,
      now: Date.now,
    });
    const result = uploader.upload({
      content,
      file: new Blob(["abcd"]),
      onProgress: () => undefined,
      observe: () => {
        throw new Error("CANARY");
      },
    });
    xhr.respond(200, received, { "X-Request-ID": REQUEST });
    expect(await result).toEqual(received);
  });
  it("entrega metadados sem nome/conteúdo e não duplica no evento repetido", async () => {
    const xhr = new FakeXhr();
    const observe = vi.fn<(value: UploadObservation) => void>();
    const uploader = createContentUploader({
      createXhr: () => xhr,
      csrfToken: () => null,
      now: Date.now,
    });
    const result = uploader.upload({
      content,
      file: new Blob(["CANARY"]),
      onProgress: () => undefined,
      observe,
    });
    xhr.respond(200, received, { "X-Request-ID": REQUEST });
    xhr.respond(200, received, { "X-Request-ID": REQUEST });
    expect(await result).toEqual(received);
    expect(observe).toHaveBeenCalledTimes(1);
    expect(observe.mock.calls[0]?.[0]).toMatchObject({ requestId: REQUEST, outcome: "success" });
    expect(JSON.stringify(observe.mock.calls)).not.toContain("CANARY");
  });
  it("parsefail mantém requestID e observador que lança não afeta promessa", async () => {
    const xhr = new FakeXhr();
    const observer = vi.fn<(value: UploadObservation) => void>(() => {
      throw new Error("CANARY");
    });
    const uploader = createContentUploader({
      createXhr: () => xhr,
      csrfToken: () => null,
      now: Date.now,
    });
    const result = uploader.upload({
      content,
      file: new Blob(["abcd"]),
      onProgress: () => undefined,
      observe: observer,
    });
    xhr.respond(200, { bad: "CANARY" }, { "X-Request-ID": REQUEST });
    await expect(result).rejects.toMatchObject({
      requestId: REQUEST,
      failure: { kind: "unexpected-response" },
    });
    expect(observer.mock.calls[0]?.[0]).toMatchObject({
      requestId: REQUEST,
      outcome: "technical_failure",
      failureKind: "unexpected_response",
    });
  });
  it("abort sem origem conhecida termina observação sem afirmar cancelamento", async () => {
    const xhr = new FakeXhr();
    const observe = vi.fn<(value: UploadObservation) => void>();
    const uploader = createContentUploader({
      createXhr: () => xhr,
      csrfToken: () => null,
      now: Date.now,
    });
    const result = uploader.upload({
      content,
      file: new Blob(["abcd"]),
      onProgress: () => undefined,
      observe,
    });
    xhr.abort();
    await expect(result).rejects.toMatchObject({ name: "AbortError" });
    expect(observe.mock.calls[0]?.[0]).toMatchObject({ outcome: "observation_ended" });
    expect(observe.mock.calls[0]?.[0]).not.toHaveProperty("failureKind");
    expect(observe.mock.calls[0]?.[0]).not.toHaveProperty("errorCode");
  });
});
