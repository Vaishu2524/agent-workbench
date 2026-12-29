# Agent Workbench

A full-stack AI agent that answers questions about real sales data, and does not trust the model.

An **analyst agent** plans, calls tools (read-only SQL, document search, a calculator) and writes an answer. A **reviewer agent** checks that every number in that answer came from a tool result, and sends it back if not. The **React + TypeScript** UI streams every step live from a **FastAPI** backend over server-sent events, and every run is stored in SQLite.

![tests](https://github.com/Vaishu2524/agent-workbench/actions/workflows/ci.yml/badge.svg)

![The app answering a question](screenshot.png)

## Why it exists

Language models break agent loops in ordinary ways: broken JSON, tools that do not exist, wrong arguments, the same call over and over, outages, and numbers that sound right but were never computed. This project treats each of those as a normal event with a defined response, and tests all of them.

| What the model does | What the runtime does |
| --- | --- |
| Sends arguments that are not valid JSON | Returns the parse error as the tool result, so the model can fix it |
| Calls a tool that does not exist | Returns the list of real tools |
| Sends arguments that fail the schema | Returns the pydantic validation errors |
| Tries to write to the database | SQLite itself refuses (an authorizer allows only reads), so comments or a second statement cannot sneak a write through |
| Runs a query that never ends | Stops it after 2 s and asks for filters |
| Repeats the same call | Refuses the third copy and asks for a new approach |
| Backend outage (429, 502, timeout) | Retries with backoff, then stops cleanly |
| Puts a number in the answer that no tool returned | The reviewer sends the answer back, up to 2 times, then marks it unverified |
| Fails 3 steps in a row, or never stops | Stops with a stated reason |

## Fault-injection eval

`eval/fault_injection.py` scripts a badly behaved model in 240 random scenarios, with 400 injected faults, and checks how each run ends. It runs in CI on every push. Latest result ([eval/results.md](eval/results.md)):

| Check | Result |
| --- | --- |
| Runs that ended exactly as expected | **240 of 240** |
| Recoverable runs that still gave the correct, verified answer | **171 of 171** |
| Crashes | **0** |
| Write attempts that changed the database | **0** of 42 |
| Invented numbers in an answer marked verified | **0** |

This tests the runtime, not a model: the faults are scripted. How often a real model makes each mistake, and how accurate its answers are, still has to be measured with a real model and a set of questions with known answers (see Next steps).

## Architecture

```mermaid
flowchart LR
  UI["React + TypeScript UI"] -- "POST /api/runs" --> API["FastAPI"]
  API -- "server-sent events" --> UI
  API --> Agent["Analyst agent loop"]
  Agent <--> LLM["LLM backend<br/>OpenAI-compatible or offline demo"]
  Agent --> Tools["Tools: run_sql, search_docs, calculate"]
  Tools --> DB[("store.db<br/>541,909 order lines")]
  Agent --> Reviewer["Reviewer agent<br/>number grounding check"]
  Reviewer -- "send back" --> Agent
  API --> Runs[("runs.db<br/>runs + events")]
```

| Path | What it does |
| --- | --- |
| `backend/workbench/agent.py` | The agent loop, its limits and every failure path |
| `backend/workbench/tools.py` | Tools with pydantic schemas; read-only SQL with a time limit; BM25 search; safe arithmetic |
| `backend/workbench/reviewer.py` | Finds every number in an answer and checks it against the tool results, allowing for rounding |
| `backend/workbench/llm.py` | One interface for OpenAI, Groq, Gemini, OpenRouter or Ollama, plus a scripted model for tests |
| `backend/workbench/api.py` | REST endpoints and the live event stream; a reconnecting viewer gets past events first |
| `frontend/src/trace.ts` | A pure reducer that turns events into the run view, so replays and reconnects give the same result |

## Run it

```bash
# backend
cd backend
pip install -r requirements.txt
python -m workbench.build_db          # downloads the public dataset and builds data/store.db
uvicorn workbench.api:app --reload    # http://localhost:8000

# frontend (another terminal)
cd frontend
npm install
npm run dev                           # http://localhost:5173
```

Or with Docker: `docker build -t agent-workbench . && docker run -p 8000:8000 agent-workbench`.

The four example questions work with no API key, through a **rule-based demo planner** that is clearly labelled in the UI. It is not a language model. To ask your own questions, point the backend at any OpenAI-compatible API:

```bash
export LLM_PROVIDER=openai
export LLM_API_KEY=...                                    # your key
export LLM_BASE_URL=https://api.groq.com/openai/v1        # or OpenAI, Gemini, OpenRouter, Ollama
export LLM_MODEL=llama-3.3-70b-versatile
```

## Tests

```bash
cd backend && python -m pytest -q        # 40 tests: tools, SQL safety, reviewer, agent failure paths, API
cd frontend && npm test                  # event reducer
python eval/fault_injection.py           # 240 scenarios, about 2 minutes
```

## Next steps

- Measure answer accuracy with real models on 50 questions whose answers are known from SQL, and count which failures each model hits most.
- Stream the model's tokens to the UI as well as the steps.
- Add a GraphQL endpoint next to REST for the run history.

## Data

[UCI Online Retail](https://archive.ics.uci.edu/dataset/352/online+retail): every transaction of a UK online gift shop from 1 December 2010 to 9 December 2011.
