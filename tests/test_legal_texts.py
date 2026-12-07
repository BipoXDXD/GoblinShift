"""Textos jurídicos (docs/legal) e a versão aceita pelas contas (1.8; ADR 029).

O aceite é um só para os dois textos e grava `CURRENT_TERMS_VERSION`: o cabeçalho de cada texto
precisa declarar essa mesma versão, e o histórico no fim precisa registrá-la com a data de
vigência. Assim, mudar uma cláusula sem subir a constante (ou o contrário) reprova a suíte.
"""

import re
from datetime import timedelta
from pathlib import Path

import pytest

from goblinshift.capacity.ledger import RELEASED_RETENTION
from goblinshift.entrypoints.api.cookies import CSRF_COOKIE, LOGIN_COOKIE, SESSION_COOKIE
from goblinshift.files.limits import (
    ARTIFACT_TTL,
    INCOMPLETE_UPLOAD_TTL,
    READY_UPLOAD_TTL,
    UPLOAD_MAX_LIFETIME,
    UPLOAD_REQUEST_KEY_TTL,
    USED_INPUT_TTL,
)
from goblinshift.files.retention import FILE_ROWS_AFTER, NAME_AFTER
from goblinshift.identity import CURRENT_TERMS_VERSION
from goblinshift.identity.accounts import KEY_RETENTION
from goblinshift.identity.audit import AuditEventType
from goblinshift.identity.login_state import LOGIN_STATE_TTL
from goblinshift.identity.purge import AUDIT_RETENTION, PENDING_RETENTION, WEB_SESSION_RETENTION
from goblinshift.runs.acceptance import IDEMPOTENCY_TTL
from goblinshift.runs.retention import ANONYMIZE_AFTER, DELETE_AFTER

ROOT = Path(__file__).resolve().parent.parent
LEGAL = ROOT / "docs" / "legal"
TEXTS = [LEGAL / "termos-de-uso.md", LEGAL / "aviso-de-privacidade.md"]
SERVICE_ORIGIN = "https://goblinshift.dev"
HISTORY_HEADING = "## Histórico de versões"
ISO_DATE = r"\d{4}-\d{2}-\d{2}"


def header_field(text: str, field: str) -> str:
    match = re.search(rf"^- \*\*{field}:\*\* (.+)$", text, re.MULTILINE)
    assert match is not None, f"cabeçalho sem {field}"
    return match.group(1).strip()


def history_rows(text: str) -> list[tuple[str, str]]:
    """Linhas (versão, data) da tabela do histórico, na ordem do arquivo."""
    assert HISTORY_HEADING in text, "texto sem histórico de versões"
    section = text.split(HISTORY_HEADING, 1)[1]
    rows = re.findall(rf"^\| `?([^|`]+?)`? \| ({ISO_DATE}) \|", section, re.MULTILINE)
    return [(version.strip(), date) for version, date in rows]


