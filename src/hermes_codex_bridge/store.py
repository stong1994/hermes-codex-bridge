from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import List, Optional

from .models import ThreadBinding, ThreadStatus, TurnRecord, TurnStatus, utc_now


SCHEMA = """
create table if not exists thread_bindings (
    thread_key text primary key,
    platform text not null,
    guild_id text,
    channel_id text,
    thread_id text not null,
    workdir text not null,
    codex_thread_id text,
    status text not null,
    created_at text not null,
    updated_at text not null,
    last_user_message_at text,
    last_agent_message_at text
);

create table if not exists turns (
    id integer primary key autoincrement,
    thread_key text not null references thread_bindings(thread_key),
    user_message text not null,
    status text not null,
    codex_thread_id text,
    final_text text,
    error_text text,
    created_at text not null,
    updated_at text not null
);

create index if not exists idx_turns_thread_created on turns(thread_key, created_at);
"""


class BridgeStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def get_binding(self, thread_key: str) -> Optional[ThreadBinding]:
        row = self.conn.execute(
            "select * from thread_bindings where thread_key = ?",
            (thread_key,),
        ).fetchone()
        if row is None:
            return None
        return ThreadBinding(
            thread_key=row["thread_key"],
            platform=row["platform"],
            guild_id=row["guild_id"],
            channel_id=row["channel_id"],
            thread_id=row["thread_id"],
            workdir=row["workdir"],
            codex_thread_id=row["codex_thread_id"],
            status=ThreadStatus(row["status"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            last_user_message_at=row["last_user_message_at"],
            last_agent_message_at=row["last_agent_message_at"],
        )

    def upsert_binding(self, binding: ThreadBinding) -> None:
        binding.updated_at = utc_now()
        self.conn.execute(
            """
            insert into thread_bindings (
                thread_key, platform, guild_id, channel_id, thread_id, workdir,
                codex_thread_id, status, created_at, updated_at,
                last_user_message_at, last_agent_message_at
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            on conflict(thread_key) do update set
                platform=excluded.platform,
                guild_id=excluded.guild_id,
                channel_id=excluded.channel_id,
                thread_id=excluded.thread_id,
                workdir=excluded.workdir,
                codex_thread_id=excluded.codex_thread_id,
                status=excluded.status,
                updated_at=excluded.updated_at,
                last_user_message_at=excluded.last_user_message_at,
                last_agent_message_at=excluded.last_agent_message_at
            """,
            (
                binding.thread_key,
                binding.platform,
                binding.guild_id,
                binding.channel_id,
                binding.thread_id,
                binding.workdir,
                binding.codex_thread_id,
                binding.status.value,
                binding.created_at,
                binding.updated_at,
                binding.last_user_message_at,
                binding.last_agent_message_at,
            ),
        )
        self.conn.commit()

    def create_turn(self, turn: TurnRecord) -> TurnRecord:
        cur = self.conn.execute(
            """
            insert into turns (
                thread_key, user_message, status, codex_thread_id,
                final_text, error_text, created_at, updated_at
            ) values (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                turn.thread_key,
                turn.user_message,
                turn.status.value,
                turn.codex_thread_id,
                turn.final_text,
                turn.error_text,
                turn.created_at,
                turn.updated_at,
            ),
        )
        self.conn.commit()
        turn.id = int(cur.lastrowid)
        return turn

    def update_turn(self, turn: TurnRecord) -> None:
        turn.updated_at = utc_now()
        self.conn.execute(
            """
            update turns
            set status = ?, codex_thread_id = ?, final_text = ?, error_text = ?, updated_at = ?
            where id = ?
            """,
            (
                turn.status.value,
                turn.codex_thread_id,
                turn.final_text,
                turn.error_text,
                turn.updated_at,
                turn.id,
            ),
        )
        self.conn.commit()

    def has_active_turn(self, thread_key: str) -> bool:
        row = self.conn.execute(
            """
            select 1
            from turns
            where thread_key = ?
              and status in (?, ?)
            limit 1
            """,
            (thread_key, TurnStatus.QUEUED.value, TurnStatus.RUNNING.value),
        ).fetchone()
        return row is not None

    def list_turns(self, thread_key: str) -> List[TurnRecord]:
        rows = self.conn.execute(
            "select * from turns where thread_key = ? order by id asc",
            (thread_key,),
        ).fetchall()
        return [
            TurnRecord(
                id=row["id"],
                thread_key=row["thread_key"],
                user_message=row["user_message"],
                status=TurnStatus(row["status"]),
                codex_thread_id=row["codex_thread_id"],
                final_text=row["final_text"],
                error_text=row["error_text"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
            for row in rows
        ]

    def close(self) -> None:
        self.conn.close()
