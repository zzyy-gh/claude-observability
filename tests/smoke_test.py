"""Phase 1 auth smoke test.

Confirms the Claude Agent SDK can drive the model using the local Claude Code
subscription login (OAuth) WITHOUT a billed ANTHROPIC_API_KEY.

Run:  python backend/smoke_test.py
Expect: a short greeting printed, then a ResultMessage with cost/usage info.
"""

import asyncio
import os

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ResultMessage,
    TextBlock,
    query,
)


async def main() -> None:
    if os.environ.get("ANTHROPIC_API_KEY"):
        print(
            "WARNING: ANTHROPIC_API_KEY is set -- the SDK will bill the API "
            "instead of using your subscription. Unset it to test subscription auth."
        )

    options = ClaudeAgentOptions(
        system_prompt="You are a terse assistant.",
        max_turns=1,
        # No setting_sources -> ignore local project/global config for a clean test.
    )

    print("Sending one-shot query through the SDK...\n")
    async for message in query(prompt="Say hello in exactly five words.", options=options):
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    print(f"  assistant> {block.text}")
        elif isinstance(message, ResultMessage):
            print("\n--- ResultMessage ---")
            print(f"  is_error : {message.is_error}")
            print(f"  duration : {message.duration_ms} ms")
            print(f"  cost_usd : {message.total_cost_usd}")
            print("\nAuth OK: the SDK reached the model. You're good to build.")


if __name__ == "__main__":
    asyncio.run(main())
