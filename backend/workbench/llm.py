"""Language model backends.

Every backend has one method, `complete(messages, tools)`, that takes OpenAI-style chat
messages and tool specs and returns a `Reply`. The agent never sees which backend it uses.

- `OpenAICompatible` talks to any server with the OpenAI chat completions API:
  OpenAI, Groq, Gemini's OpenAI endpoint, OpenRouter or a local Ollama.
- `ScriptedLLM` returns replies written in advance. Tests and the fault-injection eval use it.
- `DemoPlanner` is NOT a language model. It is a small rule-based planner for the example
  questions, so the app can be tried with no API key. The UI labels it as such.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Callable, Protocol

import httpx


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text, exactly as the model produced it


@dataclass
class Reply:
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)

    def as_message(self) -> dict:
        msg: dict = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [{"id": c.id, "type": "function",
                                  "function": {"name": c.name, "arguments": c.arguments}}
                                 for c in self.tool_calls]
        return msg


class LLM(Protocol):
    name: str

    async def complete(self, messages: list[dict], tools: list[dict]) -> Reply: ...


class LLMError(Exception):
    """The backend failed (network, rate limit, bad response). The agent may retry."""


class OpenAICompatible:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 60.0):
        self.base_url, self.api_key, self.model, self.timeout = base_url.rstrip("/"), api_key, model, timeout
        self.name = f"openai-compatible:{model}"

    async def complete(self, messages: list[dict], tools: list[dict]) -> Reply:
        body = {"model": self.model, "messages": messages, "tools": tools, "temperature": 0}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                r = await client.post(f"{self.base_url}/chat/completions", json=body,
                                      headers={"Authorization": f"Bearer {self.api_key}"})
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            raise LLMError(str(e)) from e
        calls = [ToolCall(c.get("id", f"call_{i}"), c["function"]["name"], c["function"].get("arguments") or "{}")
                 for i, c in enumerate(msg.get("tool_calls") or [])]
        return Reply(msg.get("content"), calls)


class ScriptedLLM:
    """Replays `script`: a list of Replies, or a function from the message history to a Reply."""

    def __init__(self, script: list[Reply | Exception] | Callable[[list[dict]], Reply], name: str = "scripted"):
        self.script, self.name, self.calls = script, name, 0

    async def complete(self, messages: list[dict], tools: list[dict]) -> Reply:
        self.calls += 1
        if callable(self.script):
            return self.script(messages)
        if not self.script:
            return Reply("I have no more steps.")
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


# --- Offline demo -----------------------------------------------------------------------

NOT_PRODUCTS = "('POST', 'DOT', 'M', 'BANK CHARGES', 'AMAZONFEE', 'CRUK', 'D', 'S', 'B', 'PADS')"

# key -> (example question, SQL, one-line note on the definition used)
DEMO_QUESTIONS = {
    "top countries": ("Which 5 countries bring the most revenue?",
                      "SELECT o.country, ROUND(SUM(l.quantity * l.unit_price), 2) AS net_revenue_gbp "
                      "FROM order_lines l JOIN orders o USING (invoice) "
                      "GROUP BY o.country ORDER BY net_revenue_gbp DESC LIMIT 5",
                      "Net revenue in GBP: cancellations are included as negative lines, so they undo their sales."),
    "best products": ("What are the 5 best-selling products by units?",
                      "SELECT p.description, SUM(l.quantity) AS net_units FROM order_lines l "
                      f"JOIN products p USING (sku) WHERE l.sku NOT IN {NOT_PRODUCTS} AND l.unit_price > 0 "
                      "GROUP BY p.description ORDER BY net_units DESC LIMIT 5",
                      "Net units: cancelled lines are subtracted, and postage and fee codes are left out."),
    "monthly revenue": ("How did monthly revenue change during 2011?",
                        "SELECT strftime('%Y-%m', o.invoice_date) AS month, "
                        "ROUND(SUM(l.quantity * l.unit_price), 2) AS net_revenue_gbp FROM order_lines l "
                        "JOIN orders o USING (invoice) WHERE o.invoice_date >= '2011-01-01' "
                        "AND o.invoice_date < '2011-12-01' GROUP BY month ORDER BY month",
                        "Net revenue in GBP by month. December 2011 is left out because the data stops on 9 December."),
    "cancellation rate": ("What share of invoices were cancelled?",
                          "SELECT COUNT(*) AS invoices, SUM(is_cancelled) AS cancelled, "
                          "ROUND(100.0 * SUM(is_cancelled) / COUNT(*), 2) AS cancelled_pct FROM orders",
                          "An invoice counts as cancelled when its number starts with C."),
}


class DemoPlanner:
    """Rule-based stand-in for an LLM, for the example questions only.

    Step 1 looks up the matching metric definition, step 2 runs a fixed SQL query,
    step 3 writes an answer from the rows. It shows the full agent flow with no API key.
    """

    name = "demo-planner (rule-based, not an LLM)"

    async def complete(self, messages: list[dict], tools: list[dict]) -> Reply:
        question = next(m["content"] for m in messages if m["role"] == "user").lower()
        key = next((k for k, (q, _, _) in DEMO_QUESTIONS.items()
                    if k in question or q.lower().rstrip("?") in question), None)
        done = [m for m in messages if m["role"] == "tool"]
        if key is None:
            return Reply("The offline demo only knows the example questions. "
                         "Set an LLM provider to ask your own.")
        if len(done) == 0:
            return Reply(None, [ToolCall("demo_1", "search_docs", json.dumps({"query": key}))])
        if len(done) == 1:
            return Reply(None, [ToolCall("demo_2", "run_sql", json.dumps({"query": DEMO_QUESTIONS[key][1]}))])
        rows = done[-1]["content"]
        return Reply(f"From the query result:\n\n{rows}\n\n{DEMO_QUESTIONS[key][2]}")


def from_env(provider: str | None = None) -> LLM:
    """Pick a backend. `demo` needs nothing; `openai` reads LLM_BASE_URL, LLM_API_KEY, LLM_MODEL."""
    provider = provider or os.environ.get("LLM_PROVIDER", "demo")
    if provider == "demo":
        return DemoPlanner()
    if provider == "openai":
        key = os.environ.get("LLM_API_KEY")
        if not key:
            raise ValueError("LLM_API_KEY is not set")
        return OpenAICompatible(os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"), key,
                                os.environ.get("LLM_MODEL", "gpt-4o-mini"))
    raise ValueError(f"unknown provider {provider!r}")


def strip_code_fence(text: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
