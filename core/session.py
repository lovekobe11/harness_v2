"""Conversation session management for Harness V2.

Each agent invocation gets a fresh Session with clean message history.
Context is injected via the first user message from workspace files.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Message:
    """A single chat message."""

    role: str  # "system" | "user" | "assistant"
    content: str
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)


class Session:
    """Manages conversation history for a single agent invocation.

    Each time an agent runs, it gets a fresh Session. Context from
    previous rounds is carried via workspace files, not conversation history.
    """

    def __init__(self, agent_name: str = "", round_num: int = 0) -> None:
        self.agent_name = agent_name
        self.round_num = round_num
        self._messages: list[Message] = []
        self.created_at = time.time()

    @property
    def messages(self) -> list[dict[str, str]]:
        """Return messages in OpenAI API format."""
        return [{"role": m.role, "content": m.content} for m in self._messages]

    @property
    def message_count(self) -> int:
        return len(self._messages)

    def add_system(self, content: str) -> None:
        """Add a system message."""
        self._messages.append(Message(role="system", content=content))

    def add_user(self, content: str, **metadata: Any) -> None:
        """Add a user message."""
        self._messages.append(Message(role="user", content=content, metadata=metadata))

    def add_assistant(self, content: str) -> None:
        """Add an assistant message."""
        self._messages.append(Message(role="assistant", content=content))

    def truncate(self, max_messages: int, keep_system: bool = True) -> None:
        """Truncate history to fit within a message limit.

        Args:
            max_messages: Maximum number of messages to keep.
            keep_system: If True, always keep system messages.
        """
        if len(self._messages) <= max_messages:
            return

        if keep_system:
            system_msgs = [m for m in self._messages if m.role == "system"]
            other_msgs = [m for m in self._messages if m.role != "system"]
            keep_count = max_messages - len(system_msgs)
            self._messages = system_msgs + other_msgs[-keep_count:]
        else:
            self._messages = self._messages[-max_messages:]

    def save(self, path: str | Path) -> None:
        """Persist session to a JSON file."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "agent_name": self.agent_name,
            "round_num": self.round_num,
            "created_at": self.created_at,
            "messages": [
                {
                    "role": m.role,
                    "content": m.content,
                    "timestamp": m.timestamp,
                    "metadata": m.metadata,
                }
                for m in self._messages
            ],
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    @classmethod
    def load(cls, path: str | Path) -> Session:
        """Load a session from a JSON file."""
        path = Path(path)
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        session = cls(
            agent_name=data.get("agent_name", ""),
            round_num=data.get("round_num", 0),
        )
        session.created_at = data.get("created_at", time.time())
        for msg in data.get("messages", []):
            session._messages.append(
                Message(
                    role=msg["role"],
                    content=msg["content"],
                    timestamp=msg.get("timestamp", time.time()),
                    metadata=msg.get("metadata", {}),
                )
            )
        return session

    def clear(self) -> None:
        """Clear all messages."""
        self._messages = []
