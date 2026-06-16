"""FastAPI app: serves the single-page UI and bridges the browser <-> agents
over one WebSocket.

Run:  uvicorn main:app --app-dir backend --port 8000
Then open http://localhost:8000
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse

from conductor import Conductor
from events import EventBus
from permissions import PermissionManager
from reaper import ProcessReaper
from tasks import TaskManager, build_orchestrator_server

ROOT = Path(__file__).resolve().parent.parent
SANDBOX = ROOT / "sandbox"
FRONTEND = ROOT / "frontend" / "index.html"

bus = EventBus()
permissions = PermissionManager(bus)
reaper = ProcessReaper(ROOT / ".observatory_pids")
task_manager = TaskManager(bus, permissions, SANDBOX, reaper)
orchestrator = build_orchestrator_server(task_manager)
conductor = Conductor(bus, permissions, orchestrator, cwd=str(SANDBOX))


@asynccontextmanager
async def lifespan(app: FastAPI):
    SANDBOX.mkdir(parents=True, exist_ok=True)
    if os.environ.get("ANTHROPIC_API_KEY"):
        print("WARNING: ANTHROPIC_API_KEY is set; the SDK will bill the API, not your subscription.")
    reaped = reaper.reap_orphans()  # clean up any subprocesses a prior hard kill left behind
    if reaped:
        print(f"Reaped {reaped} orphaned subprocess(es) from a previous run.")
    await conductor.start()
    reaper.persist()
    print("Conductor ready. Open http://localhost:8000")
    yield
    await task_manager.shutdown()
    await conductor.stop()
    reaper.kill_tree()  # belt-and-suspenders: ensure no worker subprocess survives


app = FastAPI(lifespan=lifespan)


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(FRONTEND)


@app.post("/ingest")
async def ingest(request: Request) -> JSONResponse:
    """Reuse the activity stream for your *real* Claude Code CLI sessions.

    A PreToolUse/PostToolUse hook in ~/.claude/settings.json posts the hook
    payload here; we surface it in the same feed under a 'cli' lane. This is
    the "same observability, two sources" idea -- the CLI gives tool-level
    events (not token streams), which is exactly what hooks expose.
    """
    data = await request.json()
    name = data.get("hook_event_name", "")
    await bus.broadcast(
        {
            "type": "cli",
            "phase": "post" if name == "PostToolUse" else "pre",
            "tool": data.get("tool_name"),
            "input": data.get("tool_input"),
            "response": str(data.get("tool_response", ""))[:200],
        }
    )
    return JSONResponse({"ok": True})


@app.websocket("/ws")
async def ws(websocket: WebSocket) -> None:
    await websocket.accept()
    await bus.add(websocket)
    # On connect, replay current task list so a fresh page isn't blank.
    for t in task_manager.tasks.values():
        await websocket.send_json(
            {"type": "task", "action": "spawned", "id": t.id, "goal": t.goal}
        )
        await websocket.send_json(
            {"type": "task", "action": "status", "id": t.id, "status": t.status, "summary": t.summary}
        )
    await websocket.send_json({"type": "mode", "mode": permissions.mode})
    try:
        while True:
            data = await websocket.receive_json()
            await handle_client_message(data)
    except WebSocketDisconnect:
        await bus.remove(websocket)
    except Exception:
        await bus.remove(websocket)


async def handle_client_message(data: dict) -> None:
    kind = data.get("type")
    if kind == "user_message":
        text = (data.get("text") or "").strip()
        if text:
            await bus.broadcast({"type": "user_echo", "text": text})
            await conductor.send(text)
    elif kind == "permission_response":
        permissions.resolve(data.get("id", ""), data.get("decision", "deny"))
    elif kind == "set_mode":
        permissions.set_mode(data.get("mode", "ask"))
        await bus.broadcast({"type": "mode", "mode": permissions.mode})
    elif kind == "cancel_task":
        await task_manager.cancel(data.get("id", ""))
    elif kind == "interrupt":
        await conductor.interrupt()
