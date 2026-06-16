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

You can run several tasks at once. Use `list_tasks`, `check_task`, and
`task_result` to report progress when asked, and `cancel_task` to stop one.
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

    async def start(self) -> None:
        await self.client.connect()  # open stream; keeps input channel alive
        self._reader = asyncio.create_task(self._read_loop())

    async def _read_loop(self) -> None:
        try:
            async for msg in self.client.receive_messages():
                await dispatch_message(self.bus, "conductor", msg)
                if isinstance(msg, ResultMessage):
                    await self.bus.broadcast(
                        {"type": "status", "source": "conductor", "state": "idle"}
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            await self.bus.broadcast({"type": "error", "message": f"conductor: {exc}"})

    async def send(self, text: str) -> None:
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
