# Architecture Decisions

Owner/Architect: Sundar · Last updated: 2026-12-16

## 1. Product

**Household Product Lifecycle Tracker.** Users upload bills and warranty documents. The app tracks each product's warranty, guarantee and safe-usage lifespan, warns before expiry, flags products that are past their safe lifespan, and answers questions from the stored documents.

Out of scope: EMI or payment tracking, and bill payments (CRED already does this).

## 2. Tech stack

| Layer | Choice |
|---|---|
| Frontend | React (Vite) |
| Backend | Python FastAPI |
| Database | Postgres + pgvector |
| File storage | S3-compatible API via boto3. Locally: SeaweedFS (`weed mini`). See note below. |
| OCR | Tesseract |
| Embeddings | Local free model (bge-small) |
| Reasoning LLM | Claude Haiku 5.5 (primary), Ollama (fallback) |
| Auth | Google Sign-In ID token, verified by the backend, which then issues its own session JWT in an httpOnly cookie. One profile per Google account. See note below. |
| Workflow DSL | YAML rules run by a background worker |
| CI/CD | GitHub Actions (public repo, free runners) |
| Hosting | k3s on Oracle Cloud Always Free |
| Integration | MCP server + A2A agents |

### Note: login flow (2026-12-13)
1. React shows the "Sign in with Google" button and receives an **ID token**.
2. `POST /auth/google` verifies the token with Google's public keys (signature, audience = our client ID, expiry, verified email).
3. The backend upserts the user by Google `sub` (stable id, not email) and sets a session JWT cookie: `httpOnly` (JS can't read it), `SameSite=Lax` (CSRF protection), `Secure` in production.
4. Every API route reads the cookie via the `current_user` dependency and filters by `user_id`. Another user's product returns 404, not 403.

Why not the full OAuth redirect flow: we only need identity, not access to Google APIs, so no client secret and no redirect URIs are needed.

### Note: product rules (2026-12-13)
- `warranty_end_date` / `guarantee_end_date` = purchase date + years (1.5 years = 18 months).
- Status: `active` while warranty **or** guarantee is still valid; `warranty_expired` once both have ended; unknown dates stay `active`. `replaced` is set only by the user and is never undone automatically.
- `lifespan_exceeded` = purchase date + lifespan years is in the past. Independent of status.
- `missing_fields` = which of `purchase_date`, `store`, `cost`, `warranty_years` are empty.
- A lifespan entered by the user sets `lifespan_source = user` and wins over the LLM estimate.
- Rules live in `backend/app/products.py`; they run on every create/update, and the worker will run them daily.

### Note: frontend (2026-12-15)
- React + Vite, plain CSS, no UI library and no router yet (one screen with tabs). Add React Router when a second page exists.
- Google button via `@react-oauth/google` (thin wrapper over Google Identity Services).
- All API calls go through `frontend/src/api.js` with `credentials: "include"`, so the browser sends the httpOnly cookie. Ports 5173 and 8000 on `localhost` are the same *site*, so `SameSite=Lax` still allows it.
- Tests: Vitest + Testing Library with `fetch` and the Google button mocked; no network needed.
- Dev image runs the Vite dev server; the production image (static build on nginx) comes with deployment.

### Note: bill upload and extraction (2026-12-16)
- `POST /documents` takes 1–5 files for **one product** (bill + warranty card / guarantee slip). Each file is checked (PDF/JPG/PNG by its first bytes, max 10 MB; one bad file rejects the whole upload), stored in S3 under `<user id>/<document id>/<name>`, OCR'd on its own, then all texts go to **one** LLM call, which also labels each file (bill, guarantee_card, ...). An unreadable file doesn't block the others. It runs inside the request for now (about 3–5 s); the YAML worker takes it over later.
- OCR (`app/ocr.py`): a PDF's text layer is read directly; scanned PDFs (first 3 pages) and photos go through Tesseract.
- LLM Gateway (`app/llm.py`): Claude Haiku with a forced tool call (`save_bill_details`), so the answer is always JSON. The bill text is wrapped in `<bill_text>` and the prompt says it is data, not instructions (prompt-injection guard).
- Every LLM value is validated with the same Pydantic rules as user input. A bad value is dropped, not saved, and becomes a question.
- The backend decides *which* fields are missing; the LLM only writes the question text (with a default if its text is unusable).
- Cover rule: Indian products have a warranty, a guarantee, or both. Cover counts as missing only when **both** are empty, so a guarantee-only bill gets no warranty question. 0 years is a valid answer ("no cover").
- Questions appear on the review form for now. The chat-style fill-in (section 5, step 4) comes with the Extractor agent.
- Nothing becomes a product until the user presses Save (`POST /documents/{id}/confirm`). A failed read still lets the user fill the form by hand.
- The bill text is never logged.
- Documents found later: `POST /products/{id}/documents` links the files at once; values the product doesn't have yet come back as suggestions, applied only when the user presses Apply. Existing values are never overwritten.
- Originals are served through the API (`GET /documents/{id}/file`), not public S3 links, so the ownership check always applies.

### Note: Ask (RAG) (2026-12-16)
- **Embeddings:** `BAAI/bge-small-en-v1.5` (384 dims) run locally with fastembed (ONNX, CPU, no PyTorch). Free, private, ~67 MB, baked into the Docker image. Queries get BGE's "Represent this sentence…" prefix; documents don't.
- **Indexing:** when a product is saved, a document is added, or a product is renamed. OCR text → chunks of whole lines (≤ 800 chars, 1-line overlap) → each chunk gets a header naming the product and document type (so a guarantee slip that never says "washing machine" is still found) → `document_chunks`. Indexing never blocks a save; `python -m app.reindex` catches up.
- **Search:** hybrid. Vector (pgvector cosine) + keyword (Postgres full-text, GIN index, catches exact things like invoice numbers), merged with Reciprocal Rank Fusion (k = 60). Always filtered by `user_id`. Without the model it falls back to keywords only.
- **Context:** top 6 chunks + product facts with calculated end dates. With ≤ 20 products all facts are sent (answers "what expires this month?"); otherwise only matched products.
- **Answer:** Haiku via a forced tool call (`give_answer`: answer, found, source_ids). Sources and the question are wrapped in tags and treated as data. Only from sources; otherwise "not in your documents". Citations to sources we didn't send (e.g. `[S99]`) are removed.
- No documents → no LLM call (saves cost).

### Note: covers (2026-12-16)
- Why: a product can have more than one cover (1-year warranty + 10-year compressor), and some covers renew every year (car insurance, AMC). Two fixed columns couldn't hold that.
- End date: `years` from the start (default: purchase date), recomputed if the purchase date changes; or an exact `end_date` (policies). The API takes one of the two, not both.
- Status: Active while **any** cover runs. So an AC with an ended warranty but a running compressor cover stays Active; a car stays Active while insured.
- The card badge warns about the cover that ends soonest (≤ 30 days), e.g. "Car insurance ends in 8 days". The green tick = any running guarantee.
- The LLM also returns extra covers from documents (parts, insurance with policy dates). Each is validated on its own; bad ones are dropped. A document added later suggests covers the product doesn't have yet.
- Migration 0004 moved existing warranty/guarantee values into `covers` (tested both ways with data).

### Note: exact vector search (2026-12-16)
- Found while testing covers: the HNSW index searches all users' vectors and applies `user_id` afterwards, so a user's own chunks could be missed, depending on the planner and dead rows.
- Fix (migration 0005): no approximate index. Vector search reads only the user's chunks (`user_id` index) and sorts them exactly. Fast at household scale (hundreds of chunks per user).
- A test fails if an HNSW/IVFFlat index is added back. At much larger scale: pgvector ≥ 0.8 iterative scans or per-user partitioning.

### Note: Ollama fallback (2026-12-16)
- **When:** every LLM call tries Claude first. If Claude fails (no API key, API down, rate limit, timeout, no structured answer) and `OLLAMA_URL` is set, the same request goes to Ollama. Claude working = Ollama never called.
- **Model:** `qwen2.5:3b` (~2 GB) on the VM's CPU (4 ARM cores, 24 GB RAM, no GPU). Small enough to answer a bill in 1–2 minutes, good at JSON. A bigger model would be better but too slow on CPU. Changeable in `config.yaml`.
- **Structured output without tool calling:** small models are unreliable at calling a tool, so Ollama gets the tool's JSON schema in `format` (constrained decoding: it can only produce tokens that fit the schema). Same schema, same prompt, same Pydantic validation as Claude: the rest of the app doesn't know which model answered.
- **Timeouts:** Ollama 180 s; nginx `/api` read timeout raised from 120 s to 300 s so a slow fallback isn't cut off.
- **Kubernetes:** a StatefulSet with the model on its own disk (downloaded once), non-root, only the backend may connect. The deploy doesn't wait for it: the app works without it.
- **Tests:** unit tests mock the HTTP call. A separate CI job runs a real Ollama (same pinned version) with a tiny model and checks both schemas are accepted and the replies validate.
- Trade-off: answers from the fallback are less accurate. Bill fields are always shown to the user for review before saving, and Ask answers keep their citations, so a weaker answer is visible, not silent.

### Note: production images (2026-12-16)
- **Frontend:** one Dockerfile, three stages: `dev` (Vite, used by Compose), `build`, `prod` (nginx-unprivileged, non-root, port 8080). nginx serves the static files and proxies `/api/` to the backend: same origin, so the session cookie needs no CORS.
- **Runtime config:** `/config.js` is written at container start from env vars (validated: only safe characters, since it becomes JavaScript). One image works for every environment; no rebuild to change the Google client id or the backend address.
- Caching: hashed `/assets/*` for a year, `index.html` no-cache, `config.js` no-store. Security headers are in a snippet included in every location (an `add_header` inside a location replaces the server-level ones).
- nginx looks the backend up **per request** (`resolver` + a variable in `proxy_pass`), not once at startup. Found by the CI smoke test: with a fixed `proxy_pass http://backend:8000`, nginx refuses to start if `backend` doesn't resolve yet, which in Kubernetes means a crash loop. Now it starts, and `/api` answers 502 until the backend is up. nginx's resolver ignores resolv.conf `search` domains, so Kubernetes needs the full service name.
- **Backend:** uvicorn `--proxy-headers`, so the real client and `https` come through from nginx/ingress.
- **Publishing:** after green CI on `main`, images are built natively for amd64 and arm64 (GitHub's free ARM runner, no QEMU emulation), pushed to ghcr.io with the built-in token, then merged into one multi-arch tag (`:<sha>` and `:latest`). Deployments use the SHA tag, so a rollback is "deploy the previous SHA".
- CI smoke-tests both production images, including the embedding model with Hugging Face offline (proves it's baked in).

### Note: duplicate check (2026-12-16)
- Runs on every save (upload confirm and manual add). Only products with the **same purchase date** are compared; without a date nothing is flagged.
- Same item = brands don't conflict, and model numbers match (if both known) or names are very similar (normalized, ≥ 0.8 similarity or one contains the other).
- Same item + same invoice number → **duplicate entry, blocked** (409 `duplicate`, no override).
- Same item, invoice different or unknown → **possible duplicate** (409 `possible_duplicate`); saved only after the user chooses "Save anyway" (`?allow_duplicate=true`).
- A matching invoice number alone isn't a duplicate: one invoice can list several products.

### Note: why SeaweedFS instead of MinIO (2026-12-13)
MinIO removed its free images from Docker Hub and quay.io in 2026, so `minio/minio` can no longer be pulled.
We replaced it with **SeaweedFS** (Apache 2.0, actively maintained, one container).
The backend talks plain **S3 API through boto3**, so the storage provider can change (e.g. a cloud object store in production) with config only, no code changes.

## 3. Data model

**Product → Documents (one-to-many).** A product can have a bill, a warranty card, an extended warranty and service reports.

**Product → Covers (one-to-many).** Every cover lives in the `covers` table: kind (warranty, guarantee, extended_warranty, part, insurance, amc), optional name ("Compressor"), provider, policy number, start date, years **or** an exact end date, premium. A renewal is a new row; old rows stay as history.

### Product fields
- name, brand, model, serial_number, category
- purchase_date, store (where purchased), invoice_number
- cost, discount
- covers (see above). `warranty_years` / `guarantee_years` remain as **shortcuts**: the form and the LLM set the main (unnamed) warranty / guarantee cover with them, and the API returns them read from those covers.
  - Guarantee = replacement; Warranty = repair (as commonly used in India)
- lifespan_years (LLM-estimated by category, user can override)
- service_center_contact
- status, flags (see below)

### Status (one at a time)
- `active`: any cover still running (or end dates unknown)
- `warranty_expired`: every cover has ended; shown on the Archive page
- `replaced`: user clicked "Replaced"; hidden from the main views but still accessible

### Flags (independent of status)
- `lifespan_exceeded`: **danger** highlight. Shown even when the product is archived, because it is still in use past its safe lifespan.
- `missing_fields`: the user skipped required details (`cover` = no cover of any kind)

## 4. Pages
- **Active**: products under warranty or guarantee
- **Archive**: expired products (danger flags still visible)
- **Replaced**: products the user marked as replaced
- **Search / Ask**: keyword search plus natural-language Q&A (RAG) with citations, e.g. "Is my washing machine motor covered?"
- **Notifications**: bell icon and a list page

## 5. Upload and extraction flow
1. The user uploads a bill or warranty document (PDF or image). The file goes to S3-compatible storage.
2. Tesseract OCR runs, then the LLM extracts the fields.
3. The backend checks which required fields are missing.
4. **Conversational fill-in:** the LLM asks the user only for the missing fields, 1–2 at a time, with a maximum of about 5 questions.
   - Answers are saved through a tool call (`update_product_field`), never as free text.
   - The LLM may **suggest** a value but saves it only after the user confirms.
   - The LLM never fills a field with a guess.
   - A plain form is available as a fallback. Skipped fields are saved as unknown and flagged.
5. The user reviews the extracted details and confirms. The product is saved.
6. The document is chunked and embedded into pgvector for RAG.

## 6. Agents (A2A)
Built in PR #26 (2026-12-17), with the official A2A Python SDK (`a2a-sdk` 1.4, protocol 1.0, JSON-RPC binding):
- **Bill Reader** (`/a2a/bill-reader`): reads a bill (PDF/JPEG/PNG or its text) with the same OCR + LLM pipeline as uploads and returns the fields. Saves nothing.
- **Coverage Advisor** (`/a2a/advisor`): answers "am I covered?" from the user's bills (the same RAG as Ask) and lists the covers still in force on the products the answer is about. Sent a bill, it **delegates the reading to the Bill Reader over A2A**: it fetches the Bill Reader's Agent Card, calls the endpoint the card names, and advises on the result.

(The earlier plan named an "Extractor" and an "Advisor"; the Extractor became the Bill Reader. Lifespan estimates and danger flags are not in this version.)

### Note: A2A agents (2026-12-17)
- **Why A2A next to MCP:** MCP gives an AI assistant *tools* to call; A2A lets one *agent* hand a whole task to another agent and get a result back, without knowing how it works inside. The Advisor doesn't know about OCR or prompts; it only knows the Bill Reader's card ("reads a bill, returns fields").
- **Discovery:** each agent publishes an Agent Card at `<path>/.well-known/agent-card.json`: name, skills with examples, input types, endpoint, and how to authenticate. Cards are public; sending messages needs a token.
- **Auth:** the same personal access tokens as MCP (shared `app/token_auth.py`), declared in the card as an HTTP bearer scheme. The Advisor calls the Bill Reader **with the user's own token**, so the Bill Reader acts for that user and never more.
- **Where they run:** in the backend, like MCP. The card shows the public URL (`PUBLIC_API_URL`, filled from `site.env` by kustomize); the Advisor reaches the Bill Reader inside the pod (`INTERNAL_API_URL`, 127.0.0.1) instead of going out to the internet and back.
- **One message per request** (no long-running tasks, no streaming): answers take seconds with Claude. Errors (no file, damaged PDF, LLM down, Bill Reader unreachable) come back as a plain message, not a protocol error.
- **Tests** use the official A2A client in-process, including the real Advisor -> Bill Reader handoff; the LLM and OCR are mocked. Running the agents for real over HTTP found that an OCR error crashed the Bill Reader; that's fixed and has its own test.

### Note: the Advisor plans its own steps (2026-12-28)
- **Before:** fixed routing, a plain `if` in code: a file attached -> Bill Reader, a question -> RAG. Two agents, but the AI didn't choose anything.
- **Now (agent mode):** Claude gets a goal and three read-only tools, and decides which to call and in what order (`app/agents/agent_loop.py`):
  - `read_attached_bill`: hands the attached bill to the Bill Reader **over A2A** (only offered when a bill is attached).
  - `search_my_bills`: the same hybrid search as Ask; sources are numbered `[S1]...` across searches.
  - `covers_ending_soon`: covers ending in the next N days.
  So "Do I need the extended warranty on this fridge?" + a bill becomes: read the bill, search for fridges already owned, then answer. A fixed `if` couldn't do that combination.
- **Guards:** tools are read-only and scoped to the user; bill text reaches Claude only as tool results, treated as data (prompt injection); at most 5 rounds of tool calls, then the last call offers no tools so Claude must answer; the bill is read once even if Claude asks twice; citations of sources the tools never returned are removed.
- **Dates are worked out in code,** not by the LLM: the bill tool returns "Warranty until 28 Dec 2027 (365 days left)".
- **Fallback:** if Claude can't be used (no key, API down), the Advisor uses the old fixed routing, whose answers still have the Ollama fallback. The 3B Ollama model isn't trusted to plan tool calls. The reply's JSON says which mode answered (`"mode": "agent"` or `"fixed"`) and, in agent mode, the steps taken.
- **Cost:** one question is 2-3 Haiku calls instead of 1 (each round is a call), still a few paise.
- **Tests** script a fake Claude (which tools it calls, then its answer) and check what the tools returned to it, that another user's data never reaches it, the step limit, and the fallback.
- **If Claude fails midway** after the Bill Reader already read the bill, the fallback reuses that reading instead of calling the Bill Reader again.
- **Checked live (2026-12-28, merged in PR #26):**
  - "What ends in the next 60 days?" → one step, `covers_ending_soon`.
  - A coffee-maker bill + "Do I already own something like this?" → `read_attached_bill` (Bill Reader over A2A), then `search_my_bills` with Claude's own query ("coffee maker drip coffee machine Preethi"). The answer found the saved product and noticed the same invoice number, so it warned about a duplicate upload. Fixed routing could not have combined the two.

## 7. MCP server tools
Built in PR #24 (2026-12-17). Read-only, five tools:
- `search_products`: find products by name, brand, model or store, with their covers
- `get_product`: one product with all its covers
- `upcoming_expiries`: covers ending in the next N days (was `list_expiring`)
- `list_reminders`: unread reminders from the bell
- `ask_my_bills`: RAG answer from the user's documents, with sources

### Note: MCP server (2026-12-17)
- **Where:** inside the backend, at `/mcp` (`/api/mcp` behind nginx), using the official MCP Python SDK (v2) over streamable HTTP. Same code, database and RAG as the app; no extra service to deploy.
- **Stateless, JSON responses:** each request stands alone, so it works behind nginx and with more than one backend pod. No server-side MCP sessions to lose on a restart.
- **Auth: personal access tokens**, created in the app ("Connect AI"). `mem_` + 32 random bytes; only the SHA-256 hash is stored (a fast hash is fine for random tokens, unlike passwords). Shown once, revocable, last-used time shown, max 10 per user. A token check in front of the MCP app answers 401 before any MCP code runs, and puts the user id in the request; every query filters by it.
- **Read-only on purpose** (the plan had `update_product_field`): an AI assistant can be steered by text in a web page or even a bill (prompt injection). Read-only tools mean the worst case is reading your own data. Writes can come later behind a confirmation step.
- **Why not OAuth yet:** OAuth is what claude.ai's remote connectors expect, but it needs an authorization server (login page, client registration, token refresh). Tokens work today with Claude Code (`--header`) and Claude Desktop (through `mcp-remote`), and are easy to explain. OAuth is the next step if the app gets other users.
- DNS-rebinding protection is off: it protects unauthenticated servers on localhost; a rebinding web page can't send our token.
- **Tests** use the official MCP client against the real app in-process: list tools, call each one, a user never sees another user's products, revoked tokens get 401.

## 8. Workflow worker and notifications
- The worker (`python -m app.worker`, its own Compose service) runs once at start, then daily at 08:00 IST. Each run:
  1. refreshes every product (`refresh_derived`), so statuses move to Archive on their own;
  2. evaluates the rules in `backend/rules/notifications.yaml`;
  3. saves new notifications (`ON CONFLICT DO NOTHING` on user + dedupe key).
- Rules (YAML DSL), for example:
  ```yaml
  - name: insurance_renew_now
    target: cover
    when:
      ends_within_days: 7
      kinds: [insurance]
    message: "Renew now: {cover} for {product} ends on {end_date} ({days_left})."
  ```
- Shipped rules: **any cover ending within 30 days**, **insurance ending within 7 days** (second reminder), **lifespan exceeded**. Replaced products are skipped.
- One notification per rule per cover/product per due date: no daily duplicates, a dismissed one stays gone, and a renewal (new end date) can notify again next year.
- Read/unread state, mark all read, dismiss.
- Channel: in-app only for the MVP. Email comes later.

### Note: rules DSL and worker (2026-12-16)
- Strict schema (Pydantic, unknown keys are errors), a fixed list of conditions and checked message placeholders: a typo fails at load time, and the file can't run code (`yaml.safe_load`, no `eval`).
- The key is `target:`, not `on:`. YAML 1.1 reads a bare `on` as the boolean `true` (the "Norway problem"); the validator caught it.
- `evaluate()` is a pure function (products + today in, alerts out), so rules are tested without a database.
- "Today" is the Asia/Kolkata date (`app/clock.py`), not UTC, for every date rule.
- In Kubernetes this becomes a CronJob running `python -m app.worker --once`.

## 9. Principles
- Sundar must be able to explain every component. Each one gets a short design note.
- Synthetic test data only. Secrets never go in the repo.
- The LLM suggests and the user confirms before anything is saved.

## 10. Deployment: k3s on one Oracle Cloud VM (2026-12-16)
- **Where:** Oracle Cloud Always Free ARM VM (VM.Standard.A1.Flex, 4 OCPU / 24 GB), Mumbai. Free, and big enough for the whole stack including the embedding model.
- **k3s, not plain Docker Compose:** real Kubernetes objects (Deployments, StatefulSets, CronJob, Ingress, NetworkPolicy) in one small binary. Traefik (ingress) and local-path storage come built in.
- **Kustomize, not Helm:** plain YAML files plus one `kustomization.yaml`; nothing to template, easy to read. Per-install values (domain, Google client id) come from `site.env` (not in Git).
- **HTTPS:** cert-manager + Let's Encrypt (http-01), renewed automatically. A DuckDNS name points at the reserved public IP.
- **Data:** Postgres and SeaweedFS are StatefulSets with their own volumes on the VM disk.
- **Backups:**
  - A CronJob runs `pg_dump -Fc` at 02:30 IST, checks the dump with `pg_restore --list`, and keeps 7.
  - `restore-db.sh` stops writers, saves a safety copy, then runs `pg_restore --clean --single-transaction`.
  - CI runs the same script and flags against a real Postgres.
  - Limit: the dumps sit on the same disk, so copy them off the VM by hand. Bill files aren't included.
- **Migrations:** an init container (`alembic upgrade head`) runs before the API starts, so a deploy never serves a schema the code doesn't expect.
- **Worker:** a CronJob (`timeZone: Asia/Kolkata`, 08:00) runs `app.worker --once` and exits, instead of a pod sleeping all day.
- **Security:**
  - Secrets are generated on the VM by `create-secrets.sh` and live only in a Kubernetes Secret.
  - Pods run as non-root with no Linux capabilities.
  - NetworkPolicies: default deny, then only Traefik → frontend → backend → Postgres/storage (and the worker → Postgres/storage).
  - The backend is never exposed directly: nginx forwards `/api`.
- **Oracle firewall gotcha:** Oracle's Ubuntu image has its own iptables rules that reject everything but SSH, including forwarded (pod) traffic. `setup-vm.sh` opens 80/443 and the pod/service ranges, and removes the FORWARD reject.
- **Checked in CI:** shellcheck, kustomize render, kubeconform schemas (with cert-manager and Traefik CRDs), arm64 images exist, pinned SeaweedFS starts in `mini` mode.
- **Automatic deploys:**
  - Publish (images `:<sha>`) → Deploy workflow → SSH → `remote-deploy.sh <sha>` → `deploy.sh` with an overlay pinning both images to that sha.
  - Each deploy runs exactly the tested build, and rolling back means deploying an older sha.
  - The deploy key is a forced command with `restrict`, and only commits on `main` are accepted.
  - The host key is pinned (no `StrictHostKeyChecking=no`).
  - Secrets sit in a `production` GitHub Environment limited to `main`.
  - Chosen over a pull-based agent (Argo CD/Flux) to stay light on one small VM; worth revisiting with more services.
