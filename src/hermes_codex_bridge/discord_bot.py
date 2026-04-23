from __future__ import annotations

import argparse
import asyncio
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, Set

try:  # pragma: no cover - import guard for environments without discord.py
    import discord
except ImportError as exc:  # pragma: no cover - handled in main()
    discord = None
    DISCORD_IMPORT_ERROR = exc
else:  # pragma: no cover - trivial branch
    DISCORD_IMPORT_ERROR = None

from .models import DispatchResult, TurnStatus
from .router import IncomingMessage
from .service import dispatch_once
from .workdir_map import WorkdirMap


logger = logging.getLogger(__name__)
MAX_DISCORD_MESSAGE_LENGTH = 1900
DiscordClientBase = discord.Client if discord is not None else object


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _parse_csv_ids(raw: str) -> Set[str]:
    return {item.strip() for item in raw.split(",") if item.strip()}


def _chunk_text(text: str, limit: int = MAX_DISCORD_MESSAGE_LENGTH) -> list[str]:
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining)
            break

        split_at = remaining.rfind("\n", 0, limit)
        if split_at <= 0:
            split_at = remaining.rfind(" ", 0, limit)
        if split_at <= 0:
            split_at = limit

        chunk = remaining[:split_at].rstrip()
        if not chunk:
            chunk = remaining[:limit]
            split_at = limit
        chunks.append(chunk)
        remaining = remaining[split_at:].lstrip()

    return chunks


@dataclass(frozen=True)
class DiscordBridgeConfig:
    token: str
    db_path: str
    codex_bin: str
    workdirs: WorkdirMap
    require_mention: bool
    allow_dms: bool
    skip_git_repo_check: bool
    allowed_channel_ids: Set[str]
    free_response_channel_ids: Set[str]


@dataclass
class QueuedDiscordMessage:
    message: "discord.Message"
    thread_key: str
    incoming: IncomingMessage


def _channel_ids_for_filter(message: "discord.Message") -> Set[str]:
    ids = {str(message.channel.id)}
    if isinstance(message.channel, discord.Thread) and message.channel.parent_id is not None:
        ids.add(str(message.channel.parent_id))
    return ids


def _strip_bot_mentions(content: str, bot_user_id: int) -> str:
    cleaned = content
    for marker in ("<@{0}>", "<@!{0}>"):
        cleaned = cleaned.replace(marker.format(bot_user_id), " ")
    return " ".join(cleaned.split())


