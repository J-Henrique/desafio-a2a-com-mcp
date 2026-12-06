"""Testa o cliente MCP contra o servidor rodando na porta 7301."""
import asyncio
import sys

from mcp import Client
from mcp.types import InputRequiredResult
from mcp_client import descobrir_tools, ler_politica, reservar

MCP_URL = "http://127.0.0.1:7301/mcp"


async def main():
    print("[teste] conectando...", file=sys.stderr)
    async with Client(MCP_URL) as client:

        # 1. tools/list
        print("=== 1. tools/list ===")
        tools = await descobrir_tools(client)
        names = [t["name"] for t in tools]
        assert "reservar_sala" in names
        print(f"  OK: {names}")

        # 2. resources/read
        print("=== 2. resources/read ===")
        versao, texto = await ler_politica(client)
        assert versao == "2026-11-01"
        print(f"  OK: versao={versao}")

        # 3. Reserva livre
        print("=== 3. Reserva livre ===")
        r = await reservar(
            client, "sala-porao",
            "2026-11-03T10:00:00-03:00", "2026-11-03T11:00:00-03:00",
            "Einstein",
        )
        sc = r.structured_content
        print(f"  resultType={r.result_type} reserva={sc['reserva']} sala={sc['sala']}")
        assert r.result_type == "complete"
        assert sc["reservado"] is True

        # 4. Conflito
        print("=== 4. Conflito ===")
        r2 = await reservar(
            client, "sala-garagem",
            "2026-11-03T14:00:00-03:00", "2026-11-03T15:00:00-03:00",
            "Biff",
        )
        assert isinstance(r2, InputRequiredResult)
        ir = r2.input_requests
        chave = list(ir.keys())[0]
        schema = ir[chave].params.requested_schema
        alts = schema["properties"]["sala"]["enum"]
        print(f"  resultType={r2.result_type} alternativas={alts}")

        # 5. Retry
        print(f"=== 5. Retry -> {alts[0]} ===")
        r3 = await reservar(
            client, "sala-garagem",
            "2026-11-03T14:00:00-03:00", "2026-11-03T15:00:00-03:00",
            "Biff",
            input_responses={chave: {"action": "accept", "content": {"sala": alts[0]}}},
            request_state=r2.request_state,
        )
        sc3 = r3.structured_content
        print(f"  resultType={r3.result_type} reserva={sc3['reserva']} sala={sc3['sala']}")
        assert sc3["reservado"] is True

        # 6. Recusa
        print("=== 6. Recusa ===")
        r4 = await reservar(
            client, "sala-garagem",
            "2026-11-03T14:00:00-03:00", "2026-11-03T15:00:00-03:00",
            "Biff",
        )
        assert isinstance(r4, InputRequiredResult)
        r5 = await reservar(
            client, "sala-garagem",
            "2026-11-03T14:00:00-03:00", "2026-11-03T15:00:00-03:00",
            "Biff",
            input_responses={list(r4.input_requests.keys())[0]: {"action": "decline"}},
            request_state=r4.request_state,
        )
        sc5 = r5.structured_content
        print(f"  resultType={r5.result_type} reservado={sc5['reservado']} motivo={sc5['motivo']}")
        assert sc5["reservado"] is False

        print("\n✅ Todos os passos passaram!")


asyncio.run(main())