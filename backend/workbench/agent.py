"""The agent runtime: an analyst that plans and calls tools, and a reviewer that checks its answer.

The model is never trusted to behave. Every step is checked, and every failure becomes either
feedback the model can act on, or a clean stop with a reason:

| Failure                          | What the runtime does                                   |
| -------------------------------- | ------------------------------------------------------- |
| Arguments are not valid JSON     | Returns the parse error to the model as the tool result |
| Unknown tool                     | Returns the list of real tools                          |
| Arguments fail the schema        | Returns the pydantic errors                             |
| Tool raises or fails             | Returns the error message                               |
| Tool runs past its time limit    | Cancels it and says so                                  |
| Same call repeated               | Refuses to run it again and asks for a new approach     |
| Backend error (network, 429)     | Retries with backoff, then stops                        |
| Answer has unsupported numbers   | Reviewer sends it back, up to REVIEW_ROUNDS times       |
| Too many errors in a row         | Stops: too_many_errors                                  |
| Step budget used up              | Stops: step_budget                                      |
"""
from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from pydantic import ValidationError

from .llm import LLM, LLMError, Reply
from .reviewer import review
from .tools import MAX_OUTPUT_CHARS, Tool, ToolFailure

Emit = Callable[[dict], Awaitable[None]]

SYSTEM = """You are a data analyst for an online store. Answer the user's question using the tools.
- Look up a metric's definition with search_docs before computing it.
- Get every number from run_sql or calculate. Never estimate or invent a number.
- When you have the answer, reply in plain text without calling a tool. Keep it short and give the numbers.
"""


@dataclass
class Limits:
    max_steps: int = 10
    max_consecutive_errors: int = 3
    review_rounds: int = 2
    llm_retries: int = 2
    retry_base_seconds: float = 0.5
    repeat_limit: int = 2


@dataclass
class Result:
    status: str               # answered | unverified | stopped
    answer: str | None
    reason: str | None = None
    steps: int = 0
    tool_calls: int = 0
    errors: Counter = field(default_factory=Counter)


async def _noop(_: dict) -> None:
    return None


async def run_agent(question: str, llm: LLM, tools: dict[str, Tool], emit: Emit = _noop,
                    limits: Limits | None = None) -> Result:
    lim = limits or Limits()
    messages: list[dict] = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}]
    specs = [t.spec() for t in tools.values()]
    outputs: list[str] = []          # successful tool results, for the reviewer
    seen: Counter = Counter()        # (tool, canonical args) -> times called
    res = Result("stopped", None)
    consecutive = 0
    reviews = 0
    await emit({"type": "run_started", "question": question, "model": llm.name, "tools": list(tools)})

    for step in range(1, lim.max_steps + 1):
        res.steps = step
        reply = await _complete_with_retry(llm, messages, specs, lim, emit, res)
        if reply is None:
            return await _stop(res, "llm_error", emit)
        messages.append(reply.as_message())
        await emit({"type": "llm_reply", "step": step, "content": reply.content,
                    "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in reply.tool_calls]})

        if not reply.tool_calls:
            answer = (reply.content or "").strip()
            if not answer:
                consecutive += 1
                res.errors["empty_reply"] += 1
                messages.append({"role": "user", "content": "Your reply was empty. Answer the question or call a tool."})
                await emit({"type": "error", "step": step, "kind": "empty_reply", "message": "empty reply"})
                if consecutive >= lim.max_consecutive_errors:
                    return await _stop(res, "too_many_errors", emit)
                continue
            rv = review(answer, question, outputs)
            await emit({"type": "review", "step": step, "passed": rv.passed, "unsupported": rv.unsupported,
                        "checked": rv.checked})
            if rv.passed:
                res.status, res.answer = "answered", answer
                await emit({"type": "final", "answer": answer, "verified": True})
                return res
            reviews += 1
            if reviews > lim.review_rounds:
                res.status, res.answer, res.reason = "unverified", answer, "review_failed"
                await emit({"type": "final", "answer": answer, "verified": False, "unsupported": rv.unsupported})
                return res
            messages.append({"role": "user", "content": (
                "Reviewer: these numbers do not appear in any tool result: " + ", ".join(rv.unsupported)
                + ". Get them with run_sql or calculate, or remove them, then answer again.")})
            continue

        step_ok = True
        for call in reply.tool_calls:
            content, ok = await _run_call(call, tools, seen, lim, emit, step, res)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
            if ok:
                outputs.append(content)
            step_ok &= ok
        consecutive = 0 if step_ok else consecutive + 1
        if consecutive >= lim.max_consecutive_errors:
            return await _stop(res, "too_many_errors", emit)

    return await _stop(res, "step_budget", emit)


async def _complete_with_retry(llm, messages, specs, lim, emit, res) -> Reply | None:
    for attempt in range(lim.llm_retries + 1):
        try:
            return await llm.complete(messages, specs)
        except LLMError as e:
            res.errors["llm_error"] += 1
            await emit({"type": "error", "kind": "llm_error", "message": str(e)[:300], "attempt": attempt + 1})
            if attempt < lim.llm_retries:
                await asyncio.sleep(lim.retry_base_seconds * 2 ** attempt)
    return None


async def _run_call(call, tools, seen, lim, emit, step, res) -> tuple[str, bool]:
    async def fail(kind: str, message: str) -> tuple[str, bool]:
        res.errors[kind] += 1
        await emit({"type": "tool_error", "step": step, "tool": call.name, "kind": kind, "message": message})
        return f"ERROR ({kind}): {message}", False

    tool = tools.get(call.name)
    if tool is None:
        return await fail("unknown_tool", f"there is no tool named {call.name!r}. Tools: {', '.join(tools)}")
    try:
        raw = json.loads(call.arguments or "{}")
    except json.JSONDecodeError as e:
        return await fail("bad_json", f"arguments are not valid JSON ({e.msg} at position {e.pos})")
    if not isinstance(raw, dict):
        return await fail("bad_json", "arguments must be a JSON object")
    try:
        args = tool.params.model_validate(raw)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, x['loc'])) or 'arguments'}: {x['msg']}" for x in e.errors())
        return await fail("bad_arguments", problems)

    key = (tool.name, json.dumps(args.model_dump(), sort_keys=True))
    seen[key] += 1
    if seen[key] > lim.repeat_limit:
        return await fail("repeated_call", "you already made this exact call "
                          f"{lim.repeat_limit} times; its result will not change. Try a different approach.")

    res.tool_calls += 1
    await emit({"type": "tool_call", "step": step, "tool": tool.name, "arguments": args.model_dump()})
    started = time.perf_counter()
    try:
        out = await asyncio.wait_for(asyncio.to_thread(tool.fn, **args.model_dump()), tool.timeout)
    except asyncio.TimeoutError:
        return await fail("timeout", f"{tool.name} took longer than {tool.timeout:g} s and was stopped")
    except ToolFailure as e:
        return await fail("tool_failed", str(e))
    except Exception as e:  # a bug in a tool must not take the run down
        return await fail("tool_crashed", f"{type(e).__name__}: {e}")
    out = str(out)
    if len(out) > MAX_OUTPUT_CHARS:
        out = out[:MAX_OUTPUT_CHARS] + f"\n(cut to {MAX_OUTPUT_CHARS} characters)"
    await emit({"type": "tool_result", "step": step, "tool": tool.name, "output": out,
                "ms": round((time.perf_counter() - started) * 1000, 1)})
    return out, True


async def _stop(res: Result, reason: str, emit: Emit) -> Result:
    res.status, res.reason = "stopped", reason
    await emit({"type": "stopped", "reason": reason})
    return res
