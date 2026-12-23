# 1. Break a real system instead of describing one

**Context.** An agent that reads canned logs can only be graded on canned answers.

**Decision.** Run four real services and damage them for real. Because the cause is planted, every diagnosis can be marked right or wrong, and every fix can be checked by placing orders.

**Consequences.** Tests take seconds instead of milliseconds, so they run in shards. The shop is small enough to run on a laptop without Docker or a cloud account.
