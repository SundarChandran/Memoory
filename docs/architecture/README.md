# Memoory Architecture

The full system diagram is [`memoory.excalidraw`](memoory.excalidraw). Open it at [excalidraw.com](https://excalidraw.com) via **Open**.

The diagrams below split that picture into one view per question a reader usually has. GitHub renders them automatically.

1. [System overview](#1-system-overview): what the parts are
2. [Upload and extraction flow](#2-upload-and-extraction-flow): how a bill becomes a product
3. [Ask flow (RAG)](#3-ask-flow-rag): how a question becomes an answer with citations
4. [Notification workflow](#4-notification-workflow): how expiry alerts are created
5. [MCP integration](#5-mcp-integration): how Claude Code / Claude Desktop use Memoory
6. [A2A agents](#6-a2a-agents-agentic-coverage-advisor): how the Coverage Advisor plans and delegates to the Bill Reader
7. [Product lifecycle](#7-product-lifecycle): status and flags

---

## 1. System overview

```mermaid
flowchart TB
    User([User])
    AIClient(["Claude Code / Claude Desktop<br/>(MCP client)"])

    subgraph P["1. Presentation: React + Vite (nginx in production)"]
        Pages["Products: All · Active · Archive · Replaced"]
        Interact["Ask · Search · Notifications · Upload · Connect AI"]
    end

    subgraph A["2. Application: FastAPI"]
        Auth["Google sign-in → JWT cookie"]
        ProductsAPI["Products + covers API"]
        UploadAPI["Upload + extraction"]
        AskAPI["Ask (RAG)"]
        MCP["MCP server /mcp<br/>(read-only tools, token auth)"]
    end

    subgraph AI["3. AI"]
        OCR["Tesseract OCR"]
        Embed["bge-small embeddings (local)"]
        LLM["LLM gateway<br/>Claude Haiku → Ollama fallback"]
    end

    subgraph D["4. Data"]
        PG[("PostgreSQL + pgvector<br/>users · products · covers · documents<br/>chunks · notifications · api_tokens")]
        Store[("SeaweedFS (S3 API)<br/>original files")]
    end

    subgraph W["5. Automation"]
        Worker["Daily worker (CronJob)<br/>YAML rules"]
        Backup["Nightly backup (CronJob)"]
    end

    User --> P
    P <-->|HTTPS /api| A
    AIClient -->|MCP over HTTPS + token| MCP
    UploadAPI --> Store
    UploadAPI --> OCR
    UploadAPI --> LLM
    UploadAPI --> Embed
    AskAPI --> Embed
    AskAPI --> LLM
    MCP --> AskAPI
    A --> PG
    Embed --> PG
    Worker --> PG
    Backup --> PG
```

---

## 2. Upload and extraction flow

The LLM suggests and the user confirms. Nothing is saved without confirmation.

```mermaid
sequenceDiagram
    actor U as User
    participant UI as React (Upload)
    participant Up as Documents API
    participant S3 as SeaweedFS (S3)
    participant OCR as Tesseract / PDF text
    participant LLM as LLM gateway (Claude → Ollama)
    participant Prod as Products API
    participant DB as Postgres + pgvector

    U->>UI: Upload bill (+ warranty card)
    UI->>Up: POST files
    Up->>DB: Duplicate check (same file / same invoice)
    Up->>S3: Store the original files
    Up->>OCR: PDF text layer, or OCR for scans and photos
    OCR-->>Up: Text
    Up->>LLM: Forced tool call: save_bill_details
    LLM-->>Up: Fields + questions for missing ones
    Up->>Up: Pydantic validation (bad values dropped)
    Up-->>UI: Review form, pre-filled, with the questions
    U->>UI: Edit / answer / confirm
    UI->>Prod: Save product + covers
    Prod->>DB: Product, covers, documents linked
    Prod->>DB: Chunk + embed the documents (bge-small) for Ask
```

---

## 3. Ask flow (RAG)

```mermaid
sequenceDiagram
    actor U as User
    participant UI as React (Ask)
    participant Ask as Ask API (rag.py)
    participant Emb as bge-small (local)
    participant DB as Postgres + pgvector
    participant LLM as LLM gateway (Claude → Ollama)

    U->>UI: "Is my washing machine motor covered?"
    UI->>Ask: Question
    Ask->>Emb: Embed the question
    Emb-->>Ask: Query vector
    par Hybrid search (this user's documents only)
        Ask->>DB: Vector similarity
    and
        Ask->>DB: Full-text search
    end
    DB-->>Ask: Two ranked lists
    Ask->>Ask: Merge with reciprocal rank fusion (k=60), add matching products' saved details
    Ask->>LLM: Forced tool call: give_answer from numbered sources S1, S2…
    LLM-->>Ask: Answer citing [S1], [S2]
    Ask-->>UI: Answer + only the sources it cited
```

---

## 4. Notification workflow

```mermaid
flowchart LR
    Cron["Daily schedule"] --> Worker["Background Worker"]
    Worker --> Rules["YAML rules"]
    Rules --> Check{"For each product"}
    Check -->|warranty ends ≤ 30 days| N1["warranty_expiring"]
    Check -->|guarantee ends ≤ 30 days| N2["guarantee_expiring"]
    Check -->|age > lifespan| N3["lifespan_exceeded (danger)"]
    N1 & N2 & N3 --> Dedupe{"Already notified<br/>for this event?"}
    Dedupe -->|No| Save[("notifications table")]
    Dedupe -->|Yes| Skip["Skip"]
    Save --> Poll["React polls the API"] --> Bell["Bell icon + Notifications page"]
```

Example rule:

```yaml
- name: warranty_expiring
  when: warranty_end_date within 30 days
  notify: in_app
```

---

## 5. MCP integration

```mermaid
flowchart LR
    Client["MCP client<br/>(Claude Code / Desktop)"] -->|"POST /api/mcp<br/>Bearer mem_…"| Auth["Token check<br/>(401 if invalid)"]
    Auth --> MCP["MCP server<br/>(in the backend)"]
    MCP --> T1["search_products"]
    MCP --> T2["get_product"]
    MCP --> T3["upcoming_expiries"]
    MCP --> T4["list_reminders"]
    MCP --> T5["ask_my_bills"]
    T1 & T2 & T3 & T4 -->|"filtered by the token's user"| DB[("Postgres")]
    T5 --> RAG["Same RAG as Ask"] --> DB
```

The MCP server runs inside the backend, so it uses the same database code, RAG and validation as the app. Every tool is read-only: an AI assistant can be steered by text in a web page or a document (prompt injection), so the worst case is reading your own data. Tokens are created in the app (Connect AI); only their SHA-256 hash is stored.

---

## 6. A2A agents (agentic Coverage Advisor)

```mermaid
sequenceDiagram
    participant Caller as Another agent / CLI
    participant Adv as Coverage Advisor
    participant C as Claude Haiku
    participant BR as Bill Reader agent
    participant DB as Postgres (user's data)

    Caller->>Adv: A2A message + bill.pdf<br/>"Do I need the extended warranty?"
    Adv->>C: goal + tools (read_attached_bill, search_my_bills, covers_ending_soon)
    C-->>Adv: call read_attached_bill
    Adv->>BR: fetch Agent Card, then A2A message (user's token)
    BR-->>Adv: fields (OCR + LLM)
    Adv-->>C: "Godrej Fridge, warranty until 28 Dec 2027 (365 days left)"
    C-->>Adv: call search_my_bills("fridge")
    Adv->>DB: hybrid search, this user only
    Adv-->>C: [S1] Whirlpool Fridge ...
    C-->>Adv: final answer citing [S1]
    Adv-->>Caller: answer + JSON (steps, sources, bill)
```

Claude chooses the steps; the code only runs the tools it asks for. Every tool is read-only and scoped to the user, at most 5 rounds of tool calls are allowed, and if Claude is unavailable the Advisor falls back to fixed routing (bill → Bill Reader, question → RAG).

---

## 7. Product lifecycle

```mermaid
stateDiagram-v2
    [*] --> active: Product confirmed
    active --> warranty_expired: Warranty + guarantee end (Archive page)
    active --> replaced: User clicks "Replaced"
    warranty_expired --> replaced: User clicks "Replaced"
    replaced --> [*]

    note right of active
        Flag lifespan_exceeded (danger)
        is independent of status.
        It shows even on archived products.
    end note
```
