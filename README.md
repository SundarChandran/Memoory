<p align="center">
  <img src="docs/images/logo.svg" width="88" alt="Memoory logo: a brain">
</p>

<h1 align="center">Memoory</h1>

<p align="center"><b>Your purchases, always remembered.</b><br>
Upload a bill and Memoory reads it, tracks every warranty, guarantee, insurance and AMC,<br>
reminds you before any of them ends, and answers questions from your own documents.</p>

<p align="center">
  <a href="https://memoory.duckdns.org"><b>Live app</b></a> ·
  <a href="docs/architecture/README.md">Architecture</a> ·
  <a href="docs/decisions.md">Decisions</a> ·
  <a href="deploy/README.md">Deploy guide</a> ·
  <a href="docs/build-guide.html">Build guide</a>
</p>

<p align="center">
  <a href="https://github.com/SundarChandran/Memoory/actions/workflows/ci.yml"><img src="https://github.com/SundarChandran/Memoory/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/SundarChandran/Memoory/actions/workflows/deploy.yml"><img src="https://github.com/SundarChandran/Memoory/actions/workflows/deploy.yml/badge.svg" alt="Deploy"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
</p>

![Memoory home: greeting with what ends soon, Ask box, product cards with their covers](docs/images/home.webp)

## What it does

- **Reads bills for you.** Upload a PDF or photo of a bill or warranty card. OCR + Claude pull out the product, price, store, date and every cover; you review and save. Duplicate bills are caught.
- **Tracks every cover.** Warranty, guarantee, part warranties (e.g. a 10-year compressor), extended warranty, insurance and AMC, each with its own end date.
- **Reminds you in time.** A daily worker runs YAML rules ("30 days before a cover ends") and fills the notification bell.
- **Answers from your own documents.** "Is my fridge compressor still covered?" gets an answer with citations to the exact bill (hybrid RAG).
- **Works from Claude.** Memoory is an MCP server, so Claude Code or Claude Desktop can look up your purchases. Read-only, with revocable tokens.
- **Has its own AI agents.** A Coverage Advisor agent plans its own steps: it searches your bills, checks what ends soon, and hands a new bill to a Bill Reader agent over the A2A protocol.
- **Keeps working when Claude doesn't.** If the Claude API fails, a small open model (Ollama) on the same server takes over.

<table>
  <tr>
    <td width="62%"><img src="docs/images/ask.webp" alt="Ask: an answer about the fridge compressor with citations S1 and S2"></td>
    <td rowspan="2" width="38%"><img src="docs/images/phone.webp" alt="The app on a phone"></td>
  </tr>
  <tr>
    <td><img src="docs/images/connect-ai.webp" alt="Connect AI: a token and ready-to-copy setup for Claude Code and Claude Desktop"></td>
  </tr>
</table>

<sub>Screenshots use sample data; the token shown is not real.</sub>

## How it works

```mermaid
flowchart LR
    User([You]) -->|HTTPS| Web["React app<br/>(nginx)"]
    Claude(["Claude Code /<br/>Claude Desktop"]) -->|MCP + token| API
    Agent(["Other AI agents"]) -->|A2A + token| API
    Web -->|/api| API["FastAPI"]
    API --> OCR["Tesseract OCR"]
    API --> LLM["Claude Haiku<br/>→ Ollama fallback"]
    API --> Embed["Embeddings<br/>bge-small (local)"]
    API --> PG[("Postgres<br/>+ pgvector")]
    API --> S3[("SeaweedFS<br/>bill files")]
    Worker["Daily worker<br/>YAML rules"] --> PG
```

