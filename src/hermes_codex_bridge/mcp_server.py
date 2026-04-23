from __future__ import annotations

import argparse
from dataclasses import asdict, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import anyio
from mcp.server import FastMCP
from mcp.types import ToolAnnotations

from .codex_worker import CodexWorker
from .models import DispatchResult
from .router import BridgeRouter, IncomingMessage
from .store import BridgeStore


SERVER_NAME = "hermes-codex-bridge"
SERVER_VERSION = "0.2.0"


def _serialize(value: Any) -> Any:
    if is_dataclass(value):
        return {key: _serialize(item) for key, item in asdict(value).items()}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {key: _serialize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    return value


class BridgeMcpServer:
    def __init__(
        self,
        db_path: str,
        codex_bin: str = "codex",
        skip_git_repo_check: bool = True,
    ) -> None:
        self.store = BridgeStore(db_path)
        self.worker = CodexWorker(codex_bin=codex_bin)
        self.router = BridgeRouter(self.store, self.worker)
        self.skip_git_repo_check = skip_git_repo_check

    def build_app(self) -> FastMCP:
        app = FastMCP(
            name=SERVER_NAME,
            instructions=(
                "Bridge a Hermes conversation thread to a durable Codex CLI session. "
                "Use codex_dispatch for new/follow-up coding turns and "
                "codex_inspect_thread to inspect the persisted mapping."
            ),
        )

        dispatch_annotations = ToolAnnotations(
            title="Dispatch to Codex",
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=False,
        )
        inspect_annotations = ToolAnnotations(
            title="Inspect Codex Thread",
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        )

        @app.tool(
            name="codex_dispatch",
            title="Dispatch to Codex",
            description=(
                "Send a message into a durable Codex session keyed by thread_key. "
                "Starts a new Codex session on the first turn and resumes the same "
                "session on later turns."
            ),
            annotations=dispatch_annotations,
            structured_output=True,
        )
        async def codex_dispatch(
            thread_key: str,
            workdir: str,
            message: str,
            platform: str = "discord",
            guild_id: Optional[str] = None,
            channel_id: Optional[str] = None,
            thread_id: Optional[str] = None,
            skip_git_repo_check: Optional[bool] = None,
        ) -> dict[str, Any]:
            incoming = IncomingMessage(
                thread_key=thread_key,
                platform=platform,
                guild_id=guild_id,
                channel_id=channel_id,
                thread_id=thread_id or thread_key,
                workdir=workdir,
                message=message,
                skip_git_repo_check=(
                    self.skip_git_repo_check
                    if skip_git_repo_check is None
                    else skip_git_repo_check
                ),
            )
            result = await anyio.to_thread.run_sync(self.router.handle_message, incoming)
            return _serialize_dispatch_result(result)

        @app.tool(
            name="codex_inspect_thread",
            title="Inspect Codex Thread",
            description=(
                "Return the stored Discord-thread to Codex-thread binding plus "
                "recent turn history."
            ),
            annotations=inspect_annotations,
            structured_output=True,
        )
        async def codex_inspect_thread(
            thread_key: str,
            include_turns: bool = True,
        ) -> dict[str, Any]:
            return await anyio.to_thread.run_sync(
                self._inspect_thread,
                thread_key,
                include_turns,
            )

        return app

    def _inspect_thread(self, thread_key: str, include_turns: bool = True) -> dict[str, Any]:
        binding = self.store.get_binding(thread_key)
        turns = self.store.list_turns(thread_key) if include_turns else []
        return {
            "thread_key": thread_key,
            "binding": _serialize(binding) if binding is not None else None,
            "turns": _serialize(turns),
        }


def _serialize_dispatch_result(result: DispatchResult) -> dict[str, Any]:
    return _serialize(result)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Hermes-callable MCP server for the Codex bridge."
    )
    parser.add_argument(
        "--db",
        default=str(Path.cwd() / "bridge.db"),
        help="Path to the SQLite bridge DB.",
    )
    parser.add_argument(
        "--codex-bin",
        default="codex",
        help="Path or command name for the Codex CLI.",
    )
    parser.add_argument(
        "--enforce-git-repo-check",
        action="store_true",
        help=(
            "Keep Codex's git repo check enabled instead of skipping it."
        ),
    )
    return parser


async def _run_server(args: argparse.Namespace) -> None:
    bridge = BridgeMcpServer(
        db_path=args.db,
        codex_bin=args.codex_bin,
        skip_git_repo_check=not args.enforce_git_repo_check,
    )
    app = bridge.build_app()
    await app.run_stdio_async()


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()
    anyio.run(_run_server, args)


if __name__ == "__main__":
    main()
