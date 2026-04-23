# Architecture

## End-to-end flow

```mermaid
flowchart LR
    U["Discord User"] --> H["Hermes Gateway"]
    H --> R["Bridge Router"]
    R --> S["SQLite State Store"]
    R --> W["Codex Worker"]
    W --> C["codex exec / codex exec resume"]
    C --> W
    W --> R
    R --> H
    H --> U
```

Fallback deployment without Hermes:

```mermaid
flowchart LR
    U["Discord User"] --> D["discord.py Adapter"]
    D --> R["Bridge Router"]
    R --> S["SQLite State Store"]
    R --> W["Codex Worker"]
    W --> C["codex exec / codex exec resume"]
    C --> W
    W --> R
    R --> D
    D --> U
```

Hermes local-backend wrapper path:

```mermaid
flowchart LR
    U["Discord User"] --> H["Hermes Gateway"]
    H --> T["Hermes terminal tool"]
    T --> X["hermes-codex-bridge-hermes-dispatch"]
    X --> R["Bridge Router"]
    R --> S["SQLite State Store"]
    R --> W["Codex Worker"]
    W --> C["codex exec / codex exec resume"]
    C --> W
    W --> R
    R --> X
    X --> T
    T --> H
    H --> U
```

## Thread binding model

One Discord thread maps to one Codex thread.

```text
discord_thread_key -> codex_thread_id
```

Recommended key:

```text
<platform>:<guild_id>:<channel_id>:<thread_id>
```

Example:

```text
discord:1234:5678:9012
```

Stored fields:

- `thread_key`
- `platform`
- `guild_id`
- `channel_id`
- `thread_id`
- `codex_thread_id`
- `workdir`
- `status`
- `last_user_message_at`
- `last_agent_message_at`

## State machine

### Thread state

```mermaid
stateDiagram-v2
    [*] --> NEW
    NEW --> IDLE: first Discord message stored
    IDLE --> STARTING: run codex exec
    IDLE --> RESUMING: run codex exec resume
    STARTING --> RUNNING
    RESUMING --> RUNNING
    RUNNING --> IDLE: turn.completed ok
    RUNNING --> WAITING_INPUT: agent explicitly asks user a question
    RUNNING --> FAILED: process exit or parse failure
    WAITING_INPUT --> RESUMING: new user reply
    FAILED --> RESUMING: retry
    IDLE --> ARCHIVED: thread closed
```

### Turn state

Each Discord message that gets sent to Codex becomes a turn record:

- `QUEUED`
- `RUNNING`
- `SUCCEEDED`
- `FAILED`
- `CANCELED`

Rule:

- Only one active Codex turn per Discord thread.
- If new messages arrive while a turn is running, append them to a queue.
- When the current turn finishes, pop the next queued message and call `resume`.

Current implementation note:

- The standalone Discord adapter enforces this with an in-memory per-thread queue.
- The MCP server still executes requests synchronously one at a time per server process.

## Dispatch rules

### First message in a Discord thread

Run:

```bash
codex exec --json --skip-git-repo-check -C <workdir> "<prompt>"
```

Then:

- parse `thread.started.thread_id`
- save it as `codex_thread_id`
- stream agent messages upward

### Follow-up message in the same Discord thread

Run:

```bash
codex exec resume --json <codex_thread_id> "<prompt>"
```

This keeps:

- conversation history
- task memory inside the Codex thread
- the same working directory and codebase context if you keep `workdir` fixed

## Why workdir matters

Codex context is not only the chat transcript. It also depends on the repo and filesystem state.

Keep these stable per thread:

- `codex_thread_id`
- `workdir`
- sandbox policy
- any MCP/tool configuration

If you switch `workdir`, treat that as either:

- a new Codex session, or
- an explicit “change workspace” system event

## Event parsing

Observed useful JSONL events:

- `thread.started`
- `turn.started`
- `item.completed`
- `turn.completed`

Observed caveat:

- Codex may emit plain warning lines that are not JSON.
- Some warnings can include multi-line HTML noise, so logs should be truncated before surfacing them to Hermes or Discord.

Parsing rule:

1. Read stdout line by line.
2. Attempt `json.loads`.
3. If parsing fails, store as raw log noise and ignore it for state transitions.

## Suggested Hermes contract

Hermes only needs one bridge call:

```json
{
  "thread_key": "discord:1234:5678:9012",
  "workdir": "/path/to/repo",
  "message": "Fix the failing tests and explain what changed",
  "metadata": {
    "discord_user_id": "abc",
    "discord_message_id": "def"
  }
}
```

For the terminal-wrapper approach, Hermes instead needs only:

```bash
hermes-codex-bridge-hermes-dispatch --message "<user request>"
```

The wrapper derives:

- `platform` from `HERMES_SESSION_PLATFORM`
- `chat_id` from `HERMES_SESSION_CHAT_ID`
- `thread_id` from `HERMES_SESSION_THREAD_ID`
- `session_key` from `HERMES_SESSION_KEY`

If `session_key` is present, the wrapper uses it as the primary Codex thread binding key so Codex follows Hermes' own session isolation rules.

Bridge returns:

```json
{
  "codex_thread_id": "019dabea-47b5-7423-a711-8098ba57e647",
  "status": "succeeded",
  "final_text": "...",
  "events": [...]
}
```

## Production safety checks

- Allowlist Discord users and channels
- Allowlist workdirs
- Add max concurrent Codex workers
- Add per-thread timeout
- Add cancel support
- Persist raw Codex events for replay/debugging
- Truncate or chunk responses to fit Discord limits
