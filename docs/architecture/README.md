# Memoory Architecture

The full system diagram is [`memoory.excalidraw`](memoory.excalidraw). Open it at [excalidraw.com](https://excalidraw.com) via **Open**.

The diagrams below split that picture into one view per question a reader usually has. GitHub renders them automatically.

1. [System overview](#1-system-overview): what the parts are
2. [Upload and extraction flow](#2-upload-and-extraction-flow): how a bill becomes a product
3. [Ask flow (RAG)](#3-ask-flow-rag): how a question becomes an answer with citations
4. [Notification workflow](#4-notification-workflow): how expiry alerts are created
5. [MCP integration](#5-mcp-integration): how external AI clients use Memoory
6. [Product lifecycle](#6-product-lifecycle): status and flags

---

## 1. System overview

```mermaid
flowchart TB
    User([User])

    subgraph P["1. Presentation: React + Vite"]
        Pages["Sign-in · Profile · Active · Archive · Replaced"]
        Interact["Search/Ask · Notifications · Upload & Chat"]
        Review["Extraction Review Screen"]
    end

    subgraph A["2. Application: FastAPI"]
        Auth["Google OAuth"]
        ProductsAPI["Products API"]
        UploadAPI["Upload API"]
        ChatAPI["Chat API"]
    end

    subgraph AI["3. AI Processing"]
        Extractor["Extractor Agent"]
        Advisor["Advisor Agent"]
        OCR["Tesseract OCR"]
        Embed["BGE-small Embeddings"]
        LLM["LLM Gateway<br/>Claude Haiku 5.5 → Ollama fallback"]
    end

    subgraph D["4. Data"]
        PG[("PostgreSQL + pgvector<br/>users · products · documents<br/>chunks/embeddings · notifications")]
        Store[("SeaweedFS (S3 API)<br/>original files")]
    end

    subgraph W["5. Automation"]
        Worker["Background Worker<br/>YAML rules"]
    end

    subgraph I["6. Integration"]
        MCP["MCP Server"]
        Client["MCP Client<br/>e.g. Claude Desktop"]
    end

    User --> P
    P <-->|HTTPS / REST| A
    UploadAPI --> Store
    UploadAPI --> Extractor
    ChatAPI --> Advisor
    Extractor --> OCR
    Extractor --> LLM
    Advisor --> LLM
    Extractor --> Embed
    Advisor --> Embed
    Extractor -->|A2A| Advisor
    ProductsAPI --> PG
    Embed --> PG
    Worker --> PG
    Client -->|MCP protocol| MCP
    MCP -->|business logic calls| A
```

---

## 2. Upload and extraction flow

The LLM suggests and the user confirms. Nothing is saved without confirmation.

```mermaid
sequenceDiagram
    actor U as User
    participant UI as React (Upload & Chat)
    participant Up as Upload API
    participant S3 as SeaweedFS (S3)
    participant Ex as Extractor Agent
    participant OCR as Tesseract
    participant LLM as LLM Gateway
    participant Chat as Chat API
    participant Prod as Products API
    participant Adv as Advisor Agent
    participant DB as Postgres + pgvector

    U->>UI: Upload bill / warranty card
    UI->>Up: POST file
    Up->>S3: Store original file
    Up->>Ex: Start extraction
    Ex->>OCR: Image/PDF → text
    OCR-->>Ex: Raw text
    Ex->>LLM: Extract structured fields
    LLM-->>Ex: Fields + missing list

    loop Up to ~5 questions, only for missing fields
        Ex->>Chat: Follow-up question
        Chat->>UI: Ask the user
        U->>UI: Answer (or skip)
        UI->>Chat: User answer
        Chat->>Ex: Additional detail
    end

    Ex->>UI: Show the extraction review screen
    U->>UI: Edit / confirm
    UI->>Prod: Confirmed product
    Prod->>DB: Save product + document
    Ex->>DB: Chunk + embed the document (BGE-small)
    Ex->>Adv: A2A: confirmed product
    Adv->>LLM: Estimate lifespan for the category
    Adv->>Prod: Save lifespan_years (user can override)
```

---

## 3. Ask flow (RAG)

```mermaid
sequenceDiagram
    actor U as User
    participant UI as React (Search/Ask)
    participant Chat as Chat API
    participant Adv as Advisor Agent
    participant Emb as BGE-small
    participant DB as pgvector
    participant LLM as LLM Gateway

    U->>UI: "Is my washing machine motor covered?"
    UI->>Chat: Question
    Chat->>Adv: Question + user id
    Adv->>Emb: Embed the question
    Emb-->>Adv: Query vector
    Adv->>DB: Vector similarity search (this user's chunks only)
    DB-->>Adv: Top matching chunks
    Adv->>LLM: Question + retrieved context
    LLM-->>Adv: Answer grounded in the context
    Adv-->>Chat: Answer + citations
    Chat-->>UI: Show answer with links to the source documents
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
    Client["MCP Client<br/>(Claude Desktop)"] -->|MCP protocol| MCP["MCP Server"]
    MCP --> T1["search_products"]
    MCP --> T2["list_expiring"]
    MCP --> T3["update_product_field"]
    T1 & T2 & T3 -->|REST calls with the user's token| API["FastAPI<br/>(auth + validation)"]
    API --> DB[("Postgres")]
```

The MCP server never touches the database directly. Every call goes through FastAPI, so auth and validation stay in one place.

---

## 6. Product lifecycle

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