| Part | How |
|---|---|
| **Reading a bill** | Text from the PDF (or Tesseract OCR for scans and photos) → Claude Haiku with a **forced tool call**, so the answer is always JSON in a fixed shape → **Pydantic validation** → a review form. The LLM suggests; nothing is saved until you confirm. |
| **Ask (RAG)** | Each document is chunked and embedded locally (`bge-small`, 384 dims). A question runs **vector search and Postgres full-text search**, merged with **reciprocal rank fusion**; Claude answers only from those sources and cites them `[S1]`. Every query is filtered by user. |
| **LLM fallback** | Claude first; on any failure the same prompt and JSON schema go to **Ollama** (`qwen2.5:3b` on the VM's CPU) with constrained decoding, then through the same validation. |
| **Reminders** | A Kubernetes CronJob runs YAML rules daily. A dedupe key + `ON CONFLICT DO NOTHING` means a rule never notifies twice. |
| **A2A agents** | Two agents with Agent Cards. The **Coverage Advisor** is agentic: Claude gets three read-only tools (read the attached bill, search my bills, covers ending soon) and decides which to call, up to 5 rounds. Reading a bill means calling the **Bill Reader** agent over A2A with the user's own token. If Claude is down, it falls back to fixed routing. |
| **MCP server** | Inside the backend at `/api/mcp` (official MCP SDK, streamable HTTP). Five read-only tools. Personal access tokens: shown once, only a SHA-256 hash stored, revocable. |

More in [docs/architecture](docs/architecture/README.md) (diagrams per flow) and [docs/decisions.md](docs/decisions.md) (every choice and why). The whole journey, PR by PR, with setup steps, problems and fixes, commands and interview answers, is in [docs/build-guide.html](docs/build-guide.html) (download it and open it in a browser).

## Tech stack

| Layer | Choice |
|---|---|
| Frontend | React 19 + Vite, plain CSS (sky-blue theme, works on phones) |
| Backend | FastAPI, SQLAlchemy 2, Alembic, Pydantic |
| Data | PostgreSQL 16 + pgvector, SeaweedFS (S3 API) for files |
| AI | Claude Haiku (Anthropic API), Ollama fallback, fastembed `bge-small-en-v1.5`, Tesseract OCR |
| Integration | MCP server (official Python SDK), A2A agents (official `a2a-sdk`) |
| Auth | Google sign-in → our own JWT in an httpOnly cookie; personal access tokens for MCP |
| Infra | k3s (single-node Kubernetes) on an Oracle Cloud Always Free ARM VM, Traefik, cert-manager + Let's Encrypt |
| CI/CD | GitHub Actions: tests on every PR, multi-arch images to GHCR, automatic deploy over SSH |

**Running cost:** ₹0 for hosting (Oracle Always Free, DuckDNS, Let's Encrypt). Only Claude API calls cost money, a little per bill or question.

## Engineering notes

- **Tests:** 155 backend tests against a real Postgres + pgvector (including MCP tests with the official MCP client, and A2A tests with the official A2A client and a scripted fake Claude for the agent loop) and 37 frontend tests. CI fails if database tests skip.
- **Security:** non-root containers, Kubernetes NetworkPolicies (deny by default; only the app's own pods reach the database and storage), secrets only in Kubernetes Secrets, the session token never visible to JavaScript, MCP tools read-only because AI assistants can be prompt-injected.
- **Operations:** nightly `pg_dump` with a restore check, migrations on every deploy before the new pods start, `/health/ready` checked after each deploy, roll back by redeploying any commit.
- **AI cost control:** the LLM is called once per bill and once per question; tests never call the API.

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

<details>
<summary><b>API endpoints</b></summary>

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

</details>

## Use it from Claude (MCP)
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

## Talk to its agents (A2A)
Memoory runs two agents that other AI agents (or you) can call over the [A2A protocol](https://a2a-protocol.org), with the same tokens as MCP:

- **Coverage Advisor** `https://memoory.duckdns.org/api/a2a/advisor`: "Is my fridge compressor still covered?", "Do I need the extended warranty on this?" (with a bill attached). Claude decides which tools to use; reading a bill is handed to the Bill Reader agent. The reply's JSON lists the steps it took.
- **Bill Reader** `https://memoory.duckdns.org/api/a2a/bill-reader`: reads a bill and returns its details. Saves nothing.

Each agent describes itself in its Agent Card at `<agent URL>/.well-known/agent-card.json`. To try them (inside `backend/`, with a token from **Connect AI**):
```
python -m app.agents.cli --token mem_... "What ends in the next 60 days?"
python -m app.agents.cli --token mem_... --file bill.pdf "Do I already own something like this?"
```
No Python on your machine? Run the same CLI in Docker from `backend/` (PowerShell shown; use `$(pwd)` on macOS/Linux):
```
docker run --rm -v "${PWD}:/app" -w /app python:3.13-slim sh -c "pip install -q 'a2a-sdk[http-server]==1.4.*' httpx && python -m app.agents.cli --token mem_... --file bill.pdf 'Do I already own something like this?'"
```

**What a real run looks like** (live app, sample bill). Claude chose both steps itself:
```json
{
  "answer": "Yes, this exact coffee maker, the Preethi Cafe Zest CM 210, is already in your saved records ... warranty ending 24 Nov 2028 [S18]. ... the record matches this bill's invoice number, so it may already be stored.",
  "mode": "agent",
  "steps": [
    {"tool": "read_attached_bill", "agent": "Memoory Bill Reader"},
    {"tool": "search_my_bills", "query": "coffee maker drip coffee machine Preethi"}
  ],
  "bill": {"fields": {"name": "Preethi Cafe Zest Drip Coffee Maker ...", "purchase_date": "2026-11-24", "...": "..."}},
  "sources": [{"id": "S18", "product_name": "Preethi Cafe Zest Drip Coffee Maker ..."}]
}
```
Asked "What ends in the next 60 days?" with no bill, it skips the Bill Reader and calls only `covers_ending_soon`.

## CI/CD

`.github/workflows/ci.yml` runs on every pull request and every push to `main`:

| Job | What it checks |
|---|---|
| Backend | `ruff` lint, migrations up, models match migrations (`alembic check`), all tests against a real Postgres + pgvector (DB tests must run, never skip), migrations down and up again |
| Frontend | `npm ci`, tests, production build |
| Deploy files | `shellcheck` on the scripts, manifests render (`kubectl kustomize`) and pass the Kubernetes schemas (`kubeconform`), third-party images have arm64 builds, pinned SeaweedFS starts, backup/restore round trip against a real Postgres |
| Ollama fallback | a real Ollama (same pinned version as production) with a tiny model accepts our JSON schemas |
| Docker (×2) | both production images build and pass a smoke test (backend: imports, Tesseract, embedding model works offline; frontend: nginx serves the app, `config.js`, headers, rejects a bad setting) |

CI never calls the Anthropic API (tests mock the LLM; one job runs a real Ollama with a tiny model) and never downloads the embedding model in tests.

**Images:** after CI passes on `main`, `.github/workflows/publish.yml` pushes multi-arch (amd64 + arm64) images to GitHub Container Registry: `ghcr.io/sundarchandran/memoory-backend` and `memoory-frontend`, tagged with the commit SHA and `latest`. Each architecture is built natively on its own GitHub runner.

**Deploy:** after the images are published, `.github/workflows/deploy.yml` deploys that exact commit to the VM over SSH with a restricted deploy key, then checks `https://<domain>/api/health/ready`. Manual runs can redeploy or roll back to any commit on `main`. Setup: [deploy/README.md](deploy/README.md#automatic-deploys-github-actions).

**Production frontend image:** nginx (unprivileged, port 8080) serves the built app and forwards `/api/*` to the backend, so the browser talks to one origin (no CORS). Settings come from environment variables at container start (`BACKEND_URL`, `API_URL`, `GOOGLE_CLIENT_ID`), so one image fits every environment. `docker compose` keeps using the `dev` target (Vite with live reload).

**Block merging until CI is green:** GitHub → Settings → Branches → Add branch ruleset (or classic rule) for `main` → *Require status checks to pass* → select the six jobs → Save.

## Deploy

One Oracle Cloud Always Free ARM VM (4 cores, 24 GB) running k3s, HTTPS from Let's Encrypt, a DuckDNS domain. Step by step from an empty Oracle account: [deploy/README.md](deploy/README.md).

## Repo layout

```
frontend/          React + Vite app, nginx config for production
backend/           FastAPI: API, OCR + LLM extraction, RAG, MCP server, A2A agents (app/agents/), daily worker
deploy/            k3s: Kubernetes manifests (k8s/), cluster setup, scripts, backups
.github/workflows/ CI, image publishing, deploy
docs/              Architecture diagrams, decisions, screenshots
```

## Roadmap

- [x] Bills → products with covers, review before saving, duplicate check
- [x] Ask with citations (hybrid RAG)
- [x] Daily reminders from YAML rules
- [x] Live on Kubernetes with CI/CD, backups and automatic deploys
- [x] Ollama fallback, mobile layout, theme
- [x] MCP server for Claude
- [x] A2A agents: an agentic Coverage Advisor that delegates bill reading to a Bill Reader
- [ ] OAuth for MCP, so ChatGPT and claude.ai connectors can use it too
- [ ] Rate limits per token, off-site backups (including bill files)

## License

[MIT](LICENSE) © 2026 Sundaresan J
