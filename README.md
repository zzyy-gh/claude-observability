# 🛰️ Agent Observatory

A small local webapp for exercising the **Claude Agent SDK** (Python). You chat
with **one** agent — the *Conductor* — and watch *everything* it does in a live
activity stream: tool calls, background workers, hooks, and permission prompts.

The twist: it's **not turn-based**. The Conductor delegates real work to
**background worker agents** (separate SDK sessions running concurrently), so it
stays responsive — you can keep chatting while tasks run.

![one agent, a live plan, and many concurrent workers](docs/hero.png)

## Run it

> Uses your **Claude Code subscription** login — no API key needed.
> Make sure you're logged in (`claude` CLI) and that **`ANTHROPIC_API_KEY` is unset**
> (if set, the SDK bills the API instead of your subscription).

```bash
pip install -r requirements.txt
python -m uvicorn main:app --app-dir backend --port 8000
# open http://localhost:8000
```

Try: *"Start three background tasks: write fib.py and run it, write a haiku to
haiku.txt, and make colors.json. Spawn them now."* — then keep chatting while
they run. Toggle **Ask/Auto** (top right) to require approval for risky tools.

## What it tests (capability → where)

| SDK capability | Where in the code |
|---|---|
| Streaming **input** mode (talk mid-turn) | `conductor.py` — persistent `ClaudeSDKClient` + `connect()` then `query()` |
| Streaming **output** (live deltas) | `dispatch.py` — `include_partial_messages` → `assistant_delta`/`assistant_end` |
| **Concurrent** agent sessions (background work) | `tasks.py` — one `ClaudeSDKClient` per worker via `asyncio` |
| Custom **in-process MCP tools** | `tasks.py` — `@tool` + `create_sdk_mcp_server` (spawn/list/check/result/cancel) |
| **Hooks** (Pre/PostToolUse) | `hooks.py` — drive the activity feed |
| **Permission gating** (allow/deny, human-in-loop) | `hooks.py` + `permissions.py` — PreToolUse `permissionDecision` |
| **`interrupt()`** | `tasks.py` `cancel()`, `conductor.py` (Stop button) |
| **`disallowed_tools`** | `conductor.py` — Conductor can't Bash/Write, so it *must* delegate |
| **Live plan / todos** (always current) | `hooks.py` intercepts `TodoWrite` → pinned **Plan** panel + per-task checklists |

### Design note: why permissions live in a hook, not `can_use_tool`
In Claude CLI 2.1.170, the `can_use_tool` callback only intercepts **MCP** tools —
built-in tools like `Bash` bypass it. **PreToolUse hooks fire for every tool**, so
the human-approval gate is implemented there (`hooks.py` → `permissions.decide`).

## Architecture

```
browser ──WebSocket──> FastAPI (main.py)
                          │
            ┌─────────────┴───────────────┐
            │ Conductor (chat, delegates)  │  one persistent SDK session
            │  tools: spawn/check/cancel…  │
            └─────────────┬───────────────┘
              spawns (non-blocking)
        ┌──────────┬──────────┬──────────┐
        │ worker 1 │ worker 2 │ worker 3 │  each its own SDK session + sandbox dir
        └──────────┴──────────┴──────────┘
        all push events (hooks, text, permissions) ──> the one activity stream
```

Workers run in `sandbox/<task-id>/`. Files are isolated per task.

The Conductor keeps a running plan via the `TodoWrite` tool; we intercept it in
the hook and render it as a pinned **Plan** panel (and per-worker checklists) that
always reflects the agent's current intent — not a replay, the latest state.

## Bonus: observe your *real* CLI usage in the same feed
`cli-hook/` wires Claude Code's own hooks to this app. Merge
`cli-hook/settings-snippet.json` into `~/.claude/settings.json` (fix the path),
and your everyday `claude` tool calls POST to `/ingest` and appear in the activity
stream under a `⌨ CLI` lane. Note: hooks give **tool-level** events, not token
streams (that depth is SDK-only).

## Future work
- **Machine-wide CLI observability.** Today `/ingest` accepts `Pre/PostToolUse`
  from one project's hooks. The natural next step is a single global hook config in
  `~/.claude/settings.json` that captures **every** Claude Code session on this
  machine and **all** hook events — `UserPromptSubmit`, `Stop`, `SubagentStart/Stop`,
  `SessionStart/End`, `Notification`, `PreCompact` — not just tool calls. Tag each
  event with its session id and project, give each live session its own lane in the
  activity stream, and persist events (e.g. JSONL or SQLite) so you can scroll back
  through history. That turns this from a demo into a real always-on dashboard of
  your everyday Claude Code usage.
- **Session resume** — a sidebar of past conversations via `resume=session_id`.
- **Per-task interrupt streaming** — surface partial output when a worker is cancelled.

## Files
```
backend/
  main.py         FastAPI: serves UI, WebSocket bridge, /ingest
  conductor.py    the single chat agent (delegates everything)
  tasks.py        TaskManager + worker agents + orchestrator MCP tools
  permissions.py  ask/auto policy + pending-approval futures
  hooks.py        Pre/PostToolUse: activity events, permission gate, plan capture
  dispatch.py     SDK messages -> clean UI events
  events.py       WebSocket broadcast bus
  reaper.py       kills worker subprocesses on exit; reaps orphans on startup
frontend/
  index.html      single-file UI (no build step)
tests/
  smoke_test.py   one-shot auth check (run this first if unsure)
  ws_test.py / ws_perm_test.py   headless WebSocket tests
  ui_test.py / ui_concurrency.py Playwright UI tests
cli-hook/         optional: stream your real CLI usage into the feed
docs/             screenshots
```
