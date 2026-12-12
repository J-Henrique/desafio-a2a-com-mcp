# A Ponte: um agente A2A com MCP por dentro

Servidor MCP (porta 7301) + agente A2A (porta 7300) para reserva de salas.

## Como rodar

### Pré-requisitos

- Python 3.10+
- Pacotes em `requirements.txt`

### Instalação

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Gerar segredo do requestState (uma vez)

```bash
python3 -c "import secrets; print(f'REQUEST_STATE_SECRET={secrets.token_hex(32)}')" > .env
```

O `.env` já está no `.gitignore` — nunca vai pro repositório.

### Terminal 1: servidor MCP

```bash
source .env
source .venv/bin/activate
cd servidor-mcp && python server.py
# escuta em http://127.0.0.1:7301/mcp
```

### Terminal 2: agente A2A

```bash
source .env
source .venv/bin/activate
cd agente && python server.py
# escuta em http://127.0.0.1:7300
```

### Rodar o validador

```bash
source .venv/bin/activate
python3 validador/validar.py --agente http://localhost:7300 --mcp http://localhost:7301
```

## Onde a ponte acontece

### input_required do MCP vira TASK_STATE_INPUT_REQUIRED

Em `agente/server.py:191`, `_processar_reserva` recebe o resultado da chamada ao
servidor MCP. Se for um `InputRequiredResult` (conflito), a task A2A é pausada em
`TASK_STATE_INPUT_REQUIRED` e o `requestState` é guardado no objeto da task:

```python
if isinstance(result, InputRequiredResult):
    task.state = TASK_STATE_INPUT_REQUIRED
    task.request_state = result.request_state  # guarda o requestState
```

O `requestState` não é exposto em nenhuma resposta A2A (card, artifact, histórico).

### requestState volta para o servidor MCP

Em `agente/server.py:263`, `_processar_escolha` recebe a resposta do cliente A2A
(escolha da sala ou recusa) e faz o retry ao servidor MCP levando `inputResponses`
e o `requestState` guardado:

```python
result = await mcp_reservar(
    mcp,
    ...,
    input_responses={key: {"action": "accept", "content": {"sala": escolha}}},
    request_state=task.request_state,  # requestState ecoado
)
```

O id JSON-RPC do retry é diferente do request inicial porque o SDK do MCP gera
um novo id a cada chamada de `call_tool`.

## Decisões técnicas

### Proteção do requestState

Usa `RequestStateSecurity` do SDK MCP v2 (AES-256-GCM). A chave é lida da
variável de ambiente `REQUEST_STATE_SECRET` (mínimo 32 bytes / 64 hex chars).
Se a variável não estiver definida, o servidor usa uma chave efêmera que
invalida os tokens após um restart do processo.

O `requestState` expira em 10 minutos (configurável via `ttl` em
`RequestStateSecurity`).

### Estado das Tasks

As Tasks ficam em memória no `TaskManager` (`agente/task_manager.py`). Não há
persistência em disco. O estado morre com o processo do agente.

### SDK vs manual

O SDK MCP v2 foi usado em modo de baixo nível (`MCPServer` + `ServerMiddleware`
+ `ClientSession.call_tool`) em vez de `FastMCP` ou resolvers. Isso dá controle
explícito sobre:

- O `_meta` de cada request (necessário para o transporte stateless)
- A detecção manual de `InputRequiredResult` (evita callbacks automáticos que
  fechariam o ciclo MRTR sem passar pela task A2A)
- A propagação do `traceparent` do header A2A ao `_meta` MCP

## Saída do validador

```
PASS 01 tools/list traz as tres tools
PASS 02 toda tool tem inputSchema de objeto
PASS 03 listar_salas devolve structuredContent e o mesmo JSON em texto
PASS 04 _meta sem protocolVersion devolve -32602 e HTTP 400
PASS 05 _meta sem clientCapabilities devolve -32602 e HTTP 400
PASS 06 tool inexistente e recusada, por -32602 ou por isError
PASS 07 resources/read de politica://uso devolve a politica
PASS 08 resources/read de URI inexistente devolve -32602
PASS 09 sala inexistente devolve isError com a mensagem exata
PASS 10 fora da janela devolve isError com a mensagem exata
PASS 11 duracao acima de 2h devolve isError com a mensagem exata
PASS 12 intervalo invertido devolve isError com a mensagem exata
PASS 13 conflito devolve input_required com inputRequests e requestState
PASS 14 a elicitation e form mode e oferece as alternativas na ordem certa
PASS 15 conflito sem a capability elicitation devolve -32021 e HTTP 400
PASS 16 retry com inputResponses e requestState conclui a reserva
PASS 17 requestState adulterado e rejeitado com -32602
PASS 18 argumentos adulterados no retry nao tomam efeito
PASS 19 recusa conclui sem reservar e sem isError
PASS 20 conflito sem alternativa possivel devolve isError com a mensagem exata
PASS 21 agent card responde 200 no well-known com JSON
PASS 22 o card declara a interface JSON-RPC com url e versao 1.0
PASS 23 o card declara a skill reservar-sala
PASS 24 SendMessage com sala livre conclui a Task
PASS 25 o artifact chama reserva e traz a versao da politica
PASS 26 GetTask devolve id, contextId e estado corrente
PASS 27 SendMessage com sala ocupada pausa a Task
PASS 28 a Task pausada lista as alternativas na ordem certa
PASS 29 escolha fora do enum mantem a Task pausada
PASS 30 a continuacao conclui a Task na sala escolhida
PASS 31 SendMessage em Task terminal e recusado
PASS 32 a recusa termina a Task em CANCELED
PASS 33 duas Tasks pausadas ao mesmo tempo concluem cada uma com a sua reserva
PASS 34 nenhuma resposta A2A carrega o requestState
PASS 35 sala inexistente termina a Task em FAILED com a mensagem da tool
PASS 36 o agente e deterministico: o mesmo pedido produz a mesma pausa
resumo: 36 passaram, 0 falharam, de 36 verificacoes
```
