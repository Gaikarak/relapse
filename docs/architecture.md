# Architecture

Relapse is one Python process that runs a small shop, breaks it, and lets an agent repair it under supervision. A React app shows it live.

```mermaid
flowchart LR
  subgraph browser[Browser]
    ui[React + three.js]
  end
  subgraph control[Control room, one process]
    api[FastAPI] --> room[ControlRoom]
    room --> graph[LangGraph workflow]
    graph --> brain[Investigator: LLM or runbook]
    graph --> mem[(Memory: Cognee or SQLite)]
    graph -->|read-only checks| lab[Lab]
    graph -->|approved fix| lab
  end
  subgraph shop[The shop, real processes]
    storefront --> orders --> inventory --> db[(SQLite)]
    orders --> payments --> bank[bank]
  end
  ui -->|break, approve, reject| api
  api -->|server-sent events| ui
  lab --> shop
```

## The workflow

```mermaid
stateDiagram-v2
  [*] --> recall
  recall --> investigate
  investigate --> investigate: one read-only check
  investigate --> approve: diagnosis with cited evidence
  investigate --> [*]: limit reached, unresolved
  approve --> repair: a person says yes
  approve --> investigate: a person says no, with a reason
  repair --> verify
  verify --> remember: shop recovered
  verify --> investigate: still broken, first attempt
  verify --> [*]: still broken, second attempt
  remember --> [*]
```

| Rule | Where it lives |
|---|---|
| The agent cannot change anything while investigating | `tools.py` offers checks only |
| A diagnosis must cite checks that actually ran | `check_diagnosis` in `agent.py` |
| Only `approved: true` counts as approval | `approve` in `agent.py` |
| A fix must be one of six and must apply to the shop | `Lab.apply` in `shop/lab.py` |
| Recovery is measured with 40 test orders | `verify` in `agent.py` |
| Only recovered incidents are remembered | the edge from `verify` to `remember` |
| 18 checks, 2 fixes and 80,000 tokens at most | constants in `agent.py` |

State is checkpointed at every step and the model's conversation is rebuilt from stored evidence. Nothing depends on a provider session, and any step can be replayed.

## The shop

Four FastAPI services run as separate processes. Failures are done to them for real: the index is dropped, the process is killed, a second process holds an exclusive lock, a release leaks every second payment slot. Each incident also includes harmless changes, so "what changed last" is never a safe answer.

| Symptom | Cause | Its lookalike |
|---|---|---|
| Payments cannot be reached | wrong service address | service crashed |
| Payments time out | timeout too short | bank degraded |
| Payments are refused as busy | concurrency limit too low | slot leak in a release |
| Checkout is very slow | missing database index | database lock held |
| Orders are rejected | orders release breaks the contract | inventory release breaks the contract |
| The bank refuses every payment | bank key invalid | |
| Customers are turned away | rate limit too low | |

## Memory

Both memories implement `recall`, `remember`, `all` and `clear`.

- **Cognee** stores a graph: incident → cause → service → the services it calls, and incident → fix. Recall searches incident symptoms with a local embedding model, then walks the graph to the cause and fix. No LLM key is needed, because the data is already structured.
- **SQLite** compares sets of symptoms. It is the default when Cognee is not installed, and the baseline to beat.

Recall returns suspects and the checks that settled them. It never returns a verdict, because two causes can share a symptom.

## The interface

The server pushes the full state on every change and once a second. The scene is a function of that state (`web/src/scene-state.ts`): each point of light is a checkout from the last second, the drone sits on the service being checked, a star is a remembered cause. Without WebGL the panels still tell the whole story.
