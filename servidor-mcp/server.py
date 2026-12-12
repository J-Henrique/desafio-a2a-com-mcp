"""
Servidor MCP — Central de Salas da Hill Valley Tech.

Transporte Streamable HTTP stateless em http://localhost:7301/mcp.
"""

import json
import os
import sys
from pathlib import Path
from typing import Any

from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.request_state import RequestStateSecurity
from mcp.shared.exceptions import MCPError
from mcp.types import (
    ElicitRequest,
    ElicitRequestFormParams,
    InputRequiredResult,
    MISSING_REQUIRED_CLIENT_CAPABILITY,
)
from pydantic import BaseModel

from dados import (
    alternativas_livres,
    carregar_reservas,
    carregar_salas,
    conflitos_no_intervalo,
    parse_iso,
    sala_existe,
    validar_politica,
)

DADOS_DIR = Path(__file__).resolve().parent.parent / "dados"

# ── Estado em memória ──────────────────────────────────────────────────────────

_reservas: list[dict] = carregar_reservas()
_proximo_id: int = max(int(r["id"].split("-")[1]) for r in _reservas) + 1 if _reservas else 1


def nova_reserva_id() -> str:
    global _proximo_id
    rid = f"res-{_proximo_id:04d}"
    _proximo_id += 1
    return rid


# ── Middleware: logging no stderr ──────────────────────────────────────


class StderrLoggingMiddleware:
    """Registra método, id e traceparent de cada request no stderr."""

    async def __call__(
        self,
        ctx: ServerRequestContext[Any, Any],
        call_next: CallNext,
    ) -> HandlerResult:
        meta = ctx.meta or {}
        traceparent = meta.get("traceparent", "")
        print(
            f"[mcp] method={ctx.method} id={ctx.request_id} traceparent={traceparent}",
            file=sys.stderr,
        )
        return await call_next(ctx)


# ── Segredo do requestState ────────────────────────────────────────────


def _obter_request_state_security() -> RequestStateSecurity:
    secret_hex = os.environ.get("REQUEST_STATE_SECRET", "")
    if not secret_hex:
        print(
            "[mcp] AVISO: REQUEST_STATE_SECRET nao definido. "
            "requestState sem protecao de integridade.",
            file=sys.stderr,
        )
        return RequestStateSecurity.ephemeral(ttl=600.0)
    if len(secret_hex) < 64:
        print(
            f"[mcp] AVISO: REQUEST_STATE_SECRET tem apenas {len(secret_hex)} chars "
            f"({len(bytes.fromhex(secret_hex))} bytes). "
            "Minimo recomendado: 32 bytes (64 hex).",
            file=sys.stderr,
        )
    secret = bytes.fromhex(secret_hex)
    return RequestStateSecurity(keys=[secret], ttl=600.0)


# ── Modelos de saída ────────────────────────────────────────────────────


class SalaOut(BaseModel):
    id: str
    nome: str
    capacidade: int
    recursos: list[str]


class ListaDeSalas(BaseModel):
    salas: list[SalaOut]


class ConflitoOut(BaseModel):
    id: str
    inicio: str
    fim: str
    responsavel: str


class Disponibilidade(BaseModel):
    sala: str
    livre: bool
    conflitos: list[ConflitoOut]


class ReservaOut(BaseModel):
    reserva: str | None = None
    reservado: bool = True
    sala: str | None = None
    inicio: str | None = None
    fim: str | None = None
    responsavel: str | None = None
    politica: str | None = None
    motivo: str | None = None


# ── Helpers ────────────────────────────────────────────────────────────


def _tem_elicitation_form(ctx: Context | None) -> bool:
    """Verifica capability de elicitation no _meta DO REQUEST, nao da sessao."""
    if ctx is None or ctx.request_context is None:
        return False
    meta = ctx.request_context.meta
    if meta is None:
        return False
    # Tenta as duas chaves: curta (parseada pelo SDK) e longa (raw wire)
    caps = meta.get("clientCapabilities") or meta.get("io.modelcontextprotocol/clientCapabilities")
    if caps is None:
        return False
    if hasattr(caps, "elicitation"):
        elicitation = caps.elicitation
    else:
        elicitation = caps.get("elicitation")
    if elicitation is None:
        return False
    if hasattr(elicitation, "form"):
        return elicitation.form is not None
    return elicitation.get("form") is not None


# ── Resource: politica://uso ───────────────────────────────────────────


def _politica_versao() -> str:
    """Extrai a versão da política da primeira linha do arquivo."""
    texto = _politica_texto()
    primeira = texto.strip().split("\n")[0]
    return primeira.removeprefix("versao:").strip()


def _politica_texto() -> str:
    caminho = DADOS_DIR / "politica-de-uso.md"
    return caminho.read_text(encoding="utf-8")


# ── MCPServer ──────────────────────────────────────────────────────────

server = MCPServer(
    name="central-de-salas",
    version="1.0.0",
    title="Central de Salas",
    description="Gerencia as 5 salas de reuniao da Hill Valley Tech.",
    middleware=[StderrLoggingMiddleware()],
    request_state_security=_obter_request_state_security(),
)


@server.resource(
    uri="politica://uso",
    name="Politica de Uso",
    description="Regras de uso das salas de reuniao.",
    mime_type="text/markdown",
)
def politica_uso() -> str:
    return _politica_texto()


# Usa a versão lida do resource em vez de hardcoded
POLITICA_VERSAO = _politica_versao()


@server.tool(
    name="listar_salas",
    description="Lista todas as salas com capacidade e recursos.",
)
def listar_salas() -> ListaDeSalas:
    salas = carregar_salas()
    return ListaDeSalas(salas=[SalaOut(**s) for s in salas])


