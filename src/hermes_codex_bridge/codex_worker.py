from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from .models import CodexEvent, DispatchResult, TurnStatus

MAX_LOG_LINE_LENGTH = 280


@dataclass
class CodexRequest:
    prompt: str
    workdir: str
    codex_thread_id: Optional[str] = None
    skip_git_repo_check: bool = True


class CodexWorker:
    """Thin wrapper around `codex exec --json` and `codex exec resume --json`."""

    def __init__(self, codex_bin: str = "codex") -> None:
        self.codex_bin = codex_bin

    def dispatch(self, request: CodexRequest, thread_key: str) -> DispatchResult:
        cmd = self._build_command(request)
        proc = subprocess.Popen(
            cmd,
            cwd=request.workdir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )

        events: List[CodexEvent] = []
        logs: List[str] = []
        codex_thread_id = request.codex_thread_id
        final_text: Optional[str] = None
        suppress_markup = False

        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\n")
            if not line:
                continue
            event = self._parse_line(line)
            events.append(event)
            if not event.is_json:
                sanitized, suppress_markup = self._sanitize_log_line(line, suppress_markup)
                if sanitized:
                    logs.append(sanitized)
                continue

            payload = event.payload or {}
            if event.event_type == "thread.started":
                codex_thread_id = payload.get("thread_id", codex_thread_id)
            elif event.event_type == "item.completed":
                item = payload.get("item", {})
                if item.get("type") == "agent_message":
                    final_text = item.get("text", final_text)

        returncode = proc.wait()
        status = TurnStatus.SUCCEEDED if returncode == 0 else TurnStatus.FAILED

        return DispatchResult(
            thread_key=thread_key,
            codex_thread_id=codex_thread_id,
            status=status,
            final_text=final_text,
            events=events,
            logs=logs,
        )

    def _build_command(self, request: CodexRequest) -> list[str]:
        workdir = str(Path(request.workdir))
        if request.codex_thread_id:
            cmd = [
                self.codex_bin,
                "exec",
                "resume",
                "--json",
                request.codex_thread_id,
                request.prompt,
            ]
        else:
            cmd = [
                self.codex_bin,
                "exec",
                "--json",
                "-C",
                workdir,
                request.prompt,
            ]

        if request.skip_git_repo_check:
            cmd.insert(3, "--skip-git-repo-check")

        return cmd

    @staticmethod
    def _sanitize_log_line(line: str, suppress_markup: bool) -> tuple[Optional[str], bool]:
        stripped = line.strip()
        if not stripped:
            return None, suppress_markup

        if suppress_markup:
            if "</html>" in stripped:
                return None, False
            return None, True

        if "<html>" in stripped:
            prefix = stripped.split("<html>", 1)[0].strip()
            if prefix.endswith(":"):
                prefix = prefix[:-1].rstrip()
            if not prefix:
                prefix = "Codex emitted HTML noise"
            return CodexWorker._truncate_log_line(prefix + " [HTML omitted]"), "</html>" not in stripped

        return CodexWorker._truncate_log_line(stripped), False

    @staticmethod
    def _truncate_log_line(line: str) -> str:
        if len(line) <= MAX_LOG_LINE_LENGTH:
            return line
        return line[: MAX_LOG_LINE_LENGTH - 3] + "..."

    @staticmethod
    def _parse_line(line: str) -> CodexEvent:
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            return CodexEvent(raw_line=line, event_type=None, payload=None)
        return CodexEvent(
            raw_line=line,
            event_type=payload.get("type"),
            payload=payload,
        )
