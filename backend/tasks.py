"""Background-worker orchestration.

Capabilities under test:
  * concurrent ClaudeSDKClient sessions (one subprocess per worker, all running
    at once via asyncio tasks) -- this is what lets the agent keep chatting while
    work happens;
  * custom in-process MCP tools (spawn/list/check/cancel/result) that the
    Conductor calls to manage those workers;
  * interrupt() to cancel a running worker mid-task.

The SDK has no built-in task primitive, so this small layer is the orchestration
the Conductor drives.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    create_sdk_mcp_server,
    tool,
)

from dispatch import dispatch_message
from events import EventBus
from hooks import make_hooks
from permissions import PermissionManager

WORKER_PROMPT = (
    "You are a focused worker agent. You have ONE goal and a private working "
    "directory (your cwd). For any multi-step goal, first lay out a short plan "
    "with the TodoWrite tool and keep it updated as you progress (in_progress -> "
    "completed). Do the work directly using your tools, then finish with a short "
    "summary of what you produced. Keep all file writes inside your working directory."
)


@dataclass
class Task:
    id: str
    goal: str
    cwd: str
    status: str = "running"  # running | completed | failed | cancelled
    summary: str = ""
    client: ClaudeSDKClient | None = None
    aio: asyncio.Task | None = None
    last_text: str = ""


class TaskManager:
    def __init__(self, bus: EventBus, permissions: PermissionManager, sandbox: Path, reaper=None) -> None:
        self.bus = bus
        self.permissions = permissions
        self.sandbox = sandbox
        self.reaper = reaper
        self.tasks: dict[str, Task] = {}
        self._counter = 0

    # ---- orchestration --------------------------------------------------
    def spawn(self, goal: str) -> Task:
        self._counter += 1
        task_id = f"task-{self._counter}"
        cwd = self.sandbox / task_id
        cwd.mkdir(parents=True, exist_ok=True)
        task = Task(id=task_id, goal=goal, cwd=str(cwd))
        self.tasks[task_id] = task
        task.aio = asyncio.create_task(self._run(task))
        return task

    async def _set_status(self, task: Task, status: str) -> None:
        task.status = status
        await self.bus.broadcast(
            {
                "type": "task",
                "action": "status",
                "id": task.id,
                "status": status,
                "summary": task.summary,
            }
        )

    async def _run(self, task: Task) -> None:
        await self.bus.broadcast(
            {"type": "task", "action": "spawned", "id": task.id, "goal": task.goal}
        )
        options = ClaudeAgentOptions(
            cwd=task.cwd,
            system_prompt=WORKER_PROMPT,
            permission_mode="default",
            hooks=make_hooks(self.bus, source=task.id, permissions=self.permissions),
            include_partial_messages=True,
            setting_sources=None,
            max_turns=40,
        )
        client = ClaudeSDKClient(options)
        task.client = client
        try:
            await client.connect()
            if self.reaper is not None:
                self.reaper.persist()  # record the new worker subprocess for orphan reaping
            await client.query(task.goal)
            async for msg in client.receive_messages():
                await dispatch_message(self.bus, task.id, msg)
                if isinstance(msg, ResultMessage):
                    if task.status == "cancelling":
                        task.summary = "Cancelled."
                        await self._set_status(task, "cancelled")
                    elif msg.is_error:
                        task.summary = "Worker ended with an error."
                        await self._set_status(task, "failed")
                    else:
                        task.summary = task.last_text or "Done."
                        await self._set_status(task, "completed")
                    break
                # remember last assistant text as the summary
                from claude_agent_sdk import AssistantMessage, TextBlock

                if isinstance(msg, AssistantMessage):
                    for b in msg.content:
                        if isinstance(b, TextBlock) and b.text.strip():
                            task.last_text = b.text.strip()
        except asyncio.CancelledError:
            await self._set_status(task, "cancelled")
            raise
        except Exception as exc:  # noqa: BLE001 - surface any worker failure to the UI
            task.summary = f"{type(exc).__name__}: {exc}"
            await self._set_status(task, "failed")
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

    async def cancel(self, task_id: str) -> bool:
        task = self.tasks.get(task_id)
        if not task or task.status not in ("running",):
            return False
        task.status = "cancelling"
        if task.client is not None:
            try:
                await task.client.interrupt()
            except Exception:
                pass
        return True

    async def shutdown(self) -> None:
        for task in list(self.tasks.values()):
            if task.client is not None:
                try:
                    await task.client.interrupt()
                except Exception:
                    pass
            if task.aio is not None:
                task.aio.cancel()


# ---- custom MCP tools the Conductor uses --------------------------------
def build_orchestrator_server(manager: TaskManager):
    """Return an in-process MCP server exposing task tools, bound to `manager`."""

    def _text(s: str) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": s}]}

    @tool(
        "spawn_task",
        "Start a background worker agent to do a piece of work. Returns immediately "
        "with a task id so you can keep talking to the user while it runs.",
        {"goal": str},
    )
    async def spawn_task(args: dict[str, Any]) -> dict[str, Any]:
        task = manager.spawn(args["goal"])
        return _text(
            f"Started {task.id} (running in background). "
            f"Goal: {task.goal}. Use check_task('{task.id}') for status."
        )

    @tool("list_tasks", "List all background tasks and their current status.", {})
    async def list_tasks(args: dict[str, Any]) -> dict[str, Any]:
        if not manager.tasks:
            return _text("No tasks yet.")
        lines = [f"{t.id}: {t.status} — {t.goal}" for t in manager.tasks.values()]
        return _text("\n".join(lines))

    @tool(
        "check_task",
        "Check one background task's status and latest progress.",
        {"task_id": str},
    )
    async def check_task(args: dict[str, Any]) -> dict[str, Any]:
        t = manager.tasks.get(args["task_id"])
        if not t:
            return _text(f"No such task: {args['task_id']}")
        latest = t.last_text or "(no output yet)"
        return _text(f"{t.id}: {t.status}\nGoal: {t.goal}\nLatest: {latest}")

    @tool(
        "task_result",
        "Get the final result/summary of a finished background task.",
        {"task_id": str},
    )
    async def task_result(args: dict[str, Any]) -> dict[str, Any]:
        t = manager.tasks.get(args["task_id"])
        if not t:
            return _text(f"No such task: {args['task_id']}")
        if t.status == "running":
            return _text(f"{t.id} is still running.")
        return _text(f"{t.id} [{t.status}]: {t.summary or t.last_text or '(no summary)'}")

    @tool("cancel_task", "Cancel a running background task.", {"task_id": str})
    async def cancel_task(args: dict[str, Any]) -> dict[str, Any]:
        ok = await manager.cancel(args["task_id"])
        return _text(
            f"Cancelling {args['task_id']}." if ok else f"Could not cancel {args['task_id']}."
        )

    return create_sdk_mcp_server(
        name="orchestrator",
        version="1.0.0",
        tools=[spawn_task, list_tasks, check_task, task_result, cancel_task],
    )
