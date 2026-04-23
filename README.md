# Hermes Discord -> Codex Bridge

This repository is a minimal scaffold for the flow:

`Discord user -> Hermes gateway -> Codex exec/resume -> local tools -> Hermes -> Discord`

The main goal is to preserve context across Discord turns without keeping a long-lived interactive Codex TUI open. We do that by storing the Codex `thread_id` returned by `codex exec --json`, then using `codex exec resume <thread_id>` for every follow-up message in the same Discord thread.

## What this solves

- A Discord thread keeps a stable Codex session.
- Codex runs non-interactively via `codex exec --json`.
- Follow-up messages continue the same Codex context via `codex exec resume`.
- The bridge can queue messages if a Codex turn is already running.
- No GUI automation is required just to talk to Codex.
- A standalone Discord bot fallback can run this bridge directly when Hermes is not yet wired in.

## Core idea

Codex emits a `thread.started` event in JSONL output:

```json
{"type":"thread.started","thread_id":"019dabea-47b5-7423-a711-8098ba57e647"}
```

That `thread_id` is the durable session key. The bridge stores it against the Discord thread key:

- `discord_guild_id`
- `discord_channel_id`
- `discord_thread_id`
- `codex_thread_id`
- `workdir`

Future turns call:

```bash
codex exec resume --json <codex_thread_id> "Continue..."
```

## Repository layout

- [docs/architecture.md](/Users/stong/Documents/New%20project/docs/architecture.md): message flow and state machine
- [pyproject.toml](/Users/stong/Documents/New%20project/pyproject.toml): Python project metadata
- [src/hermes_codex_bridge/models.py](/Users/stong/Documents/New%20project/src/hermes_codex_bridge/models.py): data models and status enums
- [src/hermes_codex_bridge/store.py](/Users/stong/Documents/New%20project/src/hermes_codex_bridge/store.py): SQLite persistence
- [src/hermes_codex_bridge/codex_worker.py](/Users/stong/Documents/New%20project/src/hermes_codex_bridge/codex_worker.py): Codex process runner and JSONL parser
- [src/hermes_codex_bridge/router.py](/Users/stong/Documents/New%20project/src/hermes_codex_bridge/router.py): thread/session routing logic
- [src/hermes_codex_bridge/main.py](/Users/stong/Documents/New%20project/src/hermes_codex_bridge/main.py): tiny local demo CLI
- [src/hermes_codex_bridge/mcp_server.py](/Users/stong/Documents/New%20project/src/hermes_codex_bridge/mcp_server.py): stdio MCP server for Hermes
- [src/hermes_codex_bridge/discord_bot.py](/Users/stong/Documents/New%20project/src/hermes_codex_bridge/discord_bot.py): Discord bot fallback that routes messages into the bridge
- [src/hermes_codex_bridge/hermes_dispatch.py](/Users/stong/Documents/New%20project/src/hermes_codex_bridge/hermes_dispatch.py): Hermes gateway wrapper CLI that reads session context from `HERMES_SESSION_*`
- [src/hermes_codex_bridge/workdir_map.py](/Users/stong/Documents/New%20project/src/hermes_codex_bridge/workdir_map.py): shared workdir resolution for Discord, Hermes, and session-specific routing
- [examples/workdirs.json](/Users/stong/Documents/New%20project/examples/workdirs.json): sample guild/channel/thread -> workdir mapping
- [hermes-skills/codex-bridge/SKILL.md](/Users/stong/Documents/New%20project/hermes-skills/codex-bridge/SKILL.md): optional Hermes external skill that teaches the model to use the wrapper command

## Recommended production flow

1. Discord message reaches Hermes.
2. Hermes decides this request should go to Codex.
3. Hermes calls this bridge, passing:
   - Discord thread identifiers
   - the user message
   - the target workdir
4. The bridge:
   - creates or loads the thread binding
   - starts `codex exec` if no session exists
   - otherwise starts `codex exec resume`
   - streams parsed events back upward
5. Hermes reformats those events for Discord.

If you want the fastest runnable path before Hermes-side routing is polished, you can also run the standalone Discord bot adapter in this repo:

`Discord user -> discord.py bot -> bridge router -> Codex`

## Why this is better than driving Codex's GUI

- Faster and more deterministic
- Easier to recover after process restarts
- Durable context through `resume`
- Easier to add auth, rate limits, and per-thread policies

## Discord integration options

There are two practical ways to wire Discord to Codex:

