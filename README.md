<div align="center">

# Relapse

**An on-call agent that finds what broke, asks before it fixes anything, and solves it faster the next time.**

![A past incident lights up and points the agent to the right check](docs/images/remembers.jpg)

</div>

Relapse runs a small live shop and lets you break it. An agent sees only what customers see, runs read-only checks until it can prove a cause, and proposes one fix. You approve it. The shop recovers, and the agent remembers. Break it the same way again and it goes straight to the check that settled it.

The failures are real: a dropped index, a killed process, a lock that is actually held. The causes are planted, so every answer can be marked right or wrong.

## Run it

```bash
git clone https://github.com/Gaikarak/relapse && cd relapse
docker compose up            # then open http://localhost:8000
```

Without Docker (Python 3.11+, Node 22+):

```bash
pip install -e ".[cognee]"   # leave out [cognee] for a lighter install with SQLite memory
npm --prefix web ci && npm --prefix web run build
python -m relapse up
```

It runs without any key, using a scripted runbook. To connect a model, copy `.env.example` to `.env` and set `LLM_API_KEY` and `LLM_MODEL`. Any OpenAI-compatible provider with tool calling works.

## What to try

1. Choose **Payments time out**. Watch the agent rule things out, then approve its fix.
2. Choose **Break it the same way again**. It recognises the symptom and tests that cause first.
3. Choose **Try the lookalike**. Same symptom, different cause. This is where a careless memory gets it wrong.
4. Reject a fix and say why. Your reason becomes evidence.

| It waits for you | It gets faster |
|---|---|
| ![The agent asks for approval](docs/images/approval.jpg) | ![Twelve checks the first time, two the second](docs/images/solved.jpg) |

## How it works

```mermaid
flowchart LR
  recall[Recall<br/>similar incidents] --> investigate[Investigate<br/>one read-only check at a time]
  investigate --> ask{Ask<br/>a person}
  ask -->|yes| repair[Repair] --> verify[Verify<br/>40 test orders]
  ask -->|no, and why| investigate
  verify -->|recovered| remember[(Remember)]
  verify -->|still broken| investigate
  remember -.-> recall
```

- **The model cannot change anything.** It has seven read-only checks and one way to finish. Fixes come from a fixed list of six and run only after a person says yes.
- **A diagnosis needs proof.** It must cite checks that ran in this incident, or it is sent back.
- **Memory suggests, evidence decides.** Recall returns suspects and the checks that settled them. Only incidents where the shop really recovered are stored.
- **False cures are caught.** A restart hides a leak for a while, so verification places enough orders to bring it back.

Memory is a [Cognee](https://github.com/topoteretes/cognee) knowledge graph that links incidents to causes, fixes and services. It runs locally with no key. The workflow is [LangGraph](https://github.com/langchain-ai/langgraph), checkpointed at every step.

Read more: [architecture](docs/architecture.md), and why it [breaks a real system](docs/decisions/0001-real-failures.md), makes [approval a graph step](docs/decisions/0002-approval-is-a-graph-step.md) and lets [memory suggest checks, not answers](docs/decisions/0003-memory.md).

## Does memory help, or mislead?

Each trial breaks the shop, lets the agent learn, then breaks it again: the same way, or with a lookalike that has the same symptom and a different cause.

| Second incident | Memory | Trials | Right cause | Right fix | Checks needed |
|---|---|---|---|---|---|
| Same failure | off | 12 | 100% | 100% | 8.8 |
| Same failure | **on** | 12 | 100% | 100% | **1.9** |
| Lookalike | off | 10 | 100% | 100% | 8.8 |
| Lookalike | **on** | 10 | 100% | 100% | **5.8** |

These rows come from the scripted runbook with Cognee memory. They show that the shop, the grading and the memory work, and they are the baseline a language model has to beat. Raw results: [`results/scripted.json`](results/scripted.json).

```bash
python -m relapse bench --memory cognee    # about 4 minutes
```

## Tests

```bash
pip install -e ".[dev]"
python -m pytest -m "not shop and not cognee"    # workflow rules, seconds
python -m pytest tests/test_shop.py --shard 1/3  # breaks and heals the real shop
npm --prefix web test
```

Every planted failure is tested for real: the shop is healthy, breaks, stays broken under its lookalike's fix, and heals under its own.

---

<div align="center">
<a href="https://github.com/Gaikarak"><img src="docs/images/signature.svg" alt="Designed and developed by Ak" width="260"></a>
</div>
