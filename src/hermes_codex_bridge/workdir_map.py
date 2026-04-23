from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional


@dataclass(frozen=True)
class WorkdirMap:
    default: Optional[str]
    guilds: Dict[str, str]
    channels: Dict[str, str]
    threads: Dict[str, str]
    sessions: Dict[str, str]

    @classmethod
    def load(cls, default_workdir: Optional[str], path: Optional[str]) -> "WorkdirMap":
        if path is None:
            return cls(
                default=default_workdir,
                guilds={},
                channels={},
                threads={},
                sessions={},
            )

        payload = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
        return cls(
            default=payload.get("default", default_workdir),
            guilds=dict(payload.get("guilds", {})),
            channels=dict(payload.get("channels", {})),
            threads=dict(payload.get("threads", {})),
            sessions=dict(payload.get("sessions", {})),
        )

    def resolve(
        self,
        *,
        guild_id: Optional[str] = None,
        channel_id: Optional[str] = None,
        thread_id: Optional[str] = None,
        session_key: Optional[str] = None,
    ) -> str:
        if session_key and session_key in self.sessions:
            return self.sessions[session_key]
        if thread_id and thread_id in self.threads:
            return self.threads[thread_id]
        if channel_id and channel_id in self.channels:
            return self.channels[channel_id]
        if guild_id and guild_id in self.guilds:
            return self.guilds[guild_id]
        if self.default:
            return self.default

        raise ValueError(
            "No workdir mapping found for guild={0} channel={1} thread={2} session={3}".format(
                guild_id or "",
                channel_id or "",
                thread_id or "",
                session_key or "",
            )
        )
