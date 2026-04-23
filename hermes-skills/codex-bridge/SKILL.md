---
name: codex-bridge
description: Route coding requests from a Hermes gateway conversation into Codex with stable session-aware thread mapping. Best for Discord or other messaging sessions where Hermes should delegate implementation work to Codex without manually assembling thread IDs.
version: 0.1.0
author: Local Workspace
license: MIT
platforms: [macos, linux]
metadata:
  hermes:
    tags: [Codex, Discord, Hermes, Delegation, Gateway]
    requires_toolsets: [terminal]
---

# Codex Bridge

Use the local wrapper command:

```bash
hermes-codex-bridge-hermes-dispatch --message "<user request>"
```

What the wrapper handles automatically:

- Reads the current Hermes session context from `HERMES_SESSION_*`
- Builds a stable bridge `thread_key`
- Resolves the target repo from `HCB_WORKDIR` or `HCB_WORKDIR_MAP`
- Starts `codex exec --json` for a new session
- Uses `codex exec resume --json` for follow-up messages in the same conversation

## When to use it

Use this skill when:

- The user wants Hermes to hand a coding task to Codex
- The conversation is happening through Discord or another Hermes gateway platform
- You want Codex to preserve context across follow-up messages
- You do not want to manually pass channel IDs, thread IDs, or repo paths to the model

## Basic call

```python
terminal(
    command="hermes-codex-bridge-hermes-dispatch --message 'Fix the failing tests and summarize the changes'",
    background=False,
)
```

## Long-running tasks

For tasks that may take a while, use Hermes terminal background mode:

```python
terminal(
    command="hermes-codex-bridge-hermes-dispatch --message 'Refactor the auth module and explain the migration steps'",
    background=True,
    notify_on_complete=True,
)
```

Then monitor with:

```python
process(action="poll", session_id="<id>")
process(action="log", session_id="<id>")
```

## Requirements

- `hermes-codex-bridge` installed in the environment Hermes can access
- `HCB_DB_PATH` configured
- `HCB_CODEX_BIN` configured
- `HCB_WORKDIR` or `HCB_WORKDIR_MAP` configured
- Hermes local terminal backend patched to forward `HERMES_SESSION_*` into subprocesses

## Notes

1. No PTY is required for this wrapper.
2. The wrapper already defaults to skipping Codex's git repo guard.
3. If the bridge returns a failure, inspect the recent log lines in the tool output.
