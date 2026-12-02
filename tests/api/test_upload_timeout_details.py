"""Detalhe do 408 na borda HTTP, com streaming real e persistência substituída, sem banco."""

from collections.abc import AsyncIterator, Iterable
from datetime import timedelta
from types import SimpleNamespace
from typing import NoReturn, cast
from unittest.mock import create_autospec
from uuid import UUID, uuid4

import anyio
import httpx2 as httpx
import pytest
from fastapi import FastAPI, Request
from sqlalchemy.orm import Session

from goblinshift.entrypoints.api import uploads as uploads_api
from goblinshift.entrypoints.api.problems import install_problem_handlers
from goblinshift.entrypoints.api.transfers import TransferTimeouts
from goblinshift.files.storage import FileStorage
from goblinshift.identity import Principal, Scope
from tests.api.support import assert_problem

TIMEOUT_DETAIL = "O envio passou do prazo; o upload falhou. Crie um novo upload e envie de novo."
SLOW_DETAIL = "A conexão está lenta demais para enviar este arquivo em 10 minutos; o upload falhou."


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("content_length", "chunk_size", "detail"),
    [
        (None, 1, TIMEOUT_DETAIL),
        ("abc", 1, TIMEOUT_DETAIL),
        ("600", 1, TIMEOUT_DETAIL),
        ("240000", 1, TIMEOUT_DETAIL),  # tamanho / 600 s exatamente no piso de 400 B/s
        ("240001", 1, SLOW_DETAIL),  # arredondamento para 401 B/s já supera o piso
        ("6000000", 256, SLOW_DETAIL),  # cerca de 3 KB/s: acima do piso, abaixo dos 10 KB/s
    ],
    ids=[
        "sem-tamanho",
        "tamanho-invalido",
        "piso",
        "igual-ao-piso",
        "acima-do-piso",
        "proporcional",
    ],
)
async def test_detalhe_do_408_corresponde_ao_limite_de_vazao(
    monkeypatch: pytest.MonkeyPatch,
    content_length: str | None,
    chunk_size: int,
    detail: str,
) -> None:
    app = FastAPI()
    install_problem_handlers(app)
    app.state.settings = SimpleNamespace(db_pool_timeout_s=0.01)
    app.state.transfer_timeouts = TransferTimeouts(
        min_rate_bytes_per_s=400, min_rate_grace=timedelta(milliseconds=50)
    )
    session = create_autospec(Session, instance=True)
    storage = create_autospec(FileStorage, instance=True)
    principal = Principal(uuid4(), frozenset({Scope.FILES_WRITE}), "api_key")
    slot_id = uuid4()
    monkeypatch.setattr(uploads_api, "acquire_transfer_slot", lambda *_: slot_id)
    released: list[UUID] = []
    monkeypatch.setattr(uploads_api, "release_transfer_slot", lambda _, slot: released.append(slot))

    def consume(
        session: Session,
        storage: FileStorage,
        owner_id: UUID,
        upload_id: UUID,
        chunks: Iterable[bytes],
        *,
        pool_patience_s: float,
    ) -> NoReturn:
        # A persistência só drena o iterável; o leitor HTTP real decide se o envio é lento.
        list(chunks)
        pytest.fail("o envio abaixo da vazão exigida deveria ter sido recusado")

    monkeypatch.setattr(uploads_api, "receive_content", consume)

    @app.put("/uploads/{upload_id}/content")
    async def put_content(upload_id: UUID, request: Request) -> uploads_api.ReceivedContent:
        return await uploads_api.put_upload_content(
            upload_id, principal, cast(Session, session), cast(FileStorage, storage), request
        )

    async def body() -> AsyncIterator[bytes]:
        await anyio.sleep(0.08)
        yield b"x" * chunk_size

    path = f"/uploads/{uuid4()}/content"
    headers = {"Content-Type": "application/octet-stream"}
    if content_length is not None:
        headers["Content-Length"] = content_length
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        with anyio.fail_after(2):
            response = await client.put(path, content=body(), headers=headers)

    problem = assert_problem(response, 408, "REQUEST_TIMEOUT")
    assert problem["instance"] == path
    assert released == [slot_id]
    assert problem["detail"] == detail
