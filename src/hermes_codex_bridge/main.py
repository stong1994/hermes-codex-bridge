from __future__ import annotations

import argparse
import json
from pathlib import Path

from .codex_worker import CodexWorker
from .router import BridgeRouter, IncomingMessage
from .store import BridgeStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local demo for the Hermes -> Codex bridge.")
    parser.add_argument("--db", required=True, help="Path to the SQLite bridge DB.")
    parser.add_argument("--thread", required=True, help="Synthetic Discord thread key suffix.")
    parser.add_argument("--workdir", required=True, help="Workdir for Codex.")
    parser.add_argument("--message", required=True, help="User message to dispatch.")
    parser.add_argument("--platform", default="discord")
    parser.add_argument("--guild-id", default="demo-guild")
    parser.add_argument("--channel-id", default="demo-channel")
    parser.add_argument(
        "--enforce-git-repo-check",
        action="store_true",
        help="Keep Codex's git repo check enabled instead of skipping it.",
    )
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    store = BridgeStore(args.db)
    worker = CodexWorker()
    router = BridgeRouter(store, worker)

    thread_key = f"{args.platform}:{args.guild_id}:{args.channel_id}:{args.thread}"
    result = router.handle_message(
        IncomingMessage(
            thread_key=thread_key,
            platform=args.platform,
            guild_id=args.guild_id,
            channel_id=args.channel_id,
            thread_id=args.thread,
            workdir=str(Path(args.workdir)),
            message=args.message,
            skip_git_repo_check=not args.enforce_git_repo_check,
        )
    )

    print(
        json.dumps(
            {
                "thread_key": result.thread_key,
                "codex_thread_id": result.codex_thread_id,
                "status": result.status.value,
                "final_text": result.final_text,
                "event_types": [event.event_type for event in result.events if event.event_type],
                "log_count": len(result.logs),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
