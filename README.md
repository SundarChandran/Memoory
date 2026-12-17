# bill-doc-assistant

[![CI](https://github.com/SundarChandran/Memoory/actions/workflows/ci.yml/badge.svg)](https://github.com/SundarChandran/Memoory/actions/workflows/ci.yml)

Household product lifecycle tracker. Upload your bills and warranty cards. The app tracks warranty, guarantee and safe-usage lifespan, reminds you before anything expires, and answers questions from your documents (RAG).

**Stack:** React · FastAPI · Postgres + pgvector · SeaweedFS (S3) · Tesseract · Claude Haiku 5.5 / Ollama · YAML workflows · MCP · A2A · k3s · GitHub Actions

## Repo layout
```
frontend/          React + Vite UI
backend/           FastAPI: API, extraction, RAG, MCP server (app/mcp_server.py), A2A agents (app/agents/)
worker/            YAML workflow engine + notifications
deploy/            k3s: Kubernetes manifests (k8s/), cluster setup, scripts
.github/workflows/ CI/CD
docs/              Architecture and decisions
```

See [docs/decisions.md](docs/decisions.md) for the architecture decisions and [docs/architecture](docs/architecture/README.md) for the diagrams.

## Run locally

Prerequisite: [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
cp .env.example .env          # local settings (never commit .env)
docker compose up --build     # Postgres + pgvector, SeaweedFS, FastAPI, React
```

| What | URL |
|---|---|
| **App (React)** | http://localhost:5173 |
| API docs (Swagger) | http://localhost:8000/docs |
| Health check | http://localhost:8000/health/ready |
| Storage admin UI (SeaweedFS) | http://localhost:23646 |
| S3 API | http://localhost:8333 (keys from `.env`) |

The backend applies database migrations automatically on start.

**Google login:** create a Web OAuth client in Google Cloud Console (Google Auth Platform → Clients), add `http://localhost:5173` as an authorized JavaScript origin, and put the Client ID in `.env` as `GOOGLE_CLIENT_ID`. Set `JWT_SECRET` to a long random string.

**Bill reading (LLM):** create an API key in the [Claude Console](https://platform.claude.com) (Settings → API keys) and put it in `.env` as `ANTHROPIC_API_KEY`. Without it, uploads still work but you fill in the details yourself.

**Fallback LLM (optional):** `docker compose --profile ollama up` also starts Ollama (downloads a ~2 GB model once). Set `OLLAMA_URL=http://ollama:11434` in `.env`, and when Claude fails (or there's no API key), bills are read and questions answered by the local model instead.

### Use Memoory from Claude (MCP)
Memoory is also an MCP server, so an AI assistant can look up your purchases, covers and reminders, and ask questions about your bills. Every tool is read-only.

1. In the app, click **Connect AI**, name the token (e.g. "Claude Code") and **Create token**. Copy it; it's shown only once.
2. Add the server. The panel shows both snippets with your token filled in:
   - **Claude Code:**
     ```
     claude mcp add --transport http memoory https://memoory.duckdns.org/api/mcp \
       --header "Authorization: Bearer mem_..."
     ```
   - **Claude Desktop:** add the `mcpServers` JSON from the panel to `claude_desktop_config.json` (it uses `npx mcp-remote` to reach the server; needs Node.js), then restart Claude Desktop.
3. Ask, e.g. *"What warranties end in the next 60 days?"* or *"Is my washing machine motor covered?"*

Tools: `search_products` (every word must appear in the product or its covers, so "car insurance" works), `get_product`, `upcoming_expiries`, `list_reminders`, `ask_my_bills`. Revoke a token in the same panel and that app loses access at once. Locally the server is `http://localhost:8000/mcp`. To try it without an AI app: `npx @modelcontextprotocol/inspector`, transport "Streamable HTTP", that URL, and an `Authorization: Bearer mem_...` header.

### A2A agents
Two agents that other agents (or you) can talk to over the A2A protocol, with the same tokens as MCP:
- **Coverage Advisor**: `https://memoory.duckdns.org/api/a2a/advisor`. "Is my fridge compressor still covered?" Send it a bill and it hands the reading to the Bill Reader agent (agent-to-agent), then says what cover comes with the purchase.
- **Bill Reader**: `https://memoory.duckdns.org/api/a2a/bill-reader`. Reads a bill and returns its details; saves nothing.

Each agent's card (skills, input types, auth) is at `<agent URL>/.well-known/agent-card.json`. To try them (inside `backend/`, with a token from **Connect AI**):
```
python -m app.agents.cli --token mem_... "When does my car insurance end?"
python -m app.agents.cli --token mem_... --file bill.pdf "What cover do I get?"
```

### API so far

| Method | Path | What |
|---|---|---|
| POST | `/auth/google` | Log in with a Google ID token, sets the session cookie |
| POST | `/auth/logout` | Clear the session cookie |
| GET | `/auth/me` | Current user |
| POST | `/products` | Create a product (end dates, status and flags are computed; duplicate check) |
| GET | `/products?status=active\|warranty_expired\|replaced` | Active / Archive / Replaced pages |
| GET | `/products/{id}` | One product |
| PATCH | `/products/{id}` | Update only the fields sent |
| POST | `/products/{id}/replace` | Mark as replaced |
| POST | `/products/{id}/covers` | Add a cover (warranty, guarantee, part, insurance, AMC); renewals keep history |
| DELETE | `/products/{id}/covers/{cover_id}` | Remove a cover |
| POST | `/documents` | Upload 1–5 files for one product (bill + guarantee slip, PDF/JPG/PNG, max 10 MB each): store, OCR, LLM extraction, questions for missing details |
| POST | `/documents/confirm` | Save the reviewed details as a product (duplicate check; `?allow_duplicate=true` after "Save anyway") |
| GET | `/documents/{id}` | One file's status and extracted details |
| GET | `/documents/{id}/file` | Open the original file |
| POST | `/products/{id}/documents` | Add documents found later; returns suggestions for missing fields |
| POST | `/ask` | Ask a question; answered from your documents with cited sources (RAG) |
| GET | `/notifications` | Bell list (unread first) |
| POST | `/notifications/{id}/read`, `/notifications/read-all`, `/notifications/{id}/dismiss` | Read / dismiss |
| GET / POST / DELETE | `/tokens`, `/tokens/{id}` | Personal access tokens for AI assistants (the token is returned only by POST) |
| POST | `/mcp` | MCP server (streamable HTTP); needs `Authorization: Bearer mem_...` |
| GET | `/a2a/{advisor,bill-reader}/.well-known/agent-card.json` | A2A Agent Cards (public) |
| POST | `/a2a/advisor`, `/a2a/bill-reader` | A2A JSON-RPC; needs `Authorization: Bearer mem_...` |

**Live reload:** `docker-compose.override.yml` mounts `backend/` and `frontend/` into their containers, so saving a file updates the API or the page by itself. No rebuild needed.
Rebuild only when you change `requirements.txt`, `package.json` or a `Dockerfile`:

```bash
docker compose up --build backend     # or: frontend
```

Useful commands:

```bash
docker compose exec backend python -m app.reindex      # make older documents searchable in Ask
docker compose restart worker                          # run the notification rules now (also runs daily 08:00 IST)
docker compose logs worker                             # what the last run did
docker compose exec backend python -m app.seed you@gmail.com            # add 10 sample products (synthetic bills)
docker compose exec backend python -m app.seed you@gmail.com --remove   # remove them again
docker compose logs -f backend                          # follow backend logs
docker compose exec backend alembic upgrade head        # run migrations manually
docker compose down                                     # stop everything (data is kept)
docker compose down -v                                  # stop and delete all local data
```

### Backend without Docker (faster for coding)

```bash
docker compose up -d db storage         # only the dependencies
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt     # also install Tesseract OCR: https://github.com/UB-Mannheim/tesseract/wiki (Windows)
cp ../.env.example .env
alembic upgrade head
uvicorn app.main:app --reload
pytest
```

### Frontend without Docker

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173 (reads VITE_GOOGLE_CLIENT_ID from frontend/.env)
npm test
```

## CI

`.github/workflows/ci.yml` runs on every pull request and every push to `main`:

| Job | What it checks |
|---|---|
| Backend | `ruff` lint, migrations up, models match migrations (`alembic check`), all tests against a real Postgres + pgvector (DB tests must run, never skip), migrations down and up again |
| Frontend | `npm ci`, tests, production build |
| Deploy files | `shellcheck` on the scripts, manifests render (`kubectl kustomize`) and pass the Kubernetes schemas (`kubeconform`), third-party images have arm64 builds, pinned SeaweedFS starts, backup/restore round trip against a real Postgres |
| Docker | both production images build and pass a smoke test (backend: imports, Tesseract, embedding model works offline; frontend: nginx serves the app, `config.js`, headers, rejects a bad setting) |

CI never calls the Anthropic API (tests mock the LLM; one job runs a real Ollama with a tiny model) and never downloads the embedding model in tests.

**Images:** after CI passes on `main`, `.github/workflows/publish.yml` pushes multi-arch (amd64 + arm64) images to GitHub Container Registry: `ghcr.io/sundarchandran/memoory-backend` and `memoory-frontend`, tagged with the commit SHA and `latest`. Each architecture is built natively on its own GitHub runner.

**Deploy:** after the images are published, `.github/workflows/deploy.yml` deploys that exact commit to the VM over SSH with a restricted deploy key, then checks `https://<domain>/api/health/ready`. Manual runs can redeploy or roll back to any commit on `main`. Setup: [deploy/README.md](deploy/README.md#automatic-deploys-github-actions).

**Production frontend image:** nginx (unprivileged, port 8080) serves the built app and forwards `/api/*` to the backend, so the browser talks to one origin (no CORS). Settings come from environment variables at container start (`BACKEND_URL`, `API_URL`, `GOOGLE_CLIENT_ID`), so one image fits every environment. `docker compose` keeps using the `dev` target (Vite with live reload).

**Block merging until CI is green:** GitHub → Settings → Branches → Add branch ruleset (or classic rule) for `main` → *Require status checks to pass* → select the four jobs → Save.

## Deploy

One Oracle Cloud Always Free ARM VM running k3s (single-node Kubernetes), HTTPS from Let's Encrypt. Step by step: [deploy/README.md](deploy/README.md).

## Status
🚧 Login, products with covers (warranty, guarantee, parts, insurance, AMC), bill upload (OCR + LLM, multiple documents, duplicate check) and Ask (RAG with citations) done. Daily worker + notifications (YAML rules) done. CI (GitHub Actions) done. Kubernetes manifests for k3s on Oracle Cloud done. Live at https://memoory.duckdns.org (k3s on Oracle Cloud), nightly database backups, automatic deploys from `main`. Ollama fallback LLM done. MCP server (read-only tools, personal access tokens) done. A2A agents (Coverage Advisor delegating to Bill Reader) done. Next: README polish.
