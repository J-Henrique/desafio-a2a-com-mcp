"""Gerenciamento de Tasks A2A: estado, historico, artifacts."""
from __future__ import annotations

import os
import secrets
import time
from typing import Any


def _id(prefix: str) -> str:
    suffix = secrets.token_hex(6)
    return f"{prefix}-{suffix}"


TASK_STATE_SUBMITTED = "TASK_STATE_SUBMITTED"
TASK_STATE_WORKING = "TASK_STATE_WORKING"
TASK_STATE_INPUT_REQUIRED = "TASK_STATE_INPUT_REQUIRED"
TASK_STATE_COMPLETED = "TASK_STATE_COMPLETED"
TASK_STATE_FAILED = "TASK_STATE_FAILED"
TASK_STATE_CANCELED = "TASK_STATE_CANCELED"

_TERMINAL = {TASK_STATE_COMPLETED, TASK_STATE_FAILED, TASK_STATE_CANCELED}


class Task:
    def __init__(self) -> None:
        self.id: str = _id("task")
        self.context_id: str = _id("ctx")
        self.state: str = TASK_STATE_SUBMITTED
        self.history: list[dict[str, Any]] = []
        self.artifacts: list[dict[str, Any]] = []
        self.message_text: str = ""
        # Ponte: requestState guardado
        self.request_state: str | None = None
        self.mcp_args: dict[str, str] | None = None
        self.elicitation_key: str = ""
        self.traceparent: str = ""

    @property
    def is_terminal(self) -> bool:
        return self.state in _TERMINAL

    def to_dict(self) -> dict[str, Any]:
        task: dict[str, Any] = {
            "id": self.id,
            "contextId": self.context_id,
            "status": {
                "state": self.state,
                "message": {
                    "messageId": _id("msg"),
                    "role": "ROLE_AGENT",
                    "parts": [{"text": self.message_text}],
                    "taskId": self.id,
                    "contextId": self.context_id,
                },
            },
            "history": self.history,
            "artifacts": self.artifacts,
        }
        return task


class TaskManager:
    def __init__(self) -> None:
        self._tasks: dict[str, Task] = {}

    def criar(self) -> Task:
        task = Task()
        self._tasks[task.id] = task
        return task

    def obter(self, task_id: str) -> Task | None:
        return self._tasks.get(task_id)

    def add_history(self, task: Task, role: str, text: str, msg_id: str | None = None) -> str:
        entry = {
            "messageId": msg_id or _id("msg"),
            "role": role,
            "parts": [{"text": text}],
        }
        if task.id:
            entry["taskId"] = task.id
        task.history.append(entry)
        return entry["messageId"]

    def add_artifact(self, task: Task, name: str, text: str) -> None:
        artifact = {
            "artifactId": _id("art"),
            "name": name,
            "parts": [{"text": text}],
        }
        task.artifacts.append(artifact)