@server.tool(
    name="consultar_disponibilidade",
    description="Diz se uma sala esta livre no intervalo, e quais reservas conflitam.",
)
def consultar_disponibilidade(sala: str, inicio: str, fim: str) -> Disponibilidade:
    salas = carregar_salas()
    validar_politica(sala, inicio, fim, salas)

    inicio_dt = parse_iso(inicio)
    fim_dt = parse_iso(fim)
    conflitos = conflitos_no_intervalo(sala, inicio_dt, fim_dt, _reservas)

    return Disponibilidade(
        sala=sala,
        livre=len(conflitos) == 0,
        conflitos=[ConflitoOut(**c) for c in conflitos],
    )


@server.tool(
    name="reservar_sala",
    description="Reserva uma sala. Se o intervalo estiver ocupado, pergunta qual alternativa usar.",
)
def reservar_sala(
    sala: str,
    inicio: str,
    fim: str,
    responsavel: str,
    ctx: Context | None = None,
) -> ReservaOut | InputRequiredResult:
    salas = carregar_salas()
    validar_politica(sala, inicio, fim, salas)

    sala_obj = sala_existe(sala, salas)
    inicio_dt = parse_iso(inicio)
    fim_dt = parse_iso(fim)

    conflitos = conflitos_no_intervalo(sala, inicio_dt, fim_dt, _reservas)

    # Retry: input_responses + requestState
    rs_plaintext: str | None = None
    if ctx is not None and ctx.request_context is not None:
        params = ctx.request_context.params or {}
        rs_plaintext = params.get("requestState")

    if rs_plaintext:
        state = json.loads(rs_plaintext)
        sala = state["sala"]
        inicio = state["inicio"]
        fim = state["fim"]
        responsavel = state["responsavel"]

        sala_obj = sala_existe(sala, salas)
        inicio_dt = parse_iso(inicio)
        fim_dt = parse_iso(fim)

        input_resp = ctx.input_responses if ctx else {}
        for key, resp in input_resp.items():
            action = resp.action if hasattr(resp, "action") else resp.get("action")
            content = resp.content if hasattr(resp, "content") else resp.get("content")

            if action in ("decline", "cancel"):
                return ReservaOut(reservado=False, motivo="recusado")

            escolha = dict(content).get("sala") if content else None
            if escolha:
                sala = escolha
                break

        alt_ids = [a["id"] for a in alternativas_livres(sala_obj, inicio_dt, fim_dt, salas, _reservas)]
        if sala not in alt_ids:
            raise ToolError(f"Sala invalida: {sala}")

        reserva = {
            "id": nova_reserva_id(),
            "sala": sala,
            "inicio": inicio,
            "fim": fim,
            "responsavel": responsavel,
        }
        _reservas.append(reserva)
        return ReservaOut(
            reserva=reserva["id"],
            reservado=True,
            sala=sala,
            inicio=inicio,
            fim=fim,
            responsavel=responsavel,
            politica=POLITICA_VERSAO,
        )

    # Primeiro request: conflito?
    if conflitos:
        alternativas = alternativas_livres(sala_obj, inicio_dt, fim_dt, salas, _reservas)
        if not alternativas:
            raise ToolError("Sem alternativas disponiveis no intervalo")

        # Checar capability
        if not _tem_elicitation_form(ctx):
            raise MCPError(
                code=MISSING_REQUIRED_CLIENT_CAPABILITY,
                message=(
                    "Client did not declare the form elicitation capability "
                    "required by resolver '__main__:escolha_de_sala'"
                ),
                data={
                    "requiredCapabilities": {
                        "elicitation": {"form": {}}
                    }
                },
            )

        alt_ids = [a["id"] for a in alternativas]
        if len(alt_ids) == 1:
            schema_field: dict[str, Any] = {
                "type": "string",
                "const": alt_ids[0],
                "title": "Sala",
                "description": "Sala alternativa escolhida",
            }
        else:
            schema_field = {
                "type": "string",
                "enum": alt_ids,
                "title": "Sala",
                "description": "Sala alternativa escolhida",
            }

        requested_schema: dict[str, Any] = {
            "type": "object",
            "properties": {"sala": schema_field},
            "required": ["sala"],
        }

        payload = json.dumps({
            "sala": sala,
            "inicio": inicio,
            "fim": fim,
            "responsavel": responsavel,
        })

        return InputRequiredResult(
            request_state=payload,
            input_requests={
                "__main__:escolha_de_sala": ElicitRequest(
                    params=ElicitRequestFormParams(
                        mode="form",
                        message="A sala pedida esta ocupada nesse intervalo. Escolha uma alternativa.",
                        requested_schema=requested_schema,
                    ),
                ),
            },
        )

    # Caminho feliz: sem conflitos
    reserva = {
        "id": nova_reserva_id(),
        "sala": sala,
        "inicio": inicio,
        "fim": fim,
        "responsavel": responsavel,
    }
    _reservas.append(reserva)
    return ReservaOut(
        reserva=reserva["id"],
        reservado=True,
        sala=sala,
        inicio=inicio,
        fim=fim,
        responsavel=responsavel,
        politica=POLITICA_VERSAO,
    )


# ── Entrypoint ─────────────────────────────────────────────────────────

if __name__ == "__main__":
    import asyncio

    async def main() -> None:
        print("[servidor-mcp] subindo em http://localhost:7301/mcp", file=sys.stderr)
        await server.run_streamable_http_async(
            host="127.0.0.1",
            port=7301,
            streamable_http_path="/mcp",
            stateless_http=True,
            json_response=False,
        )

    asyncio.run(main())