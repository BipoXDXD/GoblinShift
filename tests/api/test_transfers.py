"""Peças HTTP das transferências, sem banco: nome do anexo, vazão exigida e fim do download."""

import io
import time
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any, cast

import anyio
import pytest
from fastapi import Request
from starlette.requests import ClientDisconnect
from starlette.types import Message

from goblinshift.entrypoints.api.transfers import (
    DownloadResponse,
    TransferTimeoutError,
    TransferTimeouts,
    TransferTooSlowError,
    content_disposition,
    declared_length,
    is_below_required_rate,
    request_body_chunks,
    required_rate,
)

GENEROUS = TransferTimeouts(total=timedelta(seconds=10), idle=timedelta(seconds=10))
HTTP_SCOPE: dict[str, Any] = {"type": "http", "asgi": {"spec_version": "2.4"}}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("saida.csv", "attachment; filename=\"saida.csv\"; filename*=UTF-8''saida.csv"),
        (
            "relatório final.csv",
            'attachment; filename="relatorio final.csv"; '
            "filename*=UTF-8''relat%C3%B3rio%20final.csv",
        ),
        (
            'a"b\\c;d.txt',
            "attachment; filename=\"a_b_c;d.txt\"; filename*=UTF-8''a%22b%5Cc%3Bd.txt",
        ),
        ("日本.txt", "attachment; filename=\"__.txt\"; filename*=UTF-8''%E6%97%A5%E6%9C%AC.txt"),
    ],
)
def test_nome_do_anexo_segue_a_rfc_6266(name: str, expected: str) -> None:
    assert content_disposition(name) == expected


@pytest.mark.parametrize(
    ("received", "elapsed_s", "below"),
    [
        (0, 2.0, False),  # na carência, nem o envio parado é cobrado
        (0, 2.001, True),
        (3000, 3.0, False),  # exatamente na vazão exigida
        (2999, 3.0, True),
    ],
)
def test_vazao_exigida_vale_so_depois_da_carencia(
    received: int, elapsed_s: float, below: bool
) -> None:
    assert is_below_required_rate(received, elapsed_s, required=1000, grace_s=2.0) is below


T = TransferTimeouts(
    total=timedelta(seconds=10), min_rate_bytes_per_s=1000, min_rate_grace=timedelta(seconds=2)
)


@pytest.mark.parametrize(
    ("declared", "rate"), [(None, 1000), (5000, 1000), (20000, 2000), (20001, 2001)]
)
def test_vazao_exigida_cresce_com_o_tamanho_declarado(declared: int | None, rate: int) -> None:
    assert required_rate(declared, T) == rate


def test_vazao_exigida_para_50_mib_termina_em_10_minutos() -> None:
    # A conta da D2: 52.428.800 B / 600 s, arredondada para cima (≈ 85,3 KiB/s).
    assert required_rate(50 * 1024 * 1024, TransferTimeouts()) == 87_382


def request_with(content_length: str | None) -> Request:
    headers = [] if content_length is None else [(b"content-length", content_length.encode())]
    return Request({**HTTP_SCOPE, "headers": headers})


@pytest.mark.parametrize("header", [None, "", "abc", "-1", "1e3", " 12", "+5", "²", "9" * 5000])
def test_content_length_ausente_ou_invalido_vira_none(header: str | None) -> None:
    assert declared_length(request_with(header)) is None


@pytest.mark.parametrize(("header", "length"), [("0", 0), ("4000", 4000), ("007", 7)])
def test_content_length_decimal_e_lido(header: str, length: int) -> None:
    assert declared_length(request_with(header)) == length