@pytest.mark.parametrize("path", TEXTS, ids=lambda path: path.name)
def test_cabecalho_declara_a_versao_aceita_pelas_contas(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    assert header_field(text, "Versão") == CURRENT_TERMS_VERSION


@pytest.mark.parametrize("path", TEXTS, ids=lambda path: path.name)
def test_cabecalho_declara_vigencia_e_endereco(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    assert re.fullmatch(ISO_DATE, header_field(text, "Vigência"))
    assert header_field(text, "Endereço do serviço") == SERVICE_ORIGIN


@pytest.mark.parametrize("path", TEXTS, ids=lambda path: path.name)
def test_historico_termina_na_versao_vigente_com_a_data_de_vigencia(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    rows = history_rows(text)

    assert len(rows) >= 2
    assert rows[-1] == (CURRENT_TERMS_VERSION, header_field(text, "Vigência"))
    assert len({version for version, _ in rows}) == len(rows)


def test_os_dois_textos_tem_a_mesma_vigencia() -> None:
    terms, privacy = (path.read_text(encoding="utf-8") for path in TEXTS)

    assert header_field(terms, "Vigência") == header_field(privacy, "Vigência")


CONTROLLER = "Return to Monkey Corporation (CNPJ em registro), de Curitiba (PR)"
PRIVACY_CHANNEL = "privacidade@goblinshift.dev"
# CPF com ou sem pontuação: o controlador publica nome e cidade, nunca documento.
CPF = r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"


@pytest.mark.parametrize("path", TEXTS, ids=lambda path: path.name)
def test_identifica_o_controlador_com_nome_cidade_e_canal(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    section = text.split("\n## 2.", 1)[0]

    assert CONTROLLER in section
    assert PRIVACY_CHANNEL in section
    assert "nome completo do controlador" not in text
    assert "pessoa física" not in text


@pytest.mark.parametrize("path", TEXTS, ids=lambda path: path.name)
def test_nao_publica_cpf(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    assert re.search(CPF, text) is None


PUBLIC_TEXTS = {"termos-de-uso.md", "aviso-de-privacidade.md"}
WEB = ROOT / "web"
_LEGAL_IMPORT = re.compile(r"""["'][./]*docs/legal/([^"'?]+)""")


def test_interface_importa_so_os_dois_textos_publicos() -> None:
    """Notas internas e rascunhos dos LIAs (J-23 a J-25) ficam fora do build da SPA."""
    imported = {
        match.group(1)
        for folder in ("src", "e2e")
        for path in (WEB / folder).rglob("*.ts*")
        for match in _LEGAL_IMPORT.finditer(path.read_text(encoding="utf-8"))
    }

    assert imported == PUBLIC_TEXTS


# Restos do rascunho que não podem chegar ao texto vigente: marcação a definir, aviso de
# rascunho e notas ao revisor.
DRAFT_LEFTOVERS = ["[[A DEFINIR", "rascunho", "RASCUNHO", "Nota para a revisão"]


@pytest.mark.parametrize("path", TEXTS, ids=lambda path: path.name)
def test_texto_vigente_nao_tem_resto_de_rascunho(path: Path) -> None:
    text = path.read_text(encoding="utf-8").split(HISTORY_HEADING, 1)[0]
    without_draft_key = re.sub(r"`gs-rascunho:[^`]*`", "", text)

    for leftover in DRAFT_LEFTOVERS:
        assert leftover not in without_draft_key, leftover


def test_versao_vigente_nao_e_rascunho() -> None:
    assert "rascunho" not in CURRENT_TERMS_VERSION


LIAS = ["lia-j23-auditoria-e-antiabuso.md", "lia-j24-telemetria.md", "lia-j25-backup.md"]


@pytest.mark.parametrize("name", LIAS)
def test_lia_e_registro_interno_fora_do_build(name: str) -> None:
    text = (LEGAL / name).read_text(encoding="utf-8")

    assert "**Registro interno, não publicar.**" in text
    assert "Nada daqui entra no build da SPA" in text or "Fora do build da SPA" in text
    assert "RASCUNHO" not in text
    assert "Perguntas ao revisor" not in text


def test_aviso_nomeia_os_cookies_que_o_servidor_grava() -> None:
    # Renomear um cookie no código sem revisar o aviso (ou o contrário) reprova aqui; a revisão
    # sem nova versão fica registrada no histórico, como a de 2026-11-27.
    cookies = (LEGAL / "aviso-de-privacidade.md").read_text().split("## 9. Cookies", 1)[1]
    table = re.findall(r"^\| `([^`]+)` \|", cookies.split("\n\n## ", 1)[0], re.MULTILINE)

    assert table == [SESSION_COOKIE, CSRF_COOKIE, LOGIN_COOKIE]


def _privacy_section(heading: str, next_heading: str) -> str:
    text = (LEGAL / "aviso-de-privacidade.md").read_text(encoding="utf-8")
    after = text.split(heading, 1)[1]
    return after.split(next_heading, 1)[0]


def _collapsed_privacy_section(heading: str, next_heading: str) -> str:
    return " ".join(_privacy_section(heading, next_heading).split())


AUDIT_EVENT_PHRASES: dict[AuditEventType, str] = {
    AuditEventType.LOGIN_SUCCEEDED: "login bem-sucedido",
    AuditEventType.LOGIN_FAILED: "falha de login",
    AuditEventType.LOGOUT: "logout",
    AuditEventType.LOGOUT_ALL: "encerramento de todas as sessões e chaves",
    AuditEventType.KEY_ISSUED: "emissão de chave de API",
    AuditEventType.KEY_REVOKED: "revogação de chave de API",
    AuditEventType.REAUTH_REQUIRED: "exigência de login recente",
    AuditEventType.CSRF_FAILED: "falha de proteção CSRF",
    AuditEventType.ACCESS_DENIED: "negação de autorização",
    AuditEventType.ACCOUNT_DELETION_REQUESTED: "pedido de exclusão de conta",
    AuditEventType.ACCOUNT_BLOCKED: "bloqueio de conta",
    AuditEventType.ACCOUNT_UNBLOCKED: "desbloqueio de conta",
    AuditEventType.TERMS_ACCEPTED: "aceite dos termos e do aviso",
    AuditEventType.ACCOUNT_LIMITS_CHANGED: "alteração de limites da conta",
    AuditEventType.ACCOUNT_CREATED: "criação de conta pelo administrador",
    AuditEventType.ACCOUNT_LOOKED_UP: "busca de conta pela telemetria",
    AuditEventType.ACCOUNT_APPROVED: "aprovação de conta pendente",
    AuditEventType.WEBHOOK_CREATED: "criação de webhook",
    AuditEventType.WEBHOOK_SECRET_ROTATED: "rotação de segredo de webhook",
    AuditEventType.WEBHOOK_DELETED: "exclusão de webhook",
}


def test_cada_evento_de_auditoria_tem_frase_no_aviso() -> None:
    assert set(AUDIT_EVENT_PHRASES) == set(AuditEventType)
    assert len(set(AUDIT_EVENT_PHRASES.values())) == len(AuditEventType)

    section = _collapsed_privacy_section("### 3.2. Dados de acesso e segurança", "\n### 3.3.")

    for event, phrase in AUDIT_EVENT_PHRASES.items():
        assert re.search(rf"\b{re.escape(phrase)}\b", section), (
            f"{event.value}: falta {phrase!r} no item 3.2"
        )


def test_aviso_cita_os_campos_extras_da_auditoria() -> None:
    section = _collapsed_privacy_section("### 3.2. Dados de acesso e segurança", "\n### 3.3.")

    assert "quem agiu" in section
    assert "identificador da requisição" in section
    assert "valores antigos e novos" in section


def _duration_text(delta: timedelta) -> str:
    if delta > timedelta(hours=48) and delta.seconds == 0:
        days = delta.days
        return f"{days} {'dia' if days == 1 else 'dias'}"
    if delta >= timedelta(hours=1) and delta.seconds % 3600 == 0:
        hours = int(delta.total_seconds() // 3600)
        return f"{hours} {'hora' if hours == 1 else 'horas'}"
    minutes = int(delta.total_seconds() // 60)
    return f"{minutes} {'minuto' if minutes == 1 else 'minutos'}"


RETENTION_ROWS: dict[str, tuple[timedelta, ...]] = {
    "Upload incompleto": (INCOMPLETE_UPLOAD_TTL,),
    "Upload enviado e não usado": (READY_UPLOAD_TTL, UPLOAD_MAX_LIFETIME),
    "Arquivos usados, resultados, manifesto e relatório": (
        ARTIFACT_TTL,
        USED_INPUT_TTL,
        UPLOAD_MAX_LIFETIME,
    ),
    "Nomes de arquivos, parâmetros e detalhes por arquivo": (ANONYMIZE_AFTER, NAME_AFTER),
    "Histórico resumido das execuções": (DELETE_AFTER, FILE_ROWS_AFTER),
    "Reservas de capacidade liberadas": (RELEASED_RETENTION,),
    "Estado transitório do login": (LOGIN_STATE_TTL,),
    "Sessões encerradas (expiradas ou revogadas)": (WEB_SESSION_RETENTION,),
    "Chaves de API inativas (revogadas ou vencidas)": (KEY_RETENTION,),
    "Eventos de segurança (auditoria)": (AUDIT_RETENTION,),
    "Registros de idempotência (proteção contra pedido repetido)": (
        IDEMPOTENCY_TTL,
        UPLOAD_REQUEST_KEY_TTL,
    ),
    "Conta à espera de liberação (cadastro fechado)": (PENDING_RETENTION,),
}


def test_prazos_do_aviso_saem_das_constantes() -> None:
    section = _privacy_section("## 5. Por quanto tempo guardamos", "\n## 6.")
    rows = {
        cells[0].strip(): cells[1].strip()
        for line in section.splitlines()
        if line.startswith("| ") and not line.startswith("| Dado |") and not line.startswith("|---")
        if len(cells := [part.strip() for part in line.strip("|").split("|")]) >= 2
    }

    for label, deltas in RETENTION_ROWS.items():
        assert label in rows, f"linha ausente no item 5: {label!r}"
        prazo = rows[label]
        for delta in deltas:
            expected = _duration_text(delta)
            assert re.search(rf"\b{re.escape(expected)}\b", prazo), (
                f"{label!r}: esperado {expected!r} em {prazo!r}"
            )

    abuse_label = "Conta bloqueada por abuso: identificador do provedor, nome de exibição e estado"
    abuse_row = rows.get(abuse_label)
    assert abuse_row is not None
    assert "revisão ao menos uma vez por ano" in abuse_row


STORAGE_KEY_SOURCES: list[tuple[Path, str]] = [
    (WEB / "src" / "theme" / "theme.ts", r'const STORAGE_KEY = "([^"]+)"'),
    (WEB / "src" / "notice" / "notice.ts", r'const DISMISSED_KEY = "([^"]+)"'),
    (WEB / "src" / "runs" / "alerts.ts", r'export const ALERTS_KEY = "([^"]+)"'),
    (WEB / "src" / "share" / "inbox.ts", r'export const SHARE_CACHE = "([^"]+)"'),
    (WEB / "src" / "workbench" / "draft.ts", r'const DRAFT_KEY_PREFIX = "([^"]+)"'),
    (WEB / "src" / "i18n" / "locale.ts", r'export const LOCALE_STORAGE_KEY = "([^"]+)"'),
]


def test_aviso_lista_chaves_de_armazenamento_do_front() -> None:
    section = _collapsed_privacy_section("## 9. Cookies", "\n## 10.")

    for path, pattern in STORAGE_KEY_SOURCES:
        match = re.search(pattern, path.read_text(encoding="utf-8"))
        assert match is not None, f"chave não encontrada em {path}"
        key = match.group(1)
        expected_code = f"`{key}*`" if key.endswith(":") else f"`{key}`"
        assert expected_code in section, f"{expected_code} ausente no item 9"

    assert "Cache Storage" in section
    assert "1 hora" in section
    assert "sessionStorage" in section
    assert "30 minutos" in section
    assert "localStorage" in section
    assert "notificações locais" in section.casefold()