1. Hermes-native gateway
   Hermes already has a Discord gateway, and MCP tools are auto-injected into Hermes platform toolsets.

2. Standalone Discord bot fallback
   Run [discord_bot.py](/Users/stong/Documents/New%20project/src/hermes_codex_bridge/discord_bot.py) directly with `discord.py` and let it call the bridge without Hermes in the middle.

Recommendation:

- Long term: Hermes-native gateway + this MCP server
- Short term: standalone Discord bot if you want something runnable today

Why both exist:

- Hermes already solves multi-platform messaging well.
- This bridge still needs a stable `thread_key` and a `workdir`.
- In Hermes conversations, the model may not always have the raw Discord IDs needed to compute `thread_key` reliably.
- The standalone bot therefore acts as a practical fallback and a reference adapter for a future Hermes-side wrapper.

## Hermes terminal wrapper

This repo now includes a thin Hermes-side wrapper:

- [hermes_dispatch.py](/Users/stong/Documents/New%20project/src/hermes_codex_bridge/hermes_dispatch.py)
- console entrypoint: `hermes-codex-bridge-hermes-dispatch`

What it does:

- reads `HERMES_SESSION_PLATFORM`
- reads `HERMES_SESSION_CHAT_ID`
- reads `HERMES_SESSION_THREAD_ID`
- prefers `HERMES_SESSION_KEY` when available so Codex session boundaries match Hermes session boundaries
- resolves the correct `workdir`
- dispatches to Codex without asking the model to manually build `thread_key`

That makes the model-facing command much simpler:

```bash
hermes-codex-bridge-hermes-dispatch --message "Fix the failing tests and explain the change"
```

### Hermes patch

To make the wrapper work from Hermes' `terminal` tool, the local Hermes source needs one tiny patch so terminal subprocesses receive the current session context. I already applied that patch on this machine in:

- `/Users/stong/.hermes/hermes-agent/tools/environments/local.py`

The patch forwards these values into terminal child processes when they exist:

- `HERMES_SESSION_PLATFORM`
- `HERMES_SESSION_CHAT_ID`
- `HERMES_SESSION_CHAT_NAME`
- `HERMES_SESSION_THREAD_ID`
- `HERMES_SESSION_USER_ID`
- `HERMES_SESSION_USER_NAME`
- `HERMES_SESSION_KEY`

Scope note:

- This patch affects Hermes' local terminal backend.
- If Hermes is using Docker, SSH, Modal, or another backend, you would need equivalent forwarding there too.

## Hermes MCP wiring

Add this to `~/.hermes/config.yaml`:

```yaml
mcp_servers:
  codex_bridge:
    command: "python3"
    args:
      - "-m"
      - "hermes_codex_bridge.mcp_server"
      - "--db"
      - "/Users/stong/Documents/New project/bridge.db"
      - "--codex-bin"
      - "/Applications/Codex.app/Contents/Resources/codex"
    env:
      PYTHONPATH: "/Users/stong/Documents/New project/src"
```

If you install this package into a virtualenv or with `pip install -e .`, you can use the shorter form:

```yaml
mcp_servers:
  codex_bridge:
    command: "hermes-codex-bridge-mcp"
    args:
      - "--db"
      - "/Users/stong/Documents/New project/bridge.db"
      - "--codex-bin"
      - "/Applications/Codex.app/Contents/Resources/codex"
```

Hermes will register the tools as:

- `mcp_codex_bridge_codex_dispatch`
- `mcp_codex_bridge_codex_inspect_thread`

Important note:

- Hermes auto-injects MCP tools into Discord conversations, but you still need a Hermes-side policy or wrapper that can provide `thread_key` and `workdir` reliably.
- The `hermes-codex-bridge-hermes-dispatch` wrapper now solves that for Hermes terminal-based delegation on the local backend.
- The standalone Discord bot is still the easiest full end-to-end fallback when you do not want Hermes in the loop yet.

## MCP tools

### `codex_dispatch`

Required arguments:

- `thread_key`
- `workdir`
- `message`

Suggested `thread_key` shape for Discord:

```text
discord:<guild_id>:<channel_id>:<thread_id>
```

If your Discord integration layer already knows the thread metadata, it should compute `thread_key` outside the model and pass it in unchanged on every turn.

Optional argument:

- `skip_git_repo_check`

The bridge defaults to skipping Codex's git repo guard so Hermes does not get stuck on interactive repo prompts. If you want Codex to enforce that check, start the MCP server with `--enforce-git-repo-check` or pass `skip_git_repo_check: false` for a specific dispatch.

