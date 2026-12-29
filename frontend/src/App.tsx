import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { api, streamEvents } from "./api";
import { Timeline } from "./Timeline";
import { applyEvent, emptyTrace, reasonText, type Trace } from "./trace";
import type { AgentEvent, RunSummary } from "./types";

type Action = { kind: "reset" } | { kind: "event"; event: AgentEvent };

function reducer(t: Trace, a: Action): Trace {
  return a.kind === "reset" ? emptyTrace : applyEvent(t, a.event);
}

const STATUS_LABEL: Record<string, string> = {
  running: "Running", answered: "Verified", unverified: "Unverified", stopped: "Stopped",
};

export default function App() {
  const [trace, dispatch] = useReducer(reducer, emptyTrace);
  const [question, setQuestion] = useState("");
  const [provider, setProvider] = useState("demo");
  const [examples, setExamples] = useState<string[]>([]);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  const close = useRef<() => void>(() => {});

  const refreshRuns = useCallback(() => api.runs().then(setRuns).catch(() => {}), []);

  useEffect(() => {
    api.examples().then(setExamples).catch(() => {});
    refreshRuns();
    return () => close.current();
  }, [refreshRuns]);

  const open = (id: string) => {
    close.current();
    dispatch({ kind: "reset" });
    close.current = streamEvents(id, (event) => dispatch({ kind: "event", event }), refreshRuns);
  };

  const ask = async (q: string) => {
    if (q.trim().length < 3) return;
    setError(null);
    try {
      const { id } = await api.start(q.trim(), provider);
      open(id);
      refreshRuns();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const busy = trace.status === "running";

  return (
    <div className="layout">
      <aside>
        <h2>Recent runs</h2>
        <ul className="runs">
          {runs.map((r) => (
            <li key={r.id}>
              <button onClick={() => open(r.id)} title={r.question}>
                <span className={`dot ${r.status}`} />
                <span className="q">{r.question}</span>
              </button>
            </li>
          ))}
          {!runs.length && <li className="muted">No runs yet.</li>}
        </ul>
      </aside>

      <main>
        <header>
          <h1>Agent Workbench</h1>
          <p className="muted">
            Ask a question about a UK online store's 541,909 order lines. An analyst agent plans and calls tools; a
            reviewer checks every number in its answer.
          </p>
        </header>

        <form
          className="ask"
          onSubmit={(e) => {
            e.preventDefault();
            ask(question);
          }}
        >
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="e.g. Which 5 countries bring the most revenue?"
            aria-label="Question"
          />
          <select value={provider} onChange={(e) => setProvider(e.target.value)} aria-label="Model">
            <option value="demo">Offline demo (rule-based)</option>
            <option value="openai">LLM from server settings</option>
          </select>
          <button disabled={busy || question.trim().length < 3}>{busy ? "Running" : "Ask"}</button>
        </form>

        <div className="examples">
          {examples.map((q) => (
            <button
              key={q}
              onClick={() => {
                setQuestion(q);
                ask(q);
              }}
              disabled={busy}
            >
              {q}
            </button>
          ))}
        </div>

        {error && <div className="banner bad">{error}</div>}

        {trace.status !== "idle" && (
          <section className="run">
            <div className="run-head">
              <div>
                <div className="question">{trace.question}</div>
                <div className="muted small">{trace.model}</div>
              </div>
              <span className={`status ${trace.status}`}>{STATUS_LABEL[trace.status]}</span>
            </div>

            <div className="stats">
              <div><b>{trace.toolCalls}</b> tool calls</div>
              <div><b>{trace.errors}</b> errors caught</div>
              <div><b>{Math.round(trace.toolMs)}</b> ms in tools</div>
            </div>

            {trace.answer && (
              <div className={`answer ${trace.status}`}>
                {trace.status === "unverified" && (
                  <div className="warn-line">
                    Not verified: {trace.unsupported.join(", ")} did not come from any tool result.
                  </div>
                )}
                <pre>{trace.answer}</pre>
              </div>
            )}
            {trace.status === "stopped" && <div className="banner bad">{reasonText(trace.stopReason)}</div>}

            <h3>Trace</h3>
            <Timeline events={trace.events} />
          </section>
        )}
      </main>
    </div>
  );
}
