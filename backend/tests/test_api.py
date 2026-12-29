import json
import time

from fastapi.testclient import TestClient

from workbench.api import create_app
from workbench.llm import DemoPlanner


def make_client(db, tmp_path):
    return TestClient(create_app(db_path=db, store_path=tmp_path / "runs.db", llm_factory=lambda p: DemoPlanner()))


def wait_done(client, run_id):
    for _ in range(100):
        r = client.get(f"/api/runs/{run_id}").json()
        if r["status"] != "running":
            return r
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_demo_run_end_to_end(db, tmp_path):
    with make_client(db, tmp_path) as client:
        rid = client.post("/api/runs", json={"question": "What share of invoices were cancelled?"}).json()["id"]
        run = wait_done(client, rid)
        assert run["status"] == "answered" and run["tool_calls"] == 2
        assert "33.33" in run["answer"]
        types = [e["type"] for e in run["events"]]
        assert types[0] == "run_started" and types[-1] == "final"

        with client.stream("GET", f"/api/runs/{rid}/events") as s:
            streamed = [json.loads(line[6:]) for line in s.iter_lines() if line.startswith("data: ")]
        assert [e["seq"] for e in streamed] == list(range(1, len(types) + 1))

        assert client.get("/api/runs").json()[0]["id"] == rid


def test_validation_and_404(db, tmp_path):
    with make_client(db, tmp_path) as client:
        assert client.post("/api/runs", json={"question": ""}).status_code == 422
        assert client.get("/api/runs/nope").status_code == 404
        assert {t["name"] for t in client.get("/api/tools").json()} == {"run_sql", "search_docs", "calculate"}
