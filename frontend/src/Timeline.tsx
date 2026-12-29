import type { AgentEvent } from "./types";
import { bySteps } from "./trace";

function Args({ value }: { value: unknown }) {
  const text = typeof value === "object" && value && "query" in value ? String((value as { query: string }).query) : JSON.stringify(value);
  return <code className="args">{text}</code>;
}

function EventRow({ e }: { e: AgentEvent }) {
  switch (e.type) {
    case "llm_reply":
      if (e.tool_calls.length) return null; // the tool_call row shows the same thing, validated
      return <div className="row think">Model replied with an answer</div>;
    case "tool_call":
      return (
        <div className="row call">
          <span className="tag">{e.tool}</span>
          <Args value={e.arguments} />
        </div>
      );
    case "tool_result":
      return (
        <details className="row result">
          <summary>
            Result from <b>{e.tool}</b> in {e.ms} ms
          </summary>
          <pre>{e.output}</pre>
        </details>
      );
    case "tool_error":
      return (
        <div className="row bad">
          <span className="tag warn">{e.kind}</span> {e.message} <span className="muted">(sent back to the model)</span>
        </div>
      );
    case "error":
      return (
        <div className="row bad">
          <span className="tag warn">{e.kind}</span> {e.message}
          {e.attempt ? <span className="muted"> attempt {e.attempt}</span> : null}
        </div>
      );
    case "review":
      return e.passed ? (
        <div className="row good">Reviewer: all {e.checked} numbers found in tool results</div>
      ) : (
        <div className="row bad">
          Reviewer: not found in any tool result: <b>{e.unsupported.join(", ")}</b>. Sent back.
        </div>
      );
    default:
      return null;
  }
}

export function Timeline({ events }: { events: AgentEvent[] }) {
  const groups = bySteps(events);
  if (!groups.length) return null;
  return (
    <ol className="timeline">
      {groups.map((g, i) => (
        <li key={`${g.step}-${i}`}>
          <div className="step">Step {g.step}</div>
          <div className="rows">
            {g.events.map((e) => (
              <EventRow key={e.seq} e={e} />
            ))}
          </div>
        </li>
      ))}
    </ol>
  );
}
