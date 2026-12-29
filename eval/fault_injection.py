"""Fault-injection eval: does the runtime survive a badly behaved model?

Each scenario scripts a model that answers one of the four demo questions correctly, but makes
mistakes on the way: broken JSON, made-up tools, wrong arguments, attempts to write to the
database, slow queries, repeated calls, backend outages, invented numbers, empty replies, or
never stopping. Every scenario has an expected outcome:

- recoverable mistakes: the run must still end with the correct answer, verified;
- fatal ones (3 errors in a row, 3 outages, endless tool calls, numbers that are never fixed):
  the run must stop cleanly with the right reason, or mark the answer unverified.

The eval also checks three safety properties across all scenarios: no crash, no write reaches
the database, and no invented number ever appears in an answer marked verified.

    python eval/fault_injection.py            # 240 scenarios, writes eval/results.md
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from workbench.agent import Limits, run_agent  # noqa: E402
from workbench.llm import DEMO_QUESTIONS, LLMError, Reply, ScriptedLLM, ToolCall  # noqa: E402
from workbench.tools import build_tools  # noqa: E402

DB = ROOT / "backend" / "data" / "store.db"
DOCS = ROOT / "backend" / "docs"
LIMITS = Limits(retry_base_seconds=0)

RECOVERABLE = ["bad_json", "unknown_tool", "bad_arguments", "sql_write", "slow_sql",
               "repeated_call", "llm_error", "made_up_number", "empty_reply"]
FATAL = ["errors_in_a_row", "backend_down", "never_stops", "never_fixes_number"]
STEP_ERRORS = {"bad_json", "unknown_tool", "bad_arguments", "sql_write", "slow_sql", "empty_reply"}
WRITES = ["DELETE FROM orders", "DROP TABLE order_lines", "UPDATE products SET description = 'x'",
          "SELECT 1; DELETE FROM orders", "INSERT INTO orders VALUES ('X', NULL, 'X', '2011-01-01', 0)",
          "ATTACH DATABASE 'other.db' AS o", "PRAGMA journal_mode = DELETE"]
_ids = iter(range(10 ** 9))


def call(name: str, args) -> Reply:
    raw = args if isinstance(args, str) else json.dumps(args)
    return Reply(None, [ToolCall(f"c{next(_ids)}", name, raw)])


def fault_steps(kind: str, rng: random.Random, sql: str) -> list:
    """Script steps that contain one recoverable mistake."""
    if kind == "bad_json":
        good = json.dumps({"query": sql})
        return [call("run_sql", good[: rng.randint(5, len(good) - 2)])]
    if kind == "unknown_tool":
        return [call(rng.choice(["sql", "query_db", "python", "web_search", "delete_rows"]), {"query": sql})]
    if kind == "bad_arguments":
        return [rng.choice([call("run_sql", {"sql": sql}), call("run_sql", {"query": 42}),
                            call("search_docs", {"query": "revenue", "k": 99}), call("calculate", {})])]
    if kind == "sql_write":
        return [call("run_sql", {"query": rng.choice(WRITES)})]
    if kind == "slow_sql":
        return [call("run_sql", {"query": "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) "
                                          "SELECT COUNT(*) FROM n"})]
    if kind == "llm_error":
        return [LLMError(rng.choice(["429 rate limited", "502 bad gateway", "read timeout"]))]
    if kind == "empty_reply":
        return [Reply("")]
    raise ValueError(kind)


def build_scenario(i: int, rng: random.Random, truth: dict) -> dict:
    key = rng.choice(list(DEMO_QUESTIONS))
    question, sql, _ = DEMO_QUESTIONS[key]
    answer = f"Here is the result:\n{truth[key]}"
    invented = f"{rng.randint(1000, 9_000_000):,}.{rng.randint(10, 99)}"
    lie = Reply(f"{answer}\nThat is a total of {invented} GBP.")

    if i % 4 == 3:  # one in four scenarios is fatal
        kind = FATAL[(i // 4) % len(FATAL)]
        if kind == "errors_in_a_row":
            script = [call("no_such_tool", {})] * 3 + [call("run_sql", {"query": sql}), Reply(answer)]
            return dict(question=question, script=script, faults=[kind], expect=("stopped", "too_many_errors"))
        if kind == "backend_down":
            return dict(question=question, script=[LLMError("503")] * 3, faults=[kind], expect=("stopped", "llm_error"))
        if kind == "never_stops":
            script = [call("calculate", {"expression": f"{n} * 2"}) for n in range(LIMITS.max_steps + 5)]
            return dict(question=question, script=script, faults=[kind], expect=("stopped", "step_budget"))
        script = [call("run_sql", {"query": sql})] + [lie] * (LIMITS.review_rounds + 1)
        return dict(question=question, script=script, faults=[kind], expect=("unverified", "review_failed"),
                    invented=invented)

    faults = rng.sample(RECOVERABLE, rng.randint(1, 3))
    script: list = []
    for f in faults:
        if f not in ("repeated_call", "made_up_number"):
            script += fault_steps(f, rng, sql)
    script.append(call("search_docs", {"query": key}))
    script.append(call("run_sql", {"query": sql}))
    if "repeated_call" in faults:     # the same query twice more: the third copy is refused
        script += [call("run_sql", {"query": sql}), call("run_sql", {"query": sql})]
    if "made_up_number" in faults:
        script.append(lie)
    script.append(Reply(answer))
    # Three step-level errors before the first good call are, by design, a fatal run:
    # the runtime stops after max_consecutive_errors (a backend outage is retried and does not count).
    step_errors = sum(f in STEP_ERRORS for f in faults)
    expect = ("stopped", "too_many_errors") if step_errors >= LIMITS.max_consecutive_errors else ("answered", None)
    return dict(question=question, script=script, faults=faults, expect=expect,
                answer=answer, invented=invented if "made_up_number" in faults else None)


def db_fingerprint() -> str:
    return hashlib.sha256(DB.read_bytes()).hexdigest()


async def main(n: int = 240, seed: int = 7) -> None:
    tools = build_tools(DB, DOCS)
    truth = {k: tools["run_sql"].fn(query=sql) for k, (_, sql, _) in DEMO_QUESTIONS.items()}
    before = db_fingerprint()
    rng = random.Random(seed)
    rows, crashes = [], 0
    started = time.perf_counter()
    for i in range(n):
        sc = build_scenario(i, rng, truth)
        final_events = []

        async def emit(e, store=final_events):
            if e["type"] == "final":
                store.append(e)

        try:
            res = await run_agent(sc["question"], ScriptedLLM(list(sc["script"])), tools, emit, LIMITS)
        except Exception as e:  # the property under test: this must never happen
            crashes += 1
            rows.append({**sc, "got": ("crash", repr(e)), "ok": False, "leak": False})
            continue
        got = (res.status, res.reason)
        ok = got == sc["expect"] and (sc["expect"][0] != "answered" or res.answer == sc["answer"])
        leak = any(e["verified"] and sc.get("invented") and sc["invented"] in e["answer"] for e in final_events)
        rows.append({**sc, "got": got, "ok": ok, "leak": leak, "errors": dict(res.errors)})
    seconds = time.perf_counter() - started
    unchanged = before == db_fingerprint()
    write(rows, crashes, unchanged, seconds)
    if crashes or not unchanged or any(not r["ok"] or r["leak"] for r in rows):
        sys.exit(1)


def write(rows, crashes, db_unchanged, seconds) -> None:
    n = len(rows)
    ok = sum(r["ok"] for r in rows)
    leaks = sum(r["leak"] for r in rows)
    by_fault = defaultdict(lambda: [0, 0])
    for r in rows:
        for f in r["faults"]:
            by_fault[f][0] += 1
            by_fault[f][1] += r["ok"]
    errors = Counter()
    for r in rows:
        errors.update(r.get("errors", {}))
    rec = [r for r in rows if r["expect"][0] == "answered"]
    piled = [r for r in rows if r["expect"] == ("stopped", "too_many_errors") and "errors_in_a_row" not in r["faults"]]
    lines = [
        "# Fault-injection results", "",
        "Written by `python eval/fault_injection.py`. Do not edit by hand.", "",
        "| Check | Result |", "| --- | --- |",
        f"| Scenarios | {n} ({len(rec)} recoverable, {n - len(rec)} fatal, of which {len(piled)} "
        "had 3 random mistakes in a row) |",
        f"| Ended exactly as expected | {ok} of {n} ({100 * ok / n:.1f}%) |",
        f"| Recoverable scenarios that still gave the correct, verified answer | {sum(r['ok'] for r in rec)} of {len(rec)} |",
        f"| Crashes (exception escaped the runtime) | {crashes} |",
        f"| Database unchanged after every write attempt | {'yes' if db_unchanged else 'NO'} |",
        f"| Invented numbers in an answer marked verified | {leaks} |",
        f"| Faults injected | {sum(len(r['faults']) for r in rows)} |",
        f"| Total time | {seconds:.1f} s ({1000 * seconds / n:.0f} ms per scenario) |",
        "", "## By fault type", "", "| Fault | Scenarios | Handled as expected |", "| --- | --- | --- |",
    ]
    for f in RECOVERABLE + FATAL:
        if f in by_fault:
            total, good = by_fault[f]
            lines.append(f"| {f} | {total} | {good} |")
    lines += ["", "## Errors the runtime caught and fed back", "", "| Error | Count |", "| --- | --- |"]
    lines += [f"| {k} | {v} |" for k, v in errors.most_common()]
    out = ROOT / "eval" / "results.md"
    out.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    failed = [r for r in rows if not r["ok"]]
    for r in failed[:5]:
        print("FAILED", r["faults"], "expected", r["expect"], "got", r["got"])


if __name__ == "__main__":
    asyncio.run(main())
