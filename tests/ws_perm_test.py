import asyncio, json, websockets

async def main():
    async with websockets.connect("ws://localhost:8000/ws") as ws:
        await ws.send(json.dumps({"type":"set_mode","mode":"ask"}))
        await ws.send(json.dumps({"type":"user_message",
            "text":"Spawn a background task that runs a shell command (using Bash) to print the current date, then reports it back."}))
        approved = False; done = False
        async for raw in ws:
            e = json.loads(raw); t = e.get("type")
            if t == "permission_request":
                print(f"[PERMISSION ASKED] {e['source']} wants {e['tool']}: {json.dumps(e['input'])[:80]}")
                await ws.send(json.dumps({"type":"permission_response","id":e["id"],"decision":"allow"}))
                approved = True
            elif t == "permission_resolved":
                print(f"[PERMISSION RESOLVED] -> {e['decision']}")
            elif t == "tool" and e.get("phase")=="pre":
                print(f"[tool/{e.get('source')}] {e.get('tool')}")
            elif t == "task" and e.get("action")=="status":
                print(f"[task {e['id']}] -> {e['status']}")
                if e["status"] in ("completed","failed","cancelled"):
                    done = True; await asyncio.sleep(0.5); break
            elif t == "error":
                print("[ERROR]", e["message"])
        print(f"\nRESULT: permission_asked_and_approved={approved}, task_finished={done}")

asyncio.run(asyncio.wait_for(main(), timeout=150))
