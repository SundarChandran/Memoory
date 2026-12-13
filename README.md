# bill-doc-assistant

Household product lifecycle tracker. Upload your bills and warranty cards. The app tracks warranty, guarantee and safe-usage lifespan, reminds you before anything expires, and answers questions from your documents (RAG).

**Stack:** React · FastAPI · Postgres + pgvector · SeaweedFS (S3) · Tesseract · Claude Haiku 5.5 / Ollama · YAML workflows · MCP · A2A · k3s · GitHub Actions

## Repo layout
```
frontend/          React + Vite UI
backend/           FastAPI: API, extraction, RAG, agents
worker/            YAML workflow engine + notifications
mcp-server/        MCP tools
deploy/            Dockerfiles, Helm charts, k3s manifests
.github/workflows/ CI/CD
docs/              Architecture and decisions
```

See [docs/decisions.md](docs/decisions.md) for the architecture decisions and [docs/architecture](docs/architecture/README.md) for the diagrams.

## Run locally

Prerequisite: [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
cp .env.example .env          # local settings (never commit .env)
docker compose up --build     # Postgres + pgvector, SeaweedFS, FastAPI
```

| What | URL |
|---|---|
| API docs (Swagger) | http://localhost:8000/docs |
| Health check | http://localhost:8000/health/ready |
| Storage admin UI (SeaweedFS) | http://localhost:23646 |
| S3 API | http://localhost:8333 (keys from `.env`) |

The backend applies database migrations automatically on start.

**Google login:** create a Web OAuth client in Google Cloud Console (Google Auth Platform → Clients), add `http://localhost:5173` as an authorized JavaScript origin, and put the Client ID in `.env` as `GOOGLE_CLIENT_ID`. Set `JWT_SECRET` to a long random string.

### API so far

| Method | Path | What |
|---|---|---|
| POST | `/auth/google` | Log in with a Google ID token, sets the session cookie |
| POST | `/auth/logout` | Clear the session cookie |
| GET | `/auth/me` | Current user |
| POST | `/products` | Create a product (end dates, status and flags are computed) |
| GET | `/products?status=active\|warranty_expired\|replaced` | Active / Archive / Replaced pages |
| GET | `/products/{id}` | One product |
| PATCH | `/products/{id}` | Update only the fields sent |
| POST | `/products/{id}/replace` | Mark as replaced |

**Live reload:** `docker-compose.override.yml` mounts `backend/` into the container, so saving a Python file restarts the API by itself. No rebuild needed.
Rebuild only when you change `requirements.txt` or the `Dockerfile`:

```bash
docker compose up --build backend
```

Useful commands:

```bash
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
pip install -r requirements-dev.txt
cp ../.env.example .env
alembic upgrade head
uvicorn app.main:app --reload
pytest
```

## Status
🚧 Backend: login and Products API done. Next: upload + OCR + extraction.
