"""The reviewer agent: a deterministic check that every number in an answer is grounded.

A number counts as grounded if it appears in the question, in any tool result, or equals one
of them after rounding (1234.567 may be written 1,234.57 or 1,235 or 1.23K). Anything else is
treated as made up, and the answer goes back to the analyst to fix.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_NUM = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?\s*[kKmM%]?(?![\w])")


def numbers(text: str) -> list[tuple[str, float]]:
    out = []
    for m in _NUM.finditer(text):
        raw = m.group().strip()
        s = raw.replace(",", "").rstrip("%").strip()
        scale = 1.0
        if s[-1:] in "kK":
            s, scale = s[:-1], 1e3
        elif s[-1:] in "mM":
            s, scale = s[:-1], 1e6
        try:
            out.append((raw, float(s) * scale))
        except ValueError:
            continue
    return out


def _decimals(raw: str) -> int:
    core = raw.replace(",", "").rstrip("%kKmM ").strip()
    return len(core.split(".")[1]) if "." in core else 0


def _matches(raw: str, value: float, source: float) -> bool:
    if value == source:
        return True
    unit = 10 ** -_decimals(raw)
    if raw.rstrip()[-1:] in "kK":
        unit *= 1e3
    elif raw.rstrip()[-1:] in "mM":
        unit *= 1e6
    return abs(value - source) <= unit / 2 + 1e-9


@dataclass
class Review:
    passed: bool
    unsupported: list[str]
    checked: int


def review(answer: str, question: str, tool_outputs: list[str]) -> Review:
    sources = [v for text in [question, *tool_outputs] for _, v in numbers(text)]
    claims = numbers(answer)
    bad = []
    for raw, value in claims:
        # Small whole numbers ("top 5", "2 tables", list markers) are not claims about the data.
        if value.is_integer() and 0 <= value <= 12 and "%" not in raw:
            continue
        if not any(_matches(raw, value, s) for s in sources):
            bad.append(raw)
    return Review(passed=not bad, unsupported=bad, checked=len(claims))
