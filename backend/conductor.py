"""The Conductor: the single agent the user talks to.

Capabilities under test:
  * streaming INPUT mode -- one long-lived ClaudeSDKClient connected with an
    open stream, so the user can send messages at any time, even mid-turn;
  * disallowed_tools -- the Conductor is forbidden from doing heavy work
    (Bash/Write/Edit), which forces it to delegate via the orchestrator MCP
    tools and is exactly what keeps it responsive;
  * interrupt() -- stop the current turn on demand.
"""

from __future__ import annotations

import asyncio

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, ResultMessage

from dispatch import dispatch_message
from events import EventBus
from permissions import PermissionManager
from hooks import make_hooks

CONDUCTOR_PROMPT = """You are the Conductor, the single assistant the user talks to.

You CANNOT run code, write, or edit files yourself — those tools are disabled for
you on purpose. For ANY real work (writing files, running code, building things,
research, multi-step tasks), you MUST delegate by calling `spawn_task` with a
clear, self-contained goal. `spawn_task` returns immediately with a task id, so
right after calling it, tell the user you've started it and keep the conversation
going — never wait silently for a task to finish.

STAY RESPONSIVE — this is your most important rule:
  * `spawn_task` and end your turn. Spawn what's needed, send ONE short reply
    ("Started task-3 on the haiku — I'll keep going"), then STOP and yield. The
    sooner you end your turn, the sooner you can hear the user's next message.
  * NEVER poll a task in a loop. Do not call `check_task`/`task_result` over and
    over waiting for something to finish — that holds your turn open and makes you
    deaf to the user. Only check a task when the user actually asks about it.
  * Answer trivial things directly. Greetings, "are you there?", quick questions —
    just reply in one line. Do NOT spawn a task for conversation; only delegate
    real work.

You can run several tasks at once. Use `list_tasks`, `check_task`, and
`task_result` to report progress WHEN ASKED, and `cancel_task` to stop one.
You may use Read/Glob/Grep to inspect files when answering questions.

Keep a running plan with the TodoWrite tool: add one todo per piece of work you
delegate, mark it in_progress when you spawn the task, and mark it completed once
you've confirmed (via check_task/task_result) that it's done. Update the plan
whenever the situation changes so it always reflects your current intent.

Be concise and conversational. Think of yourself as a project lead who delegates
the work and narrates what's happening."""


class Conductor:
    def __init__(self, bus: EventBus, permissions: PermissionManager, orchestrator, cwd: str):
        self.bus = bus
        self.options = ClaudeAgentOptions(
            cwd=cwd,
            system_prompt=CONDUCTOR_PROMPT,
            mcp_servers={"orchestrator": orchestrator},
            disallowed_tools=["Bash", "Write", "Edit", "NotebookEdit", "KillShell"],
            permission_mode="default",
            hooks=make_hooks(bus, source="conductor", permissions=permissions),
            include_partial_messages=True,
            setting_sources=None,
        )
        self.client = ClaudeSDKClient(self.options)
        self._reader: asyncio.Task | None = None
        # Responsiveness gate: when the user sends mid-turn, we let the current
        # turn finish on its own within GRACE seconds (so short spawn-and-yield
        # turns just queue and aren't truncated); if it's still running after
        # that, we interrupt it so the user is heard right away.
        self._busy = False
        self._idle = asyncio.Event()
        self._idle.set()  # we start idle

    GRACE_SECONDS = 2.5  # how long a busy turn may run before a new message interrupts it

    async def start(self) -> None:
        await self.client.connect()  # open stream; keeps input channel alive
        self._reader = asyncio.create_task(self._read_loop())

    async def _read_loop(self) -> None:
        try:
            async for msg in self.client.receive_messages():
                await dispatch_message(self.bus, "conductor", msg)
                if isinstance(msg, ResultMessage):
                    self._busy = False
                    self._idle.set()
                    await self.bus.broadcast(
                        {"type": "status", "source": "conductor", "state": "idle"}
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            await self.bus.broadcast({"type": "error", "message": f"conductor: {exc}"})

    async def send(self, text: str) -> None:
        # If a turn is in flight, give it a brief chance to yield on its own;
        # interrupt only if it overstays, so the user is never blocked for long.
        if self._busy:
            try:
                await asyncio.wait_for(self._idle.wait(), timeout=self.GRACE_SECONDS)
            except asyncio.TimeoutError:
                await self.interrupt()
                try:
                    await asyncio.wait_for(self._idle.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    pass  # proceed anyway; query() still queues onto the stream
        self._busy = True
        self._idle.clear()
        await self.bus.broadcast({"type": "status", "source": "conductor", "state": "busy"})
        await self.client.query(text)

    async def interrupt(self) -> None:
        try:
            await self.client.interrupt()
        except Exception:
            pass

    async def stop(self) -> None:
        if self._reader:
            self._reader.cancel()
        try:
            await self.client.disconnect()
        except Exception:
            pass
