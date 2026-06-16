"""PreToolUse / PostToolUse hooks: observability AND permission gating.

Capabilities under test: hooks as the single source of truth for tool activity,
and PreToolUse permission decisions (allow/deny) that can block a tool until a
human approves it in the browser. The PreToolUse hook fires for every tool --
built-in and MCP alike -- which is why we gate here instead of in can_use_tool.
"""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import HookContext, HookMatcher

from events import EventBus
from permissions import PermissionManager


def _summarize_result(response: Any) -> str:
    text = ""
    if isinstance(response, dict):
        content = response.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    text += block.get("text", "")
        else:
            text = str(response.get("stdout") or response.get("result") or response)
    else:
        text = str(response)
    text = text.strip().replace("\n", " ")
    return text[:160] + ("…" if len(text) > 160 else "")


def make_hooks(bus: EventBus, source: str, permissions: PermissionManager) -> dict[str, list[HookMatcher]]:
    async def pre_tool(input: Any, tool_use_id: str | None, context: HookContext):
        tool_name = input.get("tool_name")
        tool_input = input.get("tool_input") or {}

        # TodoWrite is the agent's live plan -- surface it as the latest plan
        # state instead of a noisy generic tool row.
        if tool_name == "TodoWrite":
            todos = tool_input.get("todos") or []
            await bus.broadcast(
                {
                    "type": "todos",
                    "source": source,
                    "todos": [
                        {"content": t.get("content", ""), "status": t.get("status", "pending")}
                        for t in todos
                        if isinstance(t, dict)
                    ],
                }
            )
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                    "permissionDecisionReason": "plan update",
                }
            }

        await bus.broadcast(
            {
                "type": "tool",
                "phase": "pre",
                "source": source,
                "tool_use_id": tool_use_id or input.get("tool_use_id"),
                "tool": tool_name,
                "input": tool_input,
            }
        )
        decision, reason = await permissions.decide(source, tool_name, tool_input or {})
        if decision == "deny":
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "permissionDecisionReason": reason,
            }
        }

    async def post_tool(input: Any, tool_use_id: str | None, context: HookContext):
        if input.get("tool_name") == "TodoWrite":
            return {}  # plan updates are shown via the 'todos' event, not as tool rows
        await bus.broadcast(
            {
                "type": "tool",
                "phase": "post",
                "source": source,
                "tool_use_id": tool_use_id or input.get("tool_use_id"),
                "tool": input.get("tool_name"),
                "summary": _summarize_result(input.get("tool_response")),
            }
        )
        return {}

    return {
        "PreToolUse": [HookMatcher(hooks=[pre_tool], timeout=600)],
        "PostToolUse": [HookMatcher(hooks=[post_tool])],
    }