class DiscordBridgeBot(DiscordClientBase):
    def __init__(self, config: DiscordBridgeConfig) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.messages = True
        intents.message_content = True
        super().__init__(intents=intents)
        self.config = config
        self._queues: Dict[str, asyncio.Queue[QueuedDiscordMessage]] = {}
        self._workers: Dict[str, asyncio.Task[None]] = {}
        self._registry_lock = asyncio.Lock()

    async def on_ready(self) -> None:  # pragma: no cover - requires live Discord
        if self.user is None:
            return
        logger.info("Discord bridge logged in as %s (%s)", self.user.name, self.user.id)

    async def on_message(self, message: "discord.Message") -> None:  # pragma: no cover - live event
        if self.user is None:
            return
        if message.author.bot:
            return
        if not self._channel_allowed(message):
            return

        cleaned = self._clean_content(message)
        attachment_text = self._attachment_block(message.attachments)
        if not cleaned and not attachment_text:
            return

        if not self._should_respond(message):
            return

        guild_id, channel_id, thread_id = self._conversation_ids(message)
        workdir = self.config.workdirs.resolve(guild_id, channel_id, thread_id)
        prompt_parts = [part for part in (cleaned, attachment_text) if part]
        incoming = IncomingMessage(
            thread_key="discord:{0}:{1}:{2}".format(guild_id, channel_id, thread_id),
            platform="discord",
            guild_id=guild_id if message.guild else None,
            channel_id=channel_id,
            thread_id=thread_id,
            workdir=str(Path(workdir).expanduser()),
            message="\n\n".join(prompt_parts),
            skip_git_repo_check=self.config.skip_git_repo_check,
        )
        await self._enqueue(
            QueuedDiscordMessage(
                message=message,
                thread_key=incoming.thread_key,
                incoming=incoming,
            )
        )

    def _channel_allowed(self, message: "discord.Message") -> bool:
        if message.guild is None:
            return self.config.allow_dms

        if not self.config.allowed_channel_ids:
            return True
        return bool(_channel_ids_for_filter(message) & self.config.allowed_channel_ids)

    def _should_respond(self, message: "discord.Message") -> bool:
        if message.guild is None:
            return self.config.allow_dms

        channel_ids = _channel_ids_for_filter(message)
        if channel_ids & self.config.free_response_channel_ids:
            return True
        if isinstance(message.channel, discord.Thread):
            return True
        if not self.config.require_mention:
            return True
        return self.user in message.mentions if self.user is not None else False

    def _clean_content(self, message: "discord.Message") -> str:
        content = message.content.strip()
        if self.user is not None:
            content = _strip_bot_mentions(content, self.user.id)
        return content.strip()

    @staticmethod
    def _attachment_block(attachments: Iterable["discord.Attachment"]) -> str:
        lines = []
        for attachment in attachments:
            lines.append("- {0}: {1}".format(attachment.filename, attachment.url))
        if not lines:
            return ""
        return "Attachments:\n" + "\n".join(lines)

    @staticmethod
    def _conversation_ids(message: "discord.Message") -> tuple[str, str, str]:
        guild_id = str(message.guild.id) if message.guild else "dm"
        if isinstance(message.channel, discord.Thread):
            channel_id = str(message.channel.parent_id or message.channel.id)
            thread_id = str(message.channel.id)
        else:
            channel_id = str(message.channel.id)
            thread_id = str(message.channel.id)
        return guild_id, channel_id, thread_id

    async def _enqueue(self, queued: QueuedDiscordMessage) -> None:
        async with self._registry_lock:
            queue = self._queues.setdefault(queued.thread_key, asyncio.Queue())
            await queue.put(queued)
            worker = self._workers.get(queued.thread_key)
            if worker is None or worker.done():
                self._workers[queued.thread_key] = asyncio.create_task(
                    self._drain_thread(queued.thread_key),
                    name="discord-bridge:{0}".format(queued.thread_key),
                )

    async def _drain_thread(self, thread_key: str) -> None:
        queue = self._queues[thread_key]
        try:
            while True:
                queued = await queue.get()
                try:
                    await self._process_one(queued)
                except Exception:  # pragma: no cover - defensive logging for live runtime
                    logger.exception("Failed to process Discord message for %s", thread_key)
                    await self._safe_reply(
                        queued.message,
                        "Bridge dispatch failed before Codex completed. Check the bot logs.",
                    )
                finally:
                    queue.task_done()

                if queue.empty():
                    break
        finally:
            async with self._registry_lock:
                if queue.empty():
                    self._queues.pop(thread_key, None)
                    self._workers.pop(thread_key, None)
                else:
                    self._workers[thread_key] = asyncio.create_task(
                        self._drain_thread(thread_key),
                        name="discord-bridge:{0}".format(thread_key),
                    )

    async def _process_one(self, queued: QueuedDiscordMessage) -> None:
        async with queued.message.channel.typing():
            result = await asyncio.to_thread(
                dispatch_once,
                self.config.db_path,
                self.config.codex_bin,
                queued.incoming,
            )
        await self._send_result(queued.message, result)

    async def _send_result(self, message: "discord.Message", result: DispatchResult) -> None:
        text = self._format_result_text(result)
        chunks = _chunk_text(text)
        for index, chunk in enumerate(chunks):
            if index == 0:
                await self._safe_reply(message, chunk)
            else:
                await message.channel.send(
                    chunk,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

    @staticmethod
    def _format_result_text(result: DispatchResult) -> str:
        if result.status == TurnStatus.SUCCEEDED:
            return result.final_text or "Codex finished but returned no final text."
        if result.status == TurnStatus.QUEUED:
            return "A Codex turn is already running for this thread. Your message was queued."

        lines = ["Codex dispatch failed."]
        if result.final_text:
            lines.append("")
            lines.append(result.final_text)
        if result.logs:
            lines.append("")
            lines.append("Recent logs:")
            lines.extend("- {0}".format(log_line) for log_line in result.logs[-5:])
        return "\n".join(lines)

    @staticmethod
    async def _safe_reply(message: "discord.Message", text: str) -> None:
        await message.reply(
            text,
            mention_author=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Discord bot adapter for the Hermes -> Codex bridge.")
    parser.add_argument("--token", default=os.getenv("DISCORD_BOT_TOKEN"))
    parser.add_argument("--db", default=os.getenv("HCB_DB_PATH", "./bridge.db"))
    parser.add_argument("--codex-bin", default=os.getenv("HCB_CODEX_BIN", "codex"))
    parser.add_argument("--workdir", default=os.getenv("HCB_WORKDIR"))
    parser.add_argument("--workdir-map", default=os.getenv("HCB_WORKDIR_MAP"))
    parser.add_argument(
        "--allowed-channels",
        default=os.getenv("HCB_ALLOWED_CHANNEL_IDS", ""),
        help="Comma-separated list of Discord channel or thread parent IDs allowed to talk to the bot.",
    )
    parser.add_argument(
        "--free-response-channels",
        default=os.getenv("HCB_FREE_RESPONSE_CHANNEL_IDS", ""),
        help="Comma-separated channels where mention is not required.",
    )
    parser.add_argument(
        "--allow-dms",
        action="store_true",
        default=_env_bool("HCB_ALLOW_DMS", False),
        help="Allow direct messages to dispatch to Codex.",
    )
    parser.add_argument(
        "--no-require-mention",
        action="store_true",
        default=False,
        help="Respond in matching channels without requiring a bot mention.",
    )
    parser.add_argument(
        "--enforce-git-repo-check",
        action="store_true",
        help="Keep Codex's git repo check enabled instead of skipping it.",
    )
    parser.add_argument(
        "--log-level",
        default=os.getenv("HCB_LOG_LEVEL", "INFO"),
        help="Python log level, for example INFO or DEBUG.",
    )
    return parser


def _build_config(args: argparse.Namespace) -> DiscordBridgeConfig:
    if not args.token:
        raise SystemExit("Missing Discord token. Set DISCORD_BOT_TOKEN or pass --token.")
    if not args.workdir and not args.workdir_map:
        raise SystemExit(
            "Missing workdir configuration. Set HCB_WORKDIR, HCB_WORKDIR_MAP, or pass --workdir/--workdir-map."
        )

    workdirs = WorkdirMap.load(default_workdir=args.workdir, path=args.workdir_map)
    require_mention = _env_bool("HCB_REQUIRE_MENTION", True) and not args.no_require_mention

    return DiscordBridgeConfig(
        token=args.token,
        db_path=str(Path(args.db).expanduser()),
        codex_bin=args.codex_bin,
        workdirs=workdirs,
        require_mention=require_mention,
        allow_dms=args.allow_dms,
        skip_git_repo_check=not args.enforce_git_repo_check,
        allowed_channel_ids=_parse_csv_ids(args.allowed_channels),
        free_response_channel_ids=_parse_csv_ids(args.free_response_channels),
    )


def main() -> None:
    if discord is None:
        raise SystemExit(
            "discord.py is not installed. Install it with: pip install 'discord.py>=2.4,<3'"
        ) from DISCORD_IMPORT_ERROR

    args = build_parser().parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    config = _build_config(args)
    bot = DiscordBridgeBot(config)
    bot.run(config.token)


if __name__ == "__main__":
    main()
