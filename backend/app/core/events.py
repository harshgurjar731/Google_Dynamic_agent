"""``SSEEvent``: the typed Server-Sent Event used by every streaming endpoint.

The event names are a contract with the frontend: status, text_chunk, agent_config,
layer, sublayer, pipeline, decision, rewind, done, error, and others.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass
class SSEEvent:
    event: str
    data: Any

    def serialize(self) -> str:
        if isinstance(self.data, str):
            payload = self.data
        else:
            try:
                payload = json.dumps(self.data)
            except (TypeError, ValueError):
                payload = str(self.data)
        payload = payload.replace("\n", "\ndata: ")
        return f"event: {self.event}\ndata: {payload}\n\n"

    def __str__(self) -> str:
        return self.serialize()
