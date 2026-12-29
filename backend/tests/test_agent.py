import asyncio
import json

from workbench.agent import Limits, run_agent
from workbench.llm import LLMError, Reply, ScriptedLLM, ToolCall

FAST = Limits(retry_base_seconds=0)
SQL = "SELECT COUNT(*) AS invoices, SUM(is_cancelled) AS cancelled FROM orders"


def call(name, args, i="c1"):
    return Reply(None, [ToolCall(i, name, args if isinstance(args, str) else json.dumps(args))])


def run(script, tools, limits=FAST):
    events = []

    async def emit(e):
        events.append(e)

    res = asyncio.run(run_agent("How many invoices were cancelled?", ScriptedLLM(script), tools, emit, limits))
    return res, events


def kinds(events):
    return [e.get("kind") for e in events if e["type"] in ("tool_error", "error")]


def test_happy_path(tools):
    res, events = run([call("run_sql", {"query": SQL}), Reply("1 of 3 invoices was cancelled.")], tools)
    assert res.status == "answered" and res.tool_calls == 1
    assert [e["type"] for e in events] == ["run_started", "llm_reply", "tool_call", "tool_result",
                                           "llm_reply", "review", "final"]


def test_bad_json_is_fed_back_and_the_model_recovers(tools):
    res, events = run([call("run_sql", '{"query": "SELECT 1"'), call("run_sql", {"query": SQL}),
                       Reply("1 of 3 invoices was cancelled.")], tools)
    assert res.status == "answered" and kinds(events) == ["bad_json"]


def test_unknown_tool_and_bad_arguments(tools):
    res, events = run([call("delete_everything", {}), call("run_sql", {"sql": SQL}),
                       call("search_docs", {"query": "x", "k": 99}), call("run_sql", {"query": SQL}),
                       Reply("1 of 3 invoices was cancelled.")], tools, Limits(retry_base_seconds=0, max_consecutive_errors=5))
    assert res.status == "answered"
    assert kinds(events) == ["unknown_tool", "bad_arguments", "bad_arguments"]


def test_three_errors_in_a_row_stop_the_run(tools):
    res, events = run([call("nope", {})] * 5, tools)
    assert res.status == "stopped" and res.reason == "too_many_errors" and res.steps == 3


def test_repeated_call_is_refused(tools):
    q = {"query": SQL}
    res, events = run([call("run_sql", q), call("run_sql", q), call("run_sql", q),
                       Reply("1 of 3 invoices was cancelled.")], tools)
    assert res.status == "answered" and res.tool_calls == 2 and kinds(events) == ["repeated_call"]


def test_step_budget(tools):
    script = [call("calculate", {"expression": f"{i} + 1"}) for i in range(20)]
    res, _ = run(script, tools, Limits(max_steps=4))
    assert res.status == "stopped" and res.reason == "step_budget" and res.tool_calls == 4


def test_backend_errors_are_retried_then_stop(tools):
    res, events = run([LLMError("429"), call("run_sql", {"query": SQL}), Reply("1 of 3 invoices was cancelled.")], tools)
    assert res.status == "answered" and kinds(events) == ["llm_error"]
    res, events = run([LLMError("down")] * 3, tools)
    assert res.status == "stopped" and res.reason == "llm_error" and kinds(events) == ["llm_error"] * 3


def test_reviewer_sends_back_a_made_up_number(tools):
    res, events = run([call("run_sql", {"query": SQL}), Reply("1 of 3 invoices was cancelled, worth 4,200 GBP."),
                       Reply("1 of 3 invoices was cancelled.")], tools)
    reviews = [e for e in events if e["type"] == "review"]
    assert [r["passed"] for r in reviews] == [False, True] and reviews[0]["unsupported"] == ["4,200"]
    assert res.status == "answered"


def test_answer_that_never_passes_review_is_marked_unverified(tools):
    res, _ = run([Reply("Exactly 777 invoices.")] * 5, tools)
    assert res.status == "unverified" and res.reason == "review_failed"


def test_crashing_tool_does_not_crash_the_run(tools):
    def boom(expression):
        raise RuntimeError("bug")
    tools["calculate"].fn = boom
    res, events = run([call("calculate", {"expression": "1+1"}), call("run_sql", {"query": SQL}),
                       Reply("1 of 3 invoices was cancelled.")], tools)
    assert res.status == "answered" and kinds(events) == ["tool_crashed"]


def test_slow_tool_times_out(tools):
    import time
    tools["calculate"].fn = lambda expression: time.sleep(2) or "2"
    tools["calculate"].timeout = 0.2
    res, events = run([call("calculate", {"expression": "1+1"}), Reply("No numbers here.")], tools)
    assert kinds(events) == ["timeout"] and res.status == "answered"
