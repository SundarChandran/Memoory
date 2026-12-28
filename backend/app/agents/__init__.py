"""A2A (Agent2Agent) agents served by the backend.

- Bill Reader (`/a2a/bill-reader`): reads a bill and returns its details.
- Coverage Advisor (`/a2a/advisor`): answers "am I covered?" from the user's
  products and bills; when it's sent a bill, it delegates the reading to the
  Bill Reader over A2A (agent-to-agent).

Each agent publishes an Agent Card at `<path>/.well-known/agent-card.json`
(public: it's how other agents discover what it can do) and takes JSON-RPC
requests at `<path>` (needs a personal access token, like MCP).
"""
