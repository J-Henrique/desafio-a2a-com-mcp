"""
Cliente MCP — fala com o servidor via Streamable HTTP.

Operacoes: tools/list, resources/read, tools/call com ciclo MRTR.
Usa mcp.Client com URL — ele gerencia transporte e inicializacao.
"""

from __future__ import annotations

import sys
from typing import Any

from mcp import Client
from mcp.shared.context import RequestParamsMeta
from mcp.types import (
    CallToolResult,
    ClientCapabilities,
    ElicitationCapability,
    FormElicitationCapability,
    Implementation,
    InputRequiredResult,
)

MCP_URL = "http://127.0.0.1:7301/mcp"

CLIENT_INFO = Implementation(name="agente-central-de-salas", version="1.0.0")

_mcp_client: Client | None = None


async def iniciar_cliente() -> Client:
    """Cria e entra um MCPClient persistente. Só chama uma vez no startup."""
    global _mcp_client
    _mcp_client = Client(MCP_URL)
    await _mcp_client.__aenter__()
    _log("MCP client persistente iniciado")
    return _mcp_client


def obter_cliente() -> Client:
    """Devolve o cliente MCP persistente."""
    assert _mcp_client is not None, "iniciar_cliente() não foi chamado"
    return _mcp_client


async def fechar_cliente() -> None:
    """Fecha o cliente MCP persistente."""
    global _mcp_client
    if _mcp_client is not None:
        await _mcp_client.__aexit__(None, None, None)
        _mcp_client = None
        _log("MCP client persistente fechado")


def _log(msg: str) -> None:
    print(f"[agente-cliente] {msg}", file=sys.stderr)


def _build_meta(traceparent: str = "") -> RequestParamsMeta:
    caps = ClientCapabilities(
        elicitation=ElicitationCapability(form=FormElicitationCapability()),
    )
    meta: RequestParamsMeta = {
        "protocolVersion": "2026-07-28",
        "clientCapabilities": caps,
        "clientInfo": CLIENT_INFO,
    }
    if traceparent:
        meta["traceparent"] = traceparent
    return meta


async def descobrir_tools(client: Client) -> list[dict[str, Any]]:
    result = await client.session.list_tools()
    tools = [t.model_dump() for t in result.tools]
    names = [t["name"] for t in tools]
    _log(f"{len(tools)} tools: {names}")
    return tools


async def ler_politica(client: Client) -> tuple[str, str]:
    result = await client.session.read_resource("politica://uso")
    texto = result.contents[0].text
    versao = texto.strip().split("\n")[0].removeprefix("versao:").strip()
    _log(f"politica: versao={versao}")
    return versao, texto


async def reservar(
    client: Client,
    sala: str,
    inicio: str,
    fim: str,
    responsavel: str,
    *,
    input_responses: dict[str, Any] | None = None,
    request_state: str | None = None,
    traceparent: str = "",
) -> CallToolResult | InputRequiredResult:
    return await client.session.call_tool(
        "reservar_sala",
        arguments={
            "sala": sala,
            "inicio": inicio,
            "fim": fim,
            "responsavel": responsavel,
        },
        input_responses=input_responses,
        request_state=request_state,
        meta=_build_meta(traceparent),
        allow_input_required=True,
    )