import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { appRoutes, preloadRoutes } from "../../test/appRoutes";
import { axeViolations } from "../../test/axe";
import { fakeApi, jsonResponse, runBody, RUN_ID } from "../../test/fakeApi";
import { renderRoutes } from "../../test/renderRoutes";
import type { ResultReference } from "../commands";
import { BeforeAfterCompare } from "./BeforeAfterCompare";

await preloadRoutes(`/execucoes/${RUN_ID}`);

const OUTPUT_ID = "7d3c2a1e-0000-4000-8000-0000000000c1";
const PREVIEW_ID = "7d3c2a1e-0000-4000-8000-0000000000c2";
const SOURCE_PREVIEW_ID = "7d3c2a1e-0000-4000-8000-0000000000c3";

const OUTPUT_REF: ResultReference = {
  artifact_id: OUTPUT_ID,
  logical_name: "foto.png",
  role: "output",
  file_name: "foto.png",
  availability: "available",
  source_artifact_id: null,
};

describe("BeforeAfterCompare", () => {
  it("renderiza dois <img> diretos na origem da API e zero style inline", () => {
    const { container } = render(<BeforeAfterCompare source={OUTPUT_REF} />);

    const before = screen.getByRole("img", { name: "Original de foto.png" });
    const after = screen.getByRole("img", { name: "Processado de foto.png" });
    expect(before).toHaveAttribute("src", `/api/v1/artifacts/${OUTPUT_ID}/source-preview`);
    expect(after).toHaveAttribute("src", `/api/v1/artifacts/${OUTPUT_ID}/preview`);
    expect(container.querySelectorAll("[style]")).toHaveLength(0);

    const stage = container.querySelector(".gs-compare-stage");
    expect(stage).toHaveAttribute("data-split", "50");
    expect(screen.getByText("Antes")).toBeVisible();
    expect(screen.getByText("Depois")).toBeVisible();
    expect(screen.getByText("Carregando a pré-visualização.")).toBeInTheDocument();

    fireEvent.load(before);
    fireEvent.load(after);
    expect(screen.queryByText("Carregando a pré-visualização.")).toBeNull();
  });

  it("opera a divisória pelo teclado com setas, Shift+seta, Home e End", async () => {
    const user = userEvent.setup();
    const { container } = render(<BeforeAfterCompare source={OUTPUT_REF} />);
    const slider = screen.getByRole("slider", {
      name: "Divisória entre antes e depois de foto.png",
    });

    expect(slider).toHaveAttribute("aria-valuemin", "0");
    expect(slider).toHaveAttribute("aria-valuemax", "100");
    expect(slider).toHaveAttribute("aria-valuenow", "50");

    slider.focus();
    await user.keyboard("{ArrowRight}");
    expect(slider).toHaveAttribute("aria-valuenow", "55");
    expect(container.querySelector(".gs-compare-stage")).toHaveAttribute("data-split", "55");

    await user.keyboard("{Shift>}{ArrowLeft}{/Shift}");
    expect(slider).toHaveAttribute("aria-valuenow", "54");

    await user.keyboard("{Home}");
    expect(slider).toHaveAttribute("aria-valuenow", "0");

    await user.keyboard("{ArrowLeft}");
    expect(slider).toHaveAttribute("aria-valuenow", "0");

    await user.keyboard("{End}");
    expect(slider).toHaveAttribute("aria-valuenow", "100");

    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    expect(slider).toHaveAttribute("aria-valuenow", "100");
  });

  it("atualiza a divisória pelo arrasto do ponteiro", () => {
    const { container } = render(<BeforeAfterCompare source={OUTPUT_REF} />);
    const stage = container.querySelector<HTMLDivElement>(".gs-compare-stage");
    if (stage === null) {
      throw new Error("palco ausente");
    }
    vi.spyOn(stage, "getBoundingClientRect").mockReturnValue(new DOMRect(100, 0, 200, 200));

    fireEvent.pointerDown(stage, { button: 0, clientX: 150, pointerId: 1 });
    expect(stage).toHaveAttribute("data-split", "25");
    expect(stage).toHaveAttribute("data-dragging", "true");

    fireEvent.pointerMove(stage, { clientX: 250, pointerId: 1 });
    expect(stage).toHaveAttribute("data-split", "75");

    fireEvent.pointerUp(stage, { pointerId: 1 });
    expect(stage).toHaveAttribute("data-dragging", "false");
  });

  it("alterna entre Divisória e Lado a lado e passa no axe", async () => {
    const user = userEvent.setup();
    const { container } = render(<BeforeAfterCompare source={OUTPUT_REF} />);
    const splitButton = screen.getByRole("button", { name: "Divisória" });
    const sideButton = screen.getByRole("button", { name: "Lado a lado" });

    expect(splitButton).toHaveAttribute("aria-pressed", "true");
    expect(sideButton).toHaveAttribute("aria-pressed", "false");
    expect(await axeViolations(container)).toEqual([]);

    await user.click(sideButton);
    expect(sideButton).toHaveAttribute("aria-pressed", "true");
    expect(splitButton).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByRole("slider")).toBeNull();
    expect(screen.getByRole("img", { name: "Original de foto.png" })).toBeVisible();
    expect(screen.getByRole("img", { name: "Processado de foto.png" })).toBeVisible();
    expect(await axeViolations(container)).toEqual([]);

    await user.click(splitButton);
    expect(screen.getByRole("slider")).toBeVisible();
  });

  it("cai para a prévia simples quando source_preview falha sem deixar <img> quebrado", () => {
    render(<BeforeAfterCompare source={OUTPUT_REF} />);

    fireEvent.error(screen.getByRole("img", { name: "Original de foto.png" }));

    expect(screen.queryByRole("slider")).toBeNull();
    expect(screen.queryByRole("img", { name: "Original de foto.png" })).toBeNull();
    const fallback = screen.getByRole("img", { name: "Pré-visualização de foto.png" });
    expect(fallback).toHaveAttribute("src", `/api/v1/artifacts/${OUTPUT_ID}/preview`);
  });

  it("mostra aviso quando a prévia principal falha", () => {
    render(<BeforeAfterCompare source={OUTPUT_REF} />);

    fireEvent.error(screen.getByRole("img", { name: "Processado de foto.png" }));

    expect(screen.getByText("Não foi possível carregar a pré-visualização.")).toBeVisible();
    expect(screen.queryByRole("img")).toBeNull();
  });
});

