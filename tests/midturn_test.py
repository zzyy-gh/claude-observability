"""Reproduce: can the user talk to the Conductor WHILE a background task runs?

Plan:
  1. Tell the Conductor to spawn a SLOW background task.
  2. As soon as the task is spawned, send a trivial second message ("say PONG").
  3. Measure how long until the Conductor replies to message #2,
     and whether it replies before the task finishes.
"""
import asyncio, json, time, websockets

START = time.monotonic()
def ts() -> str:
    return f"{time.monotonic() - START:6.1f}s"

async def main():
    uri = "ws://localhost:8000/ws"
    async with websockets.connect(uri) as ws:
        await ws.send(json.dumps({"type": "set_mode", "mode": "auto"}))
        await ws.send(json.dumps({"type": "user_message",
            "text": "Spawn ONE background task whose goal is: 'sleep about 30 seconds "
                    "by counting slowly, then write done.txt'. After you spawn it, just "
                    "tell me the task id. Do not wait for it."}))

        sent_second = False
        async for raw in ws:
            e = json.loads(raw)
            t = e.get("type")

            if t == "user_echo":
                print(f"[{ts()}] >> USER: {e['text'][:60]}")
            elif t == "assistant_end" and e.get("source") == "conductor":
                print(f"[{ts()}] << CONDUCTOR: {e['text'][:100]}")
            elif t == "task" and e.get("action") == "spawned":
                print(f"[{ts()}] -- task spawned: {e['id']}")
                # Mid-task: fire the trivial second message ONCE.
                if not sent_second:
                    sent_second = True
                    await asyncio.sleep(0.5)
                    print(f"[{ts()}] (sending second message now)")
                    await ws.send(json.dumps({"type": "user_message",
                        "text": "Quick — just reply with the single word PONG."}))
            elif t == "task" and e.get("action") == "status":
                print(f"[{ts()}] -- task {e['id']} -> {e['status']}")
            elif t == "status" and e.get("source") == "conductor":
                print(f"[{ts()}]    (conductor {e['state']})")
            elif t == "error":
                print(f"[{ts()}] ERROR: {e['message']}")

asyncio.run(asyncio.wait_for(main(), timeout=90))
