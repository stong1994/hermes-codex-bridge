from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ThreadStatus(str, Enum):
    NEW = "new"
    IDLE = "idle"
    STARTING = "starting"
    RESUMING = "resuming"
    RUNNING = "running"
    WAITING_INPUT = "waiting_input"
    FAILED = "failed"
    ARCHIVED = "archived"


class TurnStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"


@dataclass
class ThreadBinding:
    thread_key: str
    platform: str
    guild_id: Optional[str]
    channel_id: Optional[str]
    thread_id: str
    workdir: str
    codex_thread_id: Optional[str] = None
    status: ThreadStatus = ThreadStatus.NEW
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    last_user_message_at: Optional[str] = None
    last_agent_message_at: Optional[str] = None


@dataclass
class TurnRecord:
    id: Optional[int]
    thread_key: str
    user_message: str
    status: TurnStatus = TurnStatus.QUEUED
    codex_thread_id: Optional[str] = None
    final_text: Optional[str] = None
    error_text: Optional[str] = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass
class CodexEvent:
    raw_line: str
    event_type: Optional[str]
    payload: Optional[Dict[str, Any]] = None

    @property
    def is_json(self) -> bool:
        return self.payload is not None


@dataclass
class DispatchResult:
    thread_key: str
    codex_thread_id: Optional[str]
    status: TurnStatus
    final_text: Optional[str]
    events: List[CodexEvent]
    logs: List[str]
