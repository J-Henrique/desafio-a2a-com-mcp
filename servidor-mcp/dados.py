"""
Carregamento e validações compartilhadas do domínio de salas.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

DADOS_DIR = Path(__file__).resolve().parent.parent / "dados"

FUSO_SP = timezone(timedelta(hours=-3))


def carregar_salas() -> list[dict]:
    with open(DADOS_DIR / "salas.json", encoding="utf-8") as f:
        return json.load(f)


def carregar_reservas() -> list[dict]:
    with open(DADOS_DIR / "reservas.json", encoding="utf-8") as f:
        return json.load(f)


def parse_iso(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def sala_existe(sala_id: str, salas: list[dict]) -> dict | None:
    for s in salas:
        if s["id"] == sala_id:
            return s
    return None


def validar_politica(sala_id: str, inicio_str: str, fim_str: str, salas: list[dict]) -> None:
    """Levanta ToolError se violar regra de negócio. Não verifica conflito."""
    if sala_existe(sala_id, salas) is None:
        raise ToolError(f"Sala inexistente: {sala_id}")

    try:
        inicio = parse_iso(inicio_str)
        fim = parse_iso(fim_str)
    except ValueError:
        raise ToolError("Intervalo invalido: fim deve ser posterior a inicio")

    if fim <= inicio:
        raise ToolError("Intervalo invalido: fim deve ser posterior a inicio")

    # Janela de uso: 08:00 às 20:00, horário de São Paulo (-03:00)
    inicio_sp = inicio.astimezone(FUSO_SP)
    fim_sp = fim.astimezone(FUSO_SP)
    abertura = inicio_sp.replace(hour=8, minute=0, second=0, microsecond=0)
    fechamento = inicio_sp.replace(hour=20, minute=0, second=0, microsecond=0)

    if inicio_sp < abertura or fim_sp > fechamento:
        raise ToolError("Fora da janela de uso: a politica permite reservas entre 08:00 e 20:00")

    duracao = fim - inicio
    if duracao > timedelta(hours=2):
        raise ToolError("Duracao acima do limite: a politica permite no maximo 2 horas")


def conflitos_no_intervalo(
    sala_id: str, inicio: datetime, fim: datetime, reservas: list[dict]
) -> list[dict]:
    """Devolve reservas que conflitam com o intervalo dado."""
    resultado = []
    for r in reservas:
        if r["sala"] != sala_id:
            continue
        r_inicio = parse_iso(r["inicio"])
        r_fim = parse_iso(r["fim"])
        if inicio < r_fim and fim > r_inicio:
            resultado.append(r)
    return resultado


def alternativas_livres(
    sala_pedida: dict,
    inicio: datetime,
    fim: datetime,
    salas: list[dict],
    reservas: list[dict],
) -> list[dict]:
    """Salas livres no intervalo, capacidade >= pedida, máx 3."""
    candidatas = []
    for s in salas:
        if s["id"] == sala_pedida["id"]:
            continue
        if s["capacidade"] < sala_pedida["capacidade"]:
            continue
        if conflitos_no_intervalo(s["id"], inicio, fim, reservas):
            continue
        candidatas.append(s)
    candidatas.sort(key=lambda s: (s["capacidade"], s["id"]))
    return candidatas[:3]
