"""The tools the agent can call. Each has a pydantic schema; the agent validates every call against it.

- run_sql: read-only SQL over the store database. Writes are blocked by SQLite itself (an authorizer),
  not by checking the text, so tricks such as comments or a second statement do not get through.
- search_docs: BM25 search over the metric definitions and data dictionary in docs/.
- calculate: arithmetic only, evaluated from the syntax tree, never with eval().
"""
from __future__ import annotations

import ast
import math
import operator
import re
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, Field

MAX_ROWS = 50
SQL_SECONDS = 2.0
MAX_OUTPUT_CHARS = 4000


class ToolFailure(Exception):
    """A tool ran but could not do what was asked. The message goes back to the model."""


@dataclass
class Tool:
    name: str
    description: str
    params: type[BaseModel]
    fn: Callable[..., str]
    timeout: float = 5.0

    def spec(self) -> dict:
        schema = self.params.model_json_schema()
        schema.pop("title", None)
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                  "parameters": schema}}


# --- run_sql ------------------------------------------------------------------------------

class SQLArgs(BaseModel):
    query: str = Field(description="One SQLite SELECT statement.", min_length=1, max_length=4000)


_READ_ONLY = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
              getattr(sqlite3, "SQLITE_RECURSIVE", 33)}  # WITH RECURSIVE is still read-only


def _authorizer(action, *_):
    return sqlite3.SQLITE_OK if action in _READ_ONLY else sqlite3.SQLITE_DENY


def make_run_sql(db_path: Path) -> Callable[..., str]:
    def run_sql(query: str) -> str:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        con.set_authorizer(_authorizer)
        deadline = time.monotonic() + SQL_SECONDS
        con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
        try:
            cur = con.execute(query)  # execute() refuses more than one statement
            cols = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(MAX_ROWS + 1)
        except sqlite3.DatabaseError as e:
            msg = str(e)
            if "interrupted" in msg:
                msg = f"query took longer than {SQL_SECONDS:g} s and was stopped; add filters or a LIMIT"
            elif "not authorized" in msg:
                msg = "only SELECT statements are allowed; the database is read-only"
            raise ToolFailure(f"SQL error: {msg}") from None
        except sqlite3.ProgrammingError as e:
            raise ToolFailure(f"SQL error: {e}") from None
        finally:
            con.close()
        more = len(rows) > MAX_ROWS
        lines = [" | ".join(cols)] + [" | ".join(str(v) for v in r) for r in rows[:MAX_ROWS]]
        if more:
            lines.append(f"(more than {MAX_ROWS} rows; only the first {MAX_ROWS} are shown)")
        if not rows:
            lines.append("(no rows)")
        return "\n".join(lines)

    return run_sql


# --- search_docs --------------------------------------------------------------------------

class SearchArgs(BaseModel):
    query: str = Field(description="What to look up, in a few words.", min_length=1, max_length=300)
    k: int = Field(default=2, ge=1, le=5, description="How many passages to return.")


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


class BM25:
    def __init__(self, passages: list[tuple[str, str]], k1: float = 1.5, b: float = 0.75):
        self.passages = passages
        self.docs = [Counter(_words(f"{title} {text}")) for title, text in passages]
        self.lens = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.lens) / max(len(self.lens), 1)
        n = len(self.docs)
        df = Counter(w for d in self.docs for w in d)
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}
        self.k1, self.b = k1, b

    def search(self, query: str, k: int) -> list[tuple[float, str, str]]:
        q = _words(query)
        scores = []
        for (title, text), d, length in zip(self.passages, self.docs, self.lens):
            s = sum(self.idf.get(w, 0) * d[w] * (self.k1 + 1)
                    / (d[w] + self.k1 * (1 - self.b + self.b * length / self.avg)) for w in q if w in d)
            scores.append((s, title, text))
        return [x for x in sorted(scores, reverse=True)[:k] if x[0] > 0]


def load_passages(docs_dir: Path) -> list[tuple[str, str]]:
    """Each '## ' section of each markdown file is one passage."""
    out = []
    for path in sorted(docs_dir.glob("*.md")):
        for block in re.split(r"\n(?=## )", path.read_text()):
            lines = block.strip().splitlines()
            if lines and lines[0].startswith("## "):
                out.append((f"{path.stem} / {lines[0][3:].strip()}", "\n".join(lines[1:]).strip()))
    return out


def make_search_docs(docs_dir: Path) -> Callable[..., str]:
    index = BM25(load_passages(docs_dir))

    def search_docs(query: str, k: int = 2) -> str:
        hits = index.search(query, k)
        if not hits:
            return "No matching passage. Try other words."
        return "\n\n".join(f"[{title}]\n{text}" for _, title, text in hits)

    return search_docs


# --- calculate ----------------------------------------------------------------------------

class CalcArgs(BaseModel):
    expression: str = Field(description="Arithmetic such as (1200 - 950) / 950 * 100.", min_length=1, max_length=200)


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}


def calculate(expression: str) -> str:
    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ToolFailure("exponent too large")
            return _OPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        raise ToolFailure("only numbers and + - * / % ** ( ) are allowed")

    try:
        value = ev(ast.parse(expression.replace(",", ""), mode="eval"))
    except SyntaxError:
        raise ToolFailure("could not parse the expression") from None
    except ZeroDivisionError:
        raise ToolFailure("division by zero") from None
    return f"{round(value, 6):g}" if isinstance(value, float) else str(value)


# --- registry -----------------------------------------------------------------------------

def build_tools(db_path: Path, docs_dir: Path) -> dict[str, Tool]:
    tools = [
        Tool("run_sql", "Run one read-only SQLite SELECT on the store database (tables: orders, "
             "order_lines, products). Returns at most 50 rows.", SQLArgs, make_run_sql(db_path), timeout=5.0),
        Tool("search_docs", "Search the metric definitions and data dictionary. Use it before "
             "computing a metric, to get its exact definition.", SearchArgs, make_search_docs(docs_dir), timeout=2.0),
        Tool("calculate", "Evaluate arithmetic exactly. Use it instead of doing maths in your head.",
             CalcArgs, calculate, timeout=1.0),
    ]
    return {t.name: t for t in tools}
