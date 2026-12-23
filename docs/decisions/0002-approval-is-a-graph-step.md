# 2. Approval is a step in the graph

**Context.** An instruction in a prompt such as "ask before you act" can be ignored or talked around.

**Decision.** The model has no tool that changes anything. A fix is data. The graph stops at `approve` with LangGraph's `interrupt`, and only the control room can resume it, with a person's answer.

**Consequences.** A rejection is useful: its reason becomes evidence and the investigation continues. A second fix needs a second approval.