describe("RunPage com source_preview", () => {
  it("não lista source_preview como download e abre o comparador quando disponível", async () => {
    const api = fakeApi({
      [`GET /api/v1/runs/${RUN_ID}`]: () =>
        jsonResponse(runBody({ status: "succeeded", recipe_id: "image-forge" })),
      [`GET /api/v1/runs/${RUN_ID}/results`]: () =>
        jsonResponse({
          published: true,
          expires_at: "2026-10-21T12:00:00Z",
          artifacts: [
            OUTPUT_REF,
            {
              artifact_id: PREVIEW_ID,
              logical_name: "previews/foto.jpg",
              role: "preview",
              file_name: "foto.jpg",
              availability: "available",
              source_artifact_id: OUTPUT_ID,
            },
            {
              artifact_id: SOURCE_PREVIEW_ID,
              logical_name: "previews/source-foto.jpg",
              role: "source_preview",
              file_name: "source-foto.jpg",
              availability: "available",
              source_artifact_id: OUTPUT_ID,
            },
          ],
        }),
    });
    renderRoutes({
      routes: appRoutes(api.client),
      path: `/execucoes/${RUN_ID}`,
      client: api.client,
    });

    expect(await screen.findByRole("slider")).toBeVisible();
    expect(screen.getAllByRole("link", { name: /^Baixar / })).toHaveLength(1);
    expect(screen.queryByText(/source-foto\.jpg/)).toBeNull();
  });

  it("cai para imagem única se source_preview estiver indisponível", async () => {
    const api = fakeApi({
      [`GET /api/v1/runs/${RUN_ID}`]: () =>
        jsonResponse(runBody({ status: "succeeded", recipe_id: "image-forge" })),
      [`GET /api/v1/runs/${RUN_ID}/results`]: () =>
        jsonResponse({
          published: true,
          expires_at: "2026-10-21T12:00:00Z",
          artifacts: [
            OUTPUT_REF,
            {
              artifact_id: PREVIEW_ID,
              logical_name: "previews/foto.jpg",
              role: "preview",
              file_name: "foto.jpg",
              availability: "available",
              source_artifact_id: OUTPUT_ID,
            },
            {
              artifact_id: SOURCE_PREVIEW_ID,
              logical_name: "previews/source-foto.jpg",
              role: "source_preview",
              file_name: "source-foto.jpg",
              availability: "expired",
              source_artifact_id: OUTPUT_ID,
            },
          ],
        }),
    });
    renderRoutes({
      routes: appRoutes(api.client),
      path: `/execucoes/${RUN_ID}`,
      client: api.client,
    });

    const image = await screen.findByRole("img", { name: "Pré-visualização de foto.png" });
    expect(image).toHaveAttribute("src", `/api/v1/artifacts/${OUTPUT_ID}/preview`);
    expect(screen.queryByRole("slider")).toBeNull();
  });
});