class StreamedRequest:
    """O que `request_body_chunks` lê da `Request`: o corpo, pedaço a pedaço, como o Starlette.

    O gerador só anda quando a rota pede o próximo pedaço: as pausas dele são a espera pelo
    cliente, e o `b""` final marca o fim do corpo.
    """

    def __init__(self, chunks: list[bytes], pause_s: float, pause_before_end_s: float) -> None:
        self._chunks = chunks
        self._pause_s = pause_s
        self._pause_before_end_s = pause_before_end_s

    async def stream(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            await anyio.sleep(self._pause_s)
            yield chunk
        await anyio.sleep(self._pause_before_end_s)
        yield b""


async def consume(
    request: StreamedRequest,
    timeouts: TransferTimeouts,
    work_per_chunk_s: float,
    declared: int | None = None,
) -> int:
    """Lê o corpo numa worker thread, como `receive_content`, gastando `work_per_chunk_s` em cada
    pedaço (gravação e hash do servidor)."""

    def read() -> int:
        received = 0
        for chunk in request_body_chunks(cast(Request, request), timeouts, declared):
            time.sleep(work_per_chunk_s)
            received += len(chunk)
        return received

    return await anyio.to_thread.run_sync(read)


@pytest.mark.anyio
async def test_piso_de_vazao_conta_pelo_relogio_e_nao_so_pela_espera_do_cliente() -> None:
    # O cliente manda 1 B a cada 1 ms e o servidor gasta 10 ms em cada pedaço: pela espera o envio
    # pareceria ter 1 KB/s, mas pelo relógio entram ~90 B/s, abaixo do piso. Pedaços minúsculos
    # não podem esconder um envio lento atrás do tempo do servidor e segurar a vaga.
    timeouts = TransferTimeouts(
        total=timedelta(seconds=10),
        idle=timedelta(seconds=10),
        min_rate_bytes_per_s=500,
        min_rate_grace=timedelta(milliseconds=50),
    )
    request = StreamedRequest([b"x"] * 100, pause_s=0.001, pause_before_end_s=0)

    with pytest.raises(TransferTooSlowError, match="vazão"):
        await consume(request, timeouts, work_per_chunk_s=0.01)


@pytest.mark.anyio
async def test_envio_que_nao_termina_o_tamanho_declarado_no_prazo_e_recusado() -> None:
    # Piso de 10 B/s e 100 B/s chegando: só o tamanho declarado (2000 B em 1 s exigem 2000 B/s)
    # recusa o envio depois da carência.
    timeouts = TransferTimeouts(
        total=timedelta(seconds=1),
        idle=timedelta(seconds=10),
        min_rate_bytes_per_s=10,
        min_rate_grace=timedelta(milliseconds=50),
    )
    request = StreamedRequest([b"x"] * 20, pause_s=0.01, pause_before_end_s=0)

    with pytest.raises(TransferTooSlowError):
        await consume(request, timeouts, work_per_chunk_s=0, declared=2000)


@pytest.mark.anyio
async def test_fim_do_corpo_nao_e_cobrado_pelo_piso_de_vazao() -> None:
    # Os 100 B chegam de uma vez; o `b""` final vem 300 ms depois. Cobrado no fim, ficaria em
    # ~330 B/s, abaixo do piso, com o corpo inteiro já recebido.
    timeouts = TransferTimeouts(
        total=timedelta(seconds=10),
        idle=timedelta(seconds=10),
        min_rate_bytes_per_s=1000,
        min_rate_grace=timedelta(milliseconds=100),
    )
    request = StreamedRequest([b"x" * 100], pause_s=0, pause_before_end_s=0.3)

    assert await consume(request, timeouts, work_per_chunk_s=0) == 100


class Recorder:
    def __init__(self) -> None:
        self.closed = 0

    def close(self) -> None:
        self.closed += 1


def response_for(
    content: bytes, recorder: Recorder, timeouts: TransferTimeouts
) -> DownloadResponse:
    return DownloadResponse(
        io.BytesIO(content),
        size=len(content),
        filename="x",
        timeouts=timeouts,
        on_close=recorder.close,
    )


async def receive() -> Message:
    await anyio.sleep_forever()
    raise AssertionError("inalcançável")


@pytest.mark.anyio
async def test_download_completo_encerra_uma_vez() -> None:
    recorder = Recorder()
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    await response_for(b"abc", recorder, GENEROUS)(HTTP_SCOPE, receive, send)

    assert b"".join(m.get("body", b"") for m in sent) == b"abc"
    assert recorder.closed == 1


@pytest.mark.anyio
async def test_cliente_que_desconecta_no_meio_ainda_encerra_o_download() -> None:
    recorder = Recorder()

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body":
            raise OSError("conexão encerrada pelo cliente")

    with pytest.raises(ClientDisconnect):
        await response_for(b"abc", recorder, GENEROUS)(HTTP_SCOPE, receive, send)

    assert recorder.closed == 1


@pytest.mark.anyio
async def test_cliente_que_para_de_ler_e_cortado_e_o_download_encerrado() -> None:
    recorder = Recorder()
    timeouts = TransferTimeouts(total=timedelta(seconds=10), idle=timedelta(milliseconds=100))

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body":
            await anyio.sleep_forever()

    with pytest.raises(TransferTimeoutError):
        await response_for(b"abc", recorder, timeouts)(HTTP_SCOPE, receive, send)

    assert recorder.closed == 1


@pytest.mark.anyio
async def test_download_pede_ao_proxy_que_nao_bufferize() -> None:
    # Com buffer, o Nginx esvaziaria a API em segundos e a vaga voltaria com o cliente lento ainda
    # baixando do `proxy_temp`.
    response = response_for(b"x" * 10, Recorder(), GENEROUS)

    assert (b"x-accel-buffering", b"no") in response.raw_headers
