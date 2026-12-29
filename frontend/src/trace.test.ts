import { describe, expect, it } from "vitest";
import { applyEvent, bySteps, emptyTrace, replay } from "./trace";
import type { AgentEvent } from "./types";

const run: AgentEvent[] = [
  { seq: 1, type: "run_started", question: "q?", model: "demo", tools: ["run_sql"] },
  { seq: 2, type: "llm_reply", step: 1, content: null, tool_calls: [{ name: "run_sql", arguments: "{" }] },
  { seq: 3, type: "tool_error", step: 1, tool: "run_sql", kind: "bad_json", message: "x" },
  { seq: 4, type: "llm_reply", step: 2, content: null, tool_calls: [{ name: "run_sql", arguments: "{}" }] },
  { seq: 5, type: "tool_call", step: 2, tool: "run_sql", arguments: { query: "SELECT 1" } },
  { seq: 6, type: "tool_result", step: 2, tool: "run_sql", output: "1", ms: 12.5 },
  { seq: 7, type: "review", step: 3, passed: true, unsupported: [], checked: 1 },
  { seq: 8, type: "final", answer: "It is 1.", verified: true },
];

describe("trace reducer", () => {
  it("builds the run state from events", () => {
    const t = replay(run);
    expect(t).toMatchObject({ status: "answered", answer: "It is 1.", toolCalls: 1, errors: 1, toolMs: 12.5, lastSeq: 8 });
  });

  it("ignores duplicates after a reconnect", () => {
    const t = replay([...run.slice(0, 6), ...run.slice(3)]);
    expect(t.events).toHaveLength(8);
    expect(t.toolCalls).toBe(1);
  });

  it("marks an answer that failed review as unverified", () => {
    const t = applyEvent(emptyTrace, { seq: 1, type: "final", answer: "777", verified: false, unsupported: ["777"] });
    expect(t.status).toBe("unverified");
    expect(t.unsupported).toEqual(["777"]);
  });

  it("records why a run stopped", () => {
    const t = applyEvent(replay(run.slice(0, 3)), { seq: 4, type: "stopped", reason: "too_many_errors" });
    expect(t.status).toBe("stopped");
    expect(t.stopReason).toBe("too_many_errors");
  });

  it("groups events by step", () => {
    expect(bySteps(run).map((g) => [g.step, g.events.length])).toEqual([[1, 2], [2, 3], [3, 2]]);
  });
});
