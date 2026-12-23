# 3. Memory suggests checks, not answers

**Context.** Two failures can look identical from outside. A memory that answers "last time it was the bank" will be wrong when it is the timeout.

**Decision.** Store the checks that proved each cause. On recall, the agent runs those first and must cite fresh evidence from this incident. Only incidents where the shop recovered are stored.

**Recall threshold.** With `bge-small-en-v1.5`, matching symptoms scored 0.95 or higher and different ones 0.86 or lower across eight symptom profiles. The cut-off is 0.88 similarity. A new kind of symptom text means measuring again.

**Verification.** Restarting a service hides a slot leak for a while. Verification places 40 orders so the leak returns before the incident is called solved. Otherwise a false cure would be remembered.
