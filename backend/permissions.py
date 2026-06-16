"""Human-in-the-loop permission gating.

Capability under test: PreToolUse permission decisions. The actual interception
happens in hooks.py (a PreToolUse hook can return permissionDecision allow/deny
and, being async, can block until a human answers). This class holds the policy
and the pending-approval futures.

Note: we deliberately gate via the hook rather than the `can_use_tool` callback,
because in Claude CLI 2.1.170 `can_use_tool` only intercepts MCP tools -- built-in
tools like Bash bypass it, whereas hooks fire for every tool.
"""

from __future__ import annotations

import asyncio
from typing import Any

from events import EventBus

# Tools that require confirmation when mode == "ask".
RISKY_TOOLS = {"Bash", "BashOutput", "KillShell", "WebFetch", "WebSearch"}


class PermissionManager:
    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self.mode = "ask"  # "ask" | "auto"
        self._pending: dict[str, asyncio.Future] = {}
        self._counter = 0

    def set_mode(self, mode: str) -> None:
        if mode in ("ask", "auto"):
            self.mode = mode

    async def decide(self, source: str, tool_name: str, tool_input: dict[str, Any]) -> tuple[str, str]:
        """Return (decision, reason). decision is 'allow' or 'deny'."""
        if self.mode == "auto" or tool_name not in RISKY_TOOLS:
            return "allow", "auto-allowed"

        self._counter += 1
        req_id = f"perm-{self._counter}"
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[req_id] = fut

        await self.bus.broadcast(
            {
                "type": "permission_request",
                "id": req_id,
                "source": source,
                "tool": tool_name,
                "input": tool_input,
                "title": f"Allow {tool_name}?",
            }
        )
        try:
            decision = await fut
        finally:
            self._pending.pop(req_id, None)

        await self.bus.broadcast(
            {"type": "permission_resolved", "id": req_id, "decision": decision}
        )
        if decision == "allow":
            return "allow", "approved by user"
        return "deny", "denied by user"

    def resolve(self, req_id: str, decision: str) -> None:
        fut = self._pending.get(req_id)
        if fut and not fut.done():
            fut.set_result(decision)
