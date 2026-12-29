export type AgentEvent =
  | { seq: number; type: "run_started"; question: string; model: string; tools: string[] }
  | { seq: number; type: "llm_reply"; step: number; content: string | null; tool_calls: { name: string; arguments: string }[] }
  | { seq: number; type: "tool_call"; step: number; tool: string; arguments: Record<string, unknown> }
  | { seq: number; type: "tool_result"; step: number; tool: string; output: string; ms: number }
  | { seq: number; type: "tool_error"; step: number; tool: string; kind: string; message: string }
  | { seq: number; type: "error"; kind: string; message: string; step?: number; attempt?: number }
  | { seq: number; type: "review"; step: number; passed: boolean; unsupported: string[]; checked: number }
  | { seq: number; type: "final"; answer: string; verified: boolean; unsupported?: string[] }
  | { seq: number; type: "stopped"; reason: string; message?: string };

export interface RunSummary {
  id: string;
  question: string;
  model: string;
  status: "running" | "answered" | "unverified" | "stopped";
  answer: string | null;
  reason: string | null;
  steps: number | null;
  tool_calls: number | null;
  errors: number | null;
  created_at: number;
  finished_at: number | null;
}
