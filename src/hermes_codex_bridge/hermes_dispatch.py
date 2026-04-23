from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .models import DispatchResult, TurnStatus
from .router import IncomingMessage
from .service import dispatch_once
from .workdir_map import WorkdirMap


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _build_thread_key(
    platform: str,
    chat_id: str,
    thread_id: str,
    session_key: str = "",
) -> str:
    if session_key:
        return "hermes:{0}".format(session_key)
    return "{0}:{1}:{2}".format(platform, chat_id, thread_id)


def _render_text(result: DispatchResult) -> str:
    if result.status == TurnStatus.SUCCEEDED:
        return result.final_text or "Codex finished but returned no final text."
    if result.status == TurnStatus.QUEUED:
        return "A Codex turn is already running for this conversation. Your message was queued."

    lines = ["Codex dispatch failed."]
    if result.final_text:
        lines.append("")
        lines.append(result.final_text)
    if result.logs:
        lines.append("")
        lines.append("Recent logs:")
        lines.extend("- {0}".format(log_line) for log_line in result.logs[-5:])
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Dispatch to Codex using Hermes gateway session metadata."
    )
    parser.add_argument("--message", required=True, help="User message to forward to Codex.")
    parser.add_argument("--db", default=os.getenv("HCB_DB_PATH", "./bridge.db"))
    parser.add_argument("--codex-bin", default=os.getenv("HCB_CODEX_BIN", "codex"))
    parser.add_argument("--workdir", default=os.getenv("HCB_WORKDIR"))
    parser.add_argument("--workdir-map", default=os.getenv("HCB_WORKDIR_MAP"))
    parser.add_argument("--platform", default=_env("HERMES_SESSION_PLATFORM"))
    parser.add_argument("--chat-id", default=_env("HERMES_SESSION_CHAT_ID"))
    parser.add_argument("--thread-id", default=_env("HERMES_SESSION_THREAD_ID"))
    parser.add_argument("--session-key", default=_env("HERMES_SESSION_KEY"))
    parser.add_argument(
        "--enforce-git-repo-check",
        action="store_true",
        help="Keep Codex's git repo check enabled instead of skipping it.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON instead of plain text.",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()

    if not args.platform:
        raise SystemExit(
            "Missing platform context. Run this from Hermes gateway or pass --platform explicitly."
        )
    if not args.chat_id:
        raise SystemExit(
            "Missing chat context. Run this from Hermes gateway or pass --chat-id explicitly."
        )

    thread_id = args.thread_id or args.chat_id
    workdirs = WorkdirMap.load(default_workdir=args.workdir, path=args.workdir_map)
    workdir = workdirs.resolve(
        channel_id=args.chat_id,
        thread_id=thread_id,
        session_key=args.session_key or None,
    )
    incoming = IncomingMessage(
        thread_key=_build_thread_key(
            args.platform,
            args.chat_id,
            thread_id,
            session_key=args.session_key,
        ),
        platform=args.platform,
        guild_id=None,
        channel_id=args.chat_id,
        thread_id=thread_id,
        workdir=str(Path(workdir).expanduser()),
        message=args.message,
        skip_git_repo_check=not args.enforce_git_repo_check,
    )
    result = dispatch_once(
        db_path=str(Path(args.db).expanduser()),
        codex_bin=args.codex_bin,
        incoming=incoming,
    )

    if args.json:
        payload = {
            "thread_key": result.thread_key,
            "codex_thread_id": result.codex_thread_id,
            "status": result.status.value,
            "final_text": result.final_text,
            "event_types": [event.event_type for event in result.events if event.event_type],
            "logs": result.logs[-10:],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(_render_text(result))

    if result.status == TurnStatus.FAILED:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
