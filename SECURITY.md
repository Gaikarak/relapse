# Security policy

Please report vulnerabilities privately through GitHub: **Security -> Report a vulnerability** on this repository. Do not open a public issue for them.

How Relapse limits what an agent can do:

- The model is offered read-only checks and one way to finish: submitting a diagnosis. It has no tool that changes anything.
- A fix comes from a fixed list of six, is validated against the shop, and runs only after an explicit `approved: true` from a person.
- Log lines and settings are treated as data. The bank key is hidden from every check.
- `LLM_API_KEY` is read from the environment. Set a spending limit on it, and set `RELAPSE_DAILY_LIMIT` before exposing the app publicly. The API has no login, so anyone who can reach it can approve fixes in the demo shop.
