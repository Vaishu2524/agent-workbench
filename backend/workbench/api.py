"""REST API with a live event stream (server-sent events).

POST /api/runs               start a run, returns {"id": ...}
GET  /api/runs               recent runs
GET  /api/runs/{id}          one run
GET  /api/runs/{id}/events   the run's events: past ones first, then live ones until it ends
GET  /api/tools              the tools and their JSON schemas
GET  /api/examples           example questions for the offline demo
GET  /api/health
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import run_agent
from .llm import DEMO_QUESTIONS, LLM, from_env
from .store import Store
from .tools import build_tools

ROOT = Path(__file__).resolve().parents[1]
END_EVENTS = {"final", "stopped"}


class RunRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    provider: str | None = Field(default=None, description="demo or openai; default from LLM_PROVIDER")


def create_app(db_path: Path | None = None, docs_dir: Path | None = None, store_path: Path | str | None = None,
               llm_factory=from_env) -> FastAPI:
    db_path = db_path or Path(os.environ.get("STORE_DB", ROOT / "data" / "store.db"))
    docs_dir = docs_dir or ROOT / "docs"
    tools = build_tools(db_path, docs_dir)
    store_path = Path(store_path or os.environ.get("RUNS_DB", ROOT / "data" / "runs.db"))
    if str(store_path) != ":memory:":
        store_path.parent.mkdir(parents=True, exist_ok=True)
    store = Store(store_path)
    listeners: dict[str, list[asyncio.Queue]] = {}
    tasks: set[asyncio.Task] = set()
    app = FastAPI(title="Agent Workbench")

    async def execute(run_id: str, question: str, llm: LLM) -> None:
        async def emit(event: dict) -> None:
            saved = store.add_event(run_id, event)
            for q in listeners.get(run_id, []):
                q.put_nowait(saved)

        try:
            res = await run_agent(question, llm, tools, emit)
            store.finish_run(run_id, res.status, res.answer, res.reason, res.steps, res.tool_calls,
                             sum(res.errors.values()))
        except Exception as e:  # never leave a run stuck in "running"
            await emit({"type": "stopped", "reason": "internal_error", "message": str(e)[:300]})
            store.finish_run(run_id, "stopped", None, "internal_error", 0, 0, 1)

    @app.get("/api/health")
    def health():
        return {"ok": True, "store_db": db_path.exists()}

    @app.get("/api/tools")
    def list_tools():
        return [t.spec()["function"] for t in tools.values()]

    @app.get("/api/examples")
    def examples():
        return [q for q, _, _ in DEMO_QUESTIONS.values()]

    @app.post("/api/runs", status_code=201)
    async def start_run(req: RunRequest):
        try:
            llm = llm_factory(req.provider)
        except ValueError as e:
            raise HTTPException(400, str(e))
        run_id = store.create_run(req.question, llm.name)
        task = asyncio.create_task(execute(run_id, req.question, llm))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return {"id": run_id, "model": llm.name}

    @app.get("/api/runs")
    def runs():
        return store.list_runs()

    @app.get("/api/runs/{run_id}")
    def run(run_id: str):
        r = store.get_run(run_id)
        if r is None:
            raise HTTPException(404, "run not found")
        return {**r, "events": store.events(run_id)}

    @app.get("/api/runs/{run_id}/events")
    async def stream(run_id: str):
        if store.get_run(run_id) is None:
            raise HTTPException(404, "run not found")

        async def gen():
            q: asyncio.Queue = asyncio.Queue()
            listeners.setdefault(run_id, []).append(q)   # listen first, so no event falls in the gap
            try:
                last = 0
                for ev in store.events(run_id):
                    last = ev["seq"]
                    yield f"data: {json.dumps(ev)}\n\n"
                    if ev["type"] in END_EVENTS:
                        return
                while True:
                    try:
                        ev = await asyncio.wait_for(q.get(), timeout=15)
                    except asyncio.TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    if ev["seq"] <= last:
                        continue
                    last = ev["seq"]
                    yield f"data: {json.dumps(ev)}\n\n"
                    if ev["type"] in END_EVENTS:
                        return
            finally:
                listeners[run_id].remove(q)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    dist = ROOT.parent / "frontend" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
    return app


app = create_app() if os.environ.get("WORKBENCH_NO_APP") != "1" else None
