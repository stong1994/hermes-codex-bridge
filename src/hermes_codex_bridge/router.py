from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .codex_worker import CodexRequest, CodexWorker
from .models import DispatchResult, ThreadBinding, ThreadStatus, TurnRecord, TurnStatus, utc_now
from .store import BridgeStore


@dataclass
class IncomingMessage:
    thread_key: str
    platform: str
    guild_id: Optional[str]
    channel_id: Optional[str]
    thread_id: str
    workdir: str
    message: str
    skip_git_repo_check: bool = True


class BridgeRouter:
    """
    Route a Discord thread to a durable Codex thread.

    Policy:
    - First turn starts a new Codex session.
    - Follow-up turns resume by stored `codex_thread_id`.
    - One active turn per Discord thread.
    """

    def __init__(self, store: BridgeStore, worker: CodexWorker) -> None:
        self.store = store
        self.worker = worker

    def handle_message(self, incoming: IncomingMessage) -> DispatchResult:
        binding = self.store.get_binding(incoming.thread_key)
        if binding is None:
            binding = ThreadBinding(
                thread_key=incoming.thread_key,
                platform=incoming.platform,
                guild_id=incoming.guild_id,
                channel_id=incoming.channel_id,
                thread_id=incoming.thread_id,
                workdir=incoming.workdir,
                status=ThreadStatus.NEW,
            )

        if self.store.has_active_turn(incoming.thread_key):
            queued_turn = self.store.create_turn(
                TurnRecord(
                    id=None,
                    thread_key=incoming.thread_key,
                    user_message=incoming.message,
                    status=TurnStatus.QUEUED,
                )
            )
            binding.status = ThreadStatus.RUNNING
            binding.last_user_message_at = utc_now()
            self.store.upsert_binding(binding)
            return DispatchResult(
                thread_key=incoming.thread_key,
                codex_thread_id=binding.codex_thread_id,
                status=queued_turn.status,
                final_text=None,
                events=[],
                logs=["queued because another Codex turn is active"],
            )

        turn = self.store.create_turn(
            TurnRecord(
                id=None,
                thread_key=incoming.thread_key,
                user_message=incoming.message,
                status=TurnStatus.RUNNING,
                codex_thread_id=binding.codex_thread_id,
            )
        )

        binding.status = (
            ThreadStatus.RESUMING if binding.codex_thread_id else ThreadStatus.STARTING
        )
        binding.last_user_message_at = utc_now()
        self.store.upsert_binding(binding)

        result = self.worker.dispatch(
            CodexRequest(
                prompt=incoming.message,
                workdir=incoming.workdir,
                codex_thread_id=binding.codex_thread_id,
                skip_git_repo_check=incoming.skip_git_repo_check,
            ),
            thread_key=incoming.thread_key,
        )

        binding.codex_thread_id = result.codex_thread_id
        binding.workdir = incoming.workdir
        binding.status = (
            ThreadStatus.IDLE if result.status == TurnStatus.SUCCEEDED else ThreadStatus.FAILED
        )
        if result.final_text:
            binding.last_agent_message_at = utc_now()
        self.store.upsert_binding(binding)

        turn.codex_thread_id = result.codex_thread_id
        turn.status = result.status
        turn.final_text = result.final_text
        if result.status == TurnStatus.FAILED:
            turn.error_text = "\n".join(result.logs[-10:])
        self.store.update_turn(turn)

        return result
