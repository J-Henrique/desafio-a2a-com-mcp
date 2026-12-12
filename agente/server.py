"""
Agente A2A — servidor em 7300.

Serve Agent Card em /.well-known/agent-card.json
E responde a SendMessage/GetTask em /a2a (JSON-RPC).
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from uvicorn import Config, Server

from mcp_client import MCP_URL, reservar as mcp_reservar
from task_manager import (
    TASK_STATE_CANCELED,
    TASK_STATE_COMPLETED,
    TASK_STATE_FAILED,
    TASK_STATE_INPUT_REQUIRED,
    TASK_STATE_SUBMITTED,
    TASK_STATE_WORKING,
    TaskManager,
)


def _log(msg: str) -> None:
    print(f"[agente-a2a] {msg}", file=sys.stderr)


# ── Task Manager ───────────────────────────────────────────────────────

manager = TaskManager()


# ── Agent Card ─────────────────────────────────────────────────────────

AGENT_CARD = {
    "name": "Central de Salas",
    "description": "Reserva salas de reuniao da Hill Valley Tech.",
    "provider": {
        "organization": "Hill Valley Tech",
        "url": "https://hillvalley.example",
    },
    "version": "1.0.0",
    "supportedInterfaces": [
        {
            "url": "http://127.0.0.1:7300/a2a",
            "protocolBinding": "JSONRPC",
            "protocolVersion": "1.0",
        }
    ],
    "capabilities": {
        "streaming": False,
        "pushNotifications": False,
        "extendedAgentCard": False,
    },
    "defaultInputModes": ["text/plain"],
    "defaultOutputModes": ["text/plain"],
    "skills": [
        {
            "id": "reservar-sala",
            "name": "Reservar sala",
            "description": "Reserva uma sala em um intervalo. Se houver conflito, pergunta qual alternativa usar.",
            "tags": ["salas", "agenda"],
            "inputModes": ["text/plain"],
            "outputModes": ["text/plain"],
            "examples": [
                "reservar sala=sala-garagem inicio=2026-11-03T14:00:00-03:00 fim=2026-11-03T15:00:00-03:00 responsavel=Marty"
            ],
        }
    ],
}


# ── Parser ─────────────────────────────────────────────────────────────

MCP_CLIENT_LOCK = asyncio.Lock()


def _parse_reservar(text: str) -> dict[str, str] | None:
    """Parse 'reservar sala=X inicio=Y fim=Z responsavel=W'."""
    try:
        parts = text.split(maxsplit=1)
        if parts[0] != "reservar":
            return None
        rest = parts[1]
    except (IndexError, ValueError):
        return None
    args: dict[str, str] = {}
    for token in rest.split():
        if "=" not in token:
            return None
        k, v = token.split("=", 1)
        args[k] = v
    for key in ("sala", "inicio", "fim", "responsavel"):
        if key not in args:
            return None
    return args


def _parse_escolha(text: str) -> str | None:
    """Parse 'escolha=<id>' ou 'escolha=recusar'."""
    text = text.strip()
    if text.startswith("escolha="):
        return text.split("=", 1)[1]
    return None


# ── JSON-RPC ────────────────────────────────────────────────────────────


def _rpc_error(id_val: Any, code: int, msg: str) -> JSONResponse:
    return JSONResponse(
        {"jsonrpc": "2.0", "id": id_val, "error": {"code": code, "message": msg}},
        status_code=200,
    )


def _rpc_result(id_val: Any, data: Any) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": id_val, "result": data})


# ── Handlers ────────────────────────────────────────────────────────────


async def handle_send_message(params: dict, traceparent: str) -> JSONResponse:
    msg = params.get("message", {})
    msg_id = msg.get("messageId", "msg-unknown")
    text = msg.get("parts", [{}])[0].get("text", "")
    task_id = msg.get("taskId")

    # Continuacao
    if task_id:
        task = manager.obter(task_id)
        if not task:
            return _rpc_error(None, -32602, "Task not found")
        if task.is_terminal:
            return _rpc_error(None, -32602, "Task is in terminal state")

        escolha = _parse_escolha(text)
        if escolha:
            return await _processar_escolha(task, escolha)
        return _rpc_error(None, -32602, "Invalid continuation")

    # Nova Task
    args = _parse_reservar(text)
    if not args:
        return _rpc_error(None, -32602, "Invalid request format: use 'reservar sala=... inicio=... fim=... responsavel=...'")

    task = manager.criar()
    manager.add_history(task, "ROLE_USER", text, msg_id)
    _log(f"task {task.id}: nova reserva sala={args['sala']}")

    return await _processar_reserva(task, args, traceparent)


async def _processar_reserva(task: "Task", args: dict[str, str], traceparent: str) -> JSONResponse:
    task.state = TASK_STATE_WORKING

    try:
        from mcp import Client as MCPClient
        from mcp.types import InputRequiredResult

        async with MCPClient(MCP_URL) as mcp:
            result = await mcp_reservar(
                mcp, args["sala"], args["inicio"], args["fim"], args["responsavel"],
            )

            if isinstance(result, InputRequiredResult):
                task.state = TASK_STATE_INPUT_REQUIRED
                task.request_state = result.request_state
                task.mcp_args = args

                ir = result.input_requests
                task.elicitation_key = list(ir.keys())[0]
                schema = ir[task.elicitation_key].params.requested_schema
                alts = schema["properties"]["sala"].get("enum") or [schema["properties"]["sala"]["const"]]
                alt_text = ", ".join(alts)
                task.message_text = f"alternativas: {alt_text}"
                manager.add_history(task, "ROLE_AGENT", task.message_text)
                _log(f"task {task.id}: pausada INPUT_REQUIRED, alternativas: {alt_text}")
            else:
                sc = result.structured_content
                text_msg = f"Reserva {sc['reserva']} confirmada na {sc['sala']}."
                task.state = TASK_STATE_COMPLETED
                task.message_text = text_msg
                task.request_state = None
                artifact_text = json.dumps(sc)
                manager.add_history(task, "ROLE_AGENT", text_msg)
                manager.add_artifact(task, "reserva", artifact_text)
                _log(f"task {task.id}: completa, {sc['reserva']}")

    except Exception as exc:
        task.state = TASK_STATE_FAILED
        error_text = str(exc)
        task.message_text = error_text
        manager.add_history(task, "ROLE_AGENT", error_text)
        _log(f"task {task.id}: failed - {error_text}")

    return _rpc_result(None, {"task": task.to_dict()})


async def _processar_escolha(task: "Task", escolha: str) -> JSONResponse:
    if escolha == "recusar":
        task.state = TASK_STATE_CANCELED
        task.message_text = "Reserva cancelada."
        task.request_state = None
        manager.add_history(task, "ROLE_AGENT", task.message_text)
        _log(f"task {task.id}: cancelada pelo usuario")
        return _rpc_result(None, {"task": task.to_dict()})

    # Escolheu uma alternativa
    args = task.mcp_args or {}
    task.state = TASK_STATE_WORKING

    try:
        from mcp import Client as MCPClient
        from mcp.types import InputRequiredResult

        # Retry
        key = task.elicitation_key or "__main__:escolha_de_sala"
        async with MCPClient(MCP_URL) as mcp:
            result = await mcp_reservar(
                mcp, args.get("sala", ""), args.get("inicio", ""),
                args.get("fim", ""), args.get("responsavel", ""),
                input_responses={key: {"action": "accept", "content": {"sala": escolha}}},
                request_state=task.request_state,
            )

            if isinstance(result, InputRequiredResult):
                # Ainda precisa de mais escolha (nao esperado mas tratado)
                task.state = TASK_STATE_INPUT_REQUIRED
                sc = result.input_requests
                chave = list(sc.keys())[0]
                schema = sc[chave].params.requested_schema
                alts = schema["properties"]["sala"].get("enum") or [schema["properties"]["sala"]["const"]]
                alt_text = ", ".join(alts)
                task.mesage_text = f"alternativas: {alt_text}"
                manager.add_history(task, "ROLE_AGENT", task.mesage_text)
                return _rpc_result(None, {"task": task.to_dict()})

            sc = result.structured_content
            text_msg = f"Reserva {sc['reserva']} confirmada na {sc['sala']}."
            task.state = TASK_STATE_COMPLETED
            task.message_text = text_msg
            task.request_state = None
            artifact_text = json.dumps(sc)
            manager.add_history(task, "ROLE_AGENT", text_msg)
            manager.add_artifact(task, "reserva", artifact_text)
            _log(f"task {task.id}: retry completa, {sc['reserva']}")

    except Exception as exc:
        task.state = TASK_STATE_FAILED
        error_text = str(exc)
        task.message_text = error_text
        manager.add_history(task, "ROLE_AGENT", error_text)
        _log(f"task {task.id}: retry failed - {error_text}")

    return _rpc_result(None, {"task": task.to_dict()})


async def handle_get_task(params: dict) -> JSONResponse:
    task_id = params.get("id")
    if not task_id:
        return _rpc_error(None, -32602, "Missing task id")
    task = manager.obter(task_id)
    if not task:
        return _rpc_error(None, -32602, "Task not found")
    return _rpc_result(None, {"task": task.to_dict()})


# ── HTTP Routes ───────────────────────────────────────────────────────


async def agent_card(request: Request) -> JSONResponse:
    return JSONResponse(AGENT_CARD)


async def a2a_handler(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
            status_code=400,
        )

    rpc_method = body.get("method")
    rpc_id = body.get("id")
    params = body.get("params", {})
    traceparent = request.headers.get("traceparent", "")

    if rpc_method == "SendMessage":
        return await handle_send_message(params, traceparent)
    elif rpc_method == "GetTask":
        return await handle_get_task(params)
    else:
        return _rpc_error(rpc_id, -32601, "Method not found")


# ── Starlette App ──────────────────────────────────────────────────────

routes = [
    Route("/.well-known/agent-card.json", endpoint=agent_card, methods=["GET"]),
    Route("/a2a", endpoint=a2a_handler, methods=["POST"]),
]

app = Starlette(routes=routes)


# ── Entrypoint ─────────────────────────────────────────────────────────

if __name__ == "__main__":
    _log("agente A2A subindo em http://localhost:7300")
    server = Config(app, host="127.0.0.1", port=7300)
    Server(config=server).run()