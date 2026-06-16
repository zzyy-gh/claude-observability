"""Headless end-to-end test: behaves like the browser over the WebSocket."""
import asyncio, json, websockets

async def main():
    uri = "ws://localhost:8000/ws"
    seen = {"task_spawned": 0, "task_completed": 0, "tool": 0, "assistant": 0, "perm": 0}
    async with websockets.connect(uri) as ws:
        await ws.send(json.dumps({"type": "set_mode", "mode": "auto"}))
        await ws.send(json.dumps({"type": "user_message",
            "text": "Use a background task to create a file poem.txt with a 3-line haiku about background agents. Tell me when you've started it."}))
        try:
            async for raw in ws:
                e = json.loads(raw)
                t = e.get("type")
                if t == "assistant_end" and e.get("source") == "conductor":
                    seen["assistant"] += 1
                    print(f"[conductor] {e['text'][:120]}")
                elif t == "task" and e.get("action") == "spawned":
                    seen["task_spawned"] += 1
                    print(f"[task spawned] {e['id']}: {e['goal'][:80]}")
                elif t == "task" and e.get("action") == "status":
                    print(f"[task {e['id']}] -> {e['status']}")
                    if e["status"] in ("completed", "failed", "cancelled"):
                        seen["task_completed"] += 1
                elif t == "tool":
                    seen["tool"] += 1
                    if e.get("phase") == "pre":
                        print(f"[tool/{e.get('source')}] {e.get('tool')}")
                elif t == "permission_request":
                    seen["perm"] += 1
                elif t == "error":
                    print(f"[ERROR] {e['message']}")
                if seen["task_completed"] >= 1:
                    await asyncio.sleep(1)
                    break
        except asyncio.TimeoutError:
            pass
    print("\nSUMMARY:", seen)

asyncio.run(asyncio.wait_for(main(), timeout=150))
