"""
Servidor MCP — Central de Salas da Hill Valley Tech.

Transporte Streamable HTTP stateless em http://localhost:7301/mcp.
"""

import json
import sys
from pathlib import Path
from typing import Any

from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.mcpserver import MCPServer
from mcp.types import Tool
from pydantic import BaseModel, Field

DADOS_DIR = Path(__file__).resolve().parent.parent / "dados"


def carregar_salas() -> list[dict]:
    with open(DADOS_DIR / "salas.json", encoding="utf-8") as f:
        return json.load(f)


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
    return ListaDeSalas(salas=[SalaOut(**s) for s in carregar_salas()])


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
