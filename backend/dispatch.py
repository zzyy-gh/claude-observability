"""Translate raw SDK messages into clean UI events.

Capability under test: streaming. With `include_partial_messages=True` the SDK
emits StreamEvent deltas; we forward text deltas live (assistant_delta) and then
finalize each bubble authoritatively (assistant_end) so the UI feels live but
never drifts from the real content. Thinking blocks are surfaced too.

`source` is "conductor" for the chat agent, or a task id for a worker.
"""

from __future__ import annotations

from claude_agent_sdk import (
    AssistantMessage,
    ResultMessage,
    StreamEvent,
    TextBlock,
    ThinkingBlock,
    ToolUseBlock,
)

from events import EventBus


async def dispatch_message(bus: EventBus, source: str, msg: object) -> None:
    if isinstance(msg, StreamEvent):
        event = msg.event or {}
        if event.get("type") == "content_block_delta":
            delta = event.get("delta", {})
            if delta.get("type") == "text_delta" and delta.get("text"):
                await bus.broadcast(
                    {"type": "assistant_delta", "source": source, "text": delta["text"]}
                )
        return

    if isinstance(msg, AssistantMessage):
        for block in msg.content:
            if isinstance(block, TextBlock):
                if block.text.strip():
                    await bus.broadcast(
                        {"type": "assistant_end", "source": source, "text": block.text}
                    )
            elif isinstance(block, ThinkingBlock):
                if block.thinking.strip():  # skip empty/redacted thinking blocks
                    await bus.broadcast(
                        {"type": "thinking", "source": source, "text": block.thinking}
                    )
            elif isinstance(block, ToolUseBlock):
                # Tool lifecycle is reported by hooks; nothing to do here.
                pass
        return

    # ResultMessage / UserMessage / SystemMessage: control flow is handled by the
    # caller's loop (conductor -> idle, worker -> task done), so nothing to emit.
