"""
Servidor MCP — Central de Salas da Hill Valley Tech.

Transporte Streamable HTTP stateless em http://localhost:7301/mcp.
"""

import sys
from typing import Any

from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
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

POLITICA_VERSAO = "2026-11-01"

# ── Estado em memória ──────────────────────────────────────────────────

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


# ── MCPServer ──────────────────────────────────────────────────────────

server = MCPServer(
    name="central-de-salas",
    version="1.0.0",
    title="Central de Salas",
    description="Gerencia as 5 salas de reuniao da Hill Valley Tech.",
    middleware=[StderrLoggingMiddleware()],
)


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
def reservar_sala(sala: str, inicio: str, fim: str, responsavel: str) -> ReservaOut:
    """Cria reserva. Caminho feliz: sala livre ou sem alternativas (erro)."""
    salas = carregar_salas()
    validar_politica(sala, inicio, fim, salas)

    sala_obj = sala_existe(sala, salas)
    inicio_dt = parse_iso(inicio)
    fim_dt = parse_iso(fim)

    conflitos = conflitos_no_intervalo(sala, inicio_dt, fim_dt, _reservas)

    if conflitos:
        alternativas = alternativas_livres(sala_obj, inicio_dt, fim_dt, salas, _reservas)
        # MRTR será implementado na Fase 4.
        raise ToolError("Sem alternativas disponiveis no intervalo")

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