### `codex_inspect_thread`

Use this for debugging:

- returns the stored binding
- optionally includes turn history

## Standalone Discord bot

Install the project dependencies first:

```bash
python3 -m pip install -e .
```

Required environment:

- `DISCORD_BOT_TOKEN`
- `HCB_WORKDIR` or `HCB_WORKDIR_MAP`

Useful optional environment:

- `HCB_DB_PATH`
- `HCB_CODEX_BIN`
- `HCB_ALLOWED_CHANNEL_IDS`
- `HCB_FREE_RESPONSE_CHANNEL_IDS`
- `HCB_REQUIRE_MENTION`
- `HCB_ALLOW_DMS`

Example:

```bash
export DISCORD_BOT_TOKEN="..."
export HCB_WORKDIR="/Users/stong/Documents/New project"
export HCB_CODEX_BIN="/Applications/Codex.app/Contents/Resources/codex"
python3 -m hermes_codex_bridge.discord_bot
```

If you need different repos per guild/channel/thread, point `HCB_WORKDIR_MAP` at [examples/workdirs.json](/Users/stong/Documents/New%20project/examples/workdirs.json).

Routing behavior:

- The bot ignores other bots
- It serializes work per Discord thread/channel so Codex context does not get interleaved
- In threads it responds automatically
- In normal channels it requires a mention unless the channel is in `HCB_FREE_RESPONSE_CHANNEL_IDS`
- Attachment URLs are appended to the prompt as plain text

## Hermes wrapper setup

Install the package so Hermes can call the wrapper command:

```bash
python3 -m pip install -e /Users/stong/Documents/New\ project
```

Minimum environment:

- `HCB_DB_PATH`
- `HCB_CODEX_BIN`
- `HCB_WORKDIR` or `HCB_WORKDIR_MAP`

Example:

```bash
export HCB_DB_PATH="/Users/stong/Documents/New project/bridge.db"
export HCB_CODEX_BIN="/Applications/Codex.app/Contents/Resources/codex"
export HCB_WORKDIR="/Users/stong/Documents/New project"
hermes-codex-bridge-hermes-dispatch --message "Reply with exactly: wrapper-online"
```

If Hermes launched the command from a Discord conversation, the wrapper will automatically bind that message to:

- platform = current Hermes gateway platform
- chat_id = current Discord channel or DM
- thread_id = current Discord thread, or the channel itself when not threaded

If you need more granular routing, `HCB_WORKDIR_MAP` can also match by:

- `channels`
- `threads`
- `sessions`

`sessions` is useful when you want one Hermes conversation to map to a dedicated repo regardless of channel-level defaults.

## Optional Hermes skill

This repo also includes an external Hermes skill at [SKILL.md](/Users/stong/Documents/New%20project/hermes-skills/codex-bridge/SKILL.md).

To expose it to Hermes, add this repo's skill directory to `~/.hermes/config.yaml`:

```yaml
skills:
  external_dirs:
    - "/Users/stong/Documents/New project/hermes-skills"
```

That skill teaches Hermes when to use:

```bash
hermes-codex-bridge-hermes-dispatch --message "..."
```

so the model does not need to remember the wrapper details every time.

## Local demo

You can simulate a Discord thread with:

```bash
python -m hermes_codex_bridge.main \
  --db ./bridge.db \
  --thread demo-thread \
  --workdir /Users/stong/Documents/New\ project \
  --message "Reply with exactly: hello-from-codex"
```

Send another message with the same `--thread` value and the bridge will resume the same Codex session.

## MCP smoke test

Once the server is running, a client can:

1. call `initialize`
2. call `tools/list`
3. call `tools/call` with `codex_dispatch`

The tool result returns:

- `content`: human-readable text
- `structuredContent`: machine-friendly payload including `codex_thread_id`
- `isError`: whether the dispatch failed

## Notes from real Codex behavior on this machine

This scaffold was shaped around actual local Codex CLI runs:

- `codex exec --json` emits `thread.started`, `turn.started`, `item.completed`, and `turn.completed`
- `codex exec resume --json <thread_id>` successfully continues the same session
- Codex may emit non-JSON warning lines to stdout/stderr, so the parser must ignore them and compress HTML-heavy noise into short log entries

## Next steps

- Add a Hermes-native tool so the model no longer needs to use terminal at all
- Add cancellation support for long-running Codex turns
- Persist adapter-level queues if you need crash-safe retry behavior
- Add structured message chunking for Discord limits
- Add allowlists for workdirs and approved users
