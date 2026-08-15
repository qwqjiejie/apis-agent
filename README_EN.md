# APIs-Agent

[Chinese](README.md) | English

A multi-agent collaboration platform built with **FastAPI + deepagents + LangGraph**.
The system follows a three-layer collaboration model consisting of Triage, Executor,
and Specialist: Triage handles synchronous conversations and task routing, Executor
drives long-running background tasks, and Specialists provide domain capabilities
through declarative `AGENT.md` files.

The repository includes a backend API, a lightweight frontend, task reliability
components, document RAG, Skills management, and online/offline evaluation tools. It
is a single-process Python application organized into modular components.

## Core Capabilities

- **Three-layer agent collaboration**: Triage DeepAgent -> Executor DeepAgent -> Specialist SubAgent
- **Autonomous LLM routing**: uses Function Calling to decide whether to answer directly, invoke tools, delegate to a Specialist, or create a background task
- **Declarative Specialists**: scans `app/subagents/*/AGENT.md` and injects the minimum toolset specified by `allowed_tools`
- **Unified agent factory**: Triage and Executor share `create_deep_agent`, middleware, and the model gateway
- **Model reliability**: dynamic model chains, health probes, a three-state circuit breaker, per-call fallback, hot switching, and SSE status events
- **Background task engine**: task snapshots, ownership validation, HITL suspend/resume, Journal, EventBus, and DeadLetter
- **Persistent runtime**: LangGraph AsyncPostgresSaver, AsyncPostgresStore, and a PostgreSQL TaskStore
- **Document processing**: file type/MIME validation, SHA-256 deduplication, MinIO/local staging, text parsing, chunking, and vector indexing
- **Enhanced RAG**: query rewriting, parallel multi-path retrieval, RRF, dynamic TopK, and LLM relevance filtering
- **Cross-session memory**: stores semantic memories per user and retrieves relevant historical Q&A for new requests
- **Skills management**: runtime Skill scanning, database state, zip upload, enable/disable, and deletion
- **Lightweight identity system**: anonymous identities, JWT registration and login, anonymous-session migration, and session/file/task ownership validation
- **Observability**: trace IDs, structured runtime status, Langfuse, online metric collection, and deepEval offline evaluation
- **Hot reload**: rebuilds Triage/Executor and updates runtime container references after tool modules or Specialist definitions change

## Built-in Specialists

| Specialist | Directory | Primary Responsibility |
|---|---|---|
| `ppt_specialist` | `app/subagents/ppt` | Presentation generation |
| `research_specialist` | `app/subagents/research` | In-depth research and information synthesis |
| `file_analysis_specialist` | `app/subagents/file_analysis` | Uploaded document analysis |
| `data_analysis_specialist` | `app/subagents/data_analysis` | Data analysis and reporting |
| `code_review_specialist` | `app/subagents/code_review` | Code quality, security, and performance review |
| `coding_specialist` | `app/subagents/coding` | Code authoring, modification, and debugging |

## Technology Stack

| Layer | Technologies |
|---|---|
| Web/API | FastAPI, Uvicorn, SSE Starlette |
| Agent orchestration | deepagents, LangChain, LangGraph |
| Model interface | OpenAI-compatible Chat API |
| State persistence | AsyncPostgresSaver, AsyncPostgresStore |
| Application data | PostgreSQL, SQLAlchemy, psycopg/psycopg2 |
| Cache and events | Redis Pub/Sub, in-process fallback EventBus |
| Vector retrieval | Milvus, Embedding API |
| File storage | MinIO with local temporary-file fallback |
| Document parsing | pdfplumber, python-docx, optional MinerU |
| Graph data | Optional Neo4j |
| Search | Tavily |
| Observability | Langfuse, trace IDs, online evaluation |
| Quality evaluation | pytest, deepEval |

## Architecture Overview

```text
Client / Static Web
        |
        v
FastAPI: CORS -> RateLimit -> Trace/Logging -> Routes
        |
        v
ApplicationContainer (single runtime dependency entry point)
        |
        v
Triage DeepAgent (container.agent)
        |
        +-- Direct response / tool invocation
        |
        +-- task tool -> Specialist SubAgent
        |
        `-- create_background_task
                    |
                    v
              TaskExecutor
                    |
                    v
         Executor DeepAgent (container.executor_agent)
                    |
                    +-- Specialist SubAgent
                    +-- request_approval -> HITL interrupt/resume
                    `-- TaskSnapshot + Journal + EventBus
                                |
                                v
                  TaskStore: PostgreSQL / Memory fallback
```

### Layer Responsibilities

| Layer | Directory | Responsibility |
|---|---|---|
| Startup and transport | `app/main.py`, `app/bootstrap`, `app/api` | Infrastructure preflight checks, runtime dependency assembly, FastAPI lifespan, middleware, routes, and SSE |
| Agent orchestration | `app/agent`, `app/subagents`, `app/prompt` | Agent construction, Executor wrapper, domain agents, and system prompts |
| Business modules | `app/modules` | Use cases and domain logic for chat, tasks, documents, identity, and skills |
| Reliability harness | `app/harness` | Tool/SubAgent hot reload |
| Model gateway | `app/gateway` | Model registration, health state, circuit breaking, dynamic routing, and status events |
| Infrastructure | `app/infrastructure` | PostgreSQL, Redis, Milvus, MinIO, and Neo4j adapters |
| Document parsing | `app/readers` | Adapters for MinerU and other external parsers |
| Memory and context | `app/memory`, `app/context` | Semantic memory, token statistics, and context compression tools |
| Extensions | `app/tool`, `app/subagents`, `app/skills` | Agent tools and read-only built-in declarations |
| Evaluation | `app/evaluation` | Online collection, offline Agent/RAG evaluation, and datasets |

## Core Runtime Flows

### Conversation Flow

1. `POST /api/v1/chat` accepts `message`, `conversationId`, and `fileIds`.
2. The rate-limit middleware performs sliding-window checks by IP and session, falling back to in-process counters when Redis is unavailable.
3. The authentication layer derives the user identity from a JWT or `X-Anonymous-Id` and validates ownership of existing sessions.
4. The route resolves capability prefixes and injects file IDs, cross-session semantic memory, and completed background task results into the context.
5. Triage DeepAgent autonomously chooses whether to answer directly, invoke a tool, delegate to a Specialist, or create a background task.
6. Agent events are converted to SSE events, including `thinking`, `text`, `tool_start`, `tool_end`, `status`, and completion events.
7. After the stream ends, the system saves the session, records online evaluation data, asynchronously writes semantic memory, and generates a title for new sessions.

### Background Tasks and HITL

1. `create_background_task` inherits `user_id` and `session_id` from the current `ChatContext`.
2. TaskExecutor creates and persists a TaskSnapshot, then immediately returns the task ID.
3. Executor DeepAgent orchestrates Specialists for long-running work and continuously writes snapshots and Journal entries.
4. `request_approval` triggers a LangGraph interrupt and moves the task to `waiting_human`.
5. `/api/v1/agent/task/resume` maps `approved` or `rejected` to a DeepAgents HITL decision and resumes execution from the original checkpoint.
6. Snapshot or Journal write failures are sent to DeadLetter, and a background scanner retries them every 120 seconds.
7. During graceful shutdown, the system waits for running tasks; timed-out tasks save a recovery hint before cancellation.

Current startup recovery behavior:

- Tasks in `waiting_human` remain suspended and can be approved after a restart.
- Tasks in `created` or `executing` are marked `cancelled` because full runtime recovery is not yet available.

### Documents and RAG

```text
Upload
  -> File type/MIME/size validation
  -> Per-user duplicate filename check
  -> Local temporary file + optional MinIO
  -> MinerU (when available for PDFs) / default parser
  -> Text chunking
  -> Embedding
  -> Milvus file_chunks

Query
  -> QueryRewriter
  -> Parallel multi-path vector retrieval
  -> RRF fusion
  -> file_id filtering
  -> Dynamic TopK
  -> LLM Relevance Filter
  -> RAG context
```

`app/modules/documents/graph.py` and the Neo4j adapter already provide foundational
graph retrieval components, but the default pipeline in
`app/modules/documents/rag.py` still uses enhanced vector retrieval and does not yet
integrate GraphRAG into the main path.

### Model Gateway

Every model call dynamically obtains an available model chain through
`GatewayModelWrapper` instead of binding to a single model when the Agent is created.
The call flow includes:

1. Skip models in the OPEN state.
2. Try the primary model and fallbacks in order.
3. Record success rate, consecutive errors, and latency percentiles.
4. Update the three-state circuit breaker: `CLOSED -> OPEN -> HALF_OPEN`.
5. Notify the frontend of fallback through SSE `status` events.
6. Hot-switch the active model through the management API so subsequent calls use it immediately.

## Startup and Shutdown

### Recommended Startup Path

```text
python -m app.main
  -> PostgreSQL / Redis / configured Milvus preflight checks
  -> Start app.api.main:app
  -> FastAPI lifespan initializes runtime components
```

Lifespan initialization order:

1. ModelGateway, primary model, optional fallbacks, and health probes.
2. LangGraph PostgreSQL checkpointer/store.
3. Optional MinIO.
4. Document infrastructure, Specialist discovery, and creation of Triage and Executor DeepAgents.
5. TaskStore, TaskExecutor, TaskContextManager, and SemanticMemory.
6. DeadLetter and snapshot/Journal retry handlers.
7. SkillManager.
8. Optional Neo4j and Redis EventBus.
9. DeadLetter scanner and Tool/SubAgent hot reloaders.
10. Recovery handling for persisted unfinished tasks.

During shutdown, the system drains background tasks, stops hot reloaders and the DLQ
scanner, stops model health probes, and closes PostgreSQL and Neo4j connections in
that order.

### Infrastructure Policy

| Component | Recommended Entrypoint Behavior | Behavior Inside Lifespan |
|---|---|---|
| PostgreSQL | Refuse startup if the preflight check fails | The task layer can fall back to memory if LangGraph Store initialization fails |
| Redis | Refuse startup if the preflight check fails | EventBus/RateLimit support in-process fallback |
| Milvus | Run a preflight check when `MILVUS_HOST` is configured | Skip vector retrieval when unavailable |
| MinIO | Not included in startup preflight checks | Preserve the local parsing path when unavailable |
| Neo4j | Not included in startup preflight checks | Skip graph capabilities when unavailable |
| Langfuse | Not included in startup preflight checks | Disable tracing integration when not configured |

Running `uvicorn app.api.main:app` directly bypasses the infrastructure preflight
checks in `app/main.py`. This is intended primarily for tests or degraded-mode
debugging and is not recommended as the production startup command.

## Quick Start

### Requirements

- Python 3.11-3.14
- PostgreSQL 16+
- Redis
- Optional: Milvus 2.4+, MinIO, Neo4j, Langfuse, and MinerU
- Access to an OpenAI-compatible LLM API

### 1. Install

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

### 2. Configure

```bash
cp .env.example .env
```

Minimal production configuration example:

```dotenv
APP_ENV=production
DATA_DIR=/var/lib/apis-agent
LLM_API_KEY=sk-your-api-key-here
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o
JWT_SECRET=replace-with-a-long-random-secret

PG_HOST=127.0.0.1
PG_PORT=5432
PG_USER=postgres
PG_PASSWORD=replace-me
PG_DB=apis_agent

REDIS_HOST=127.0.0.1
REDIS_PORT=6379
REDIS_DB=0
REDIS_PASSWORD=

TAVILY_API_KEY=tvly-your-tavily-key-here
```

See `.env.example` for the complete configuration. `LLM_API_KEY` is required. A
stable, high-entropy `JWT_SECRET` must be set in production, or existing tokens will
become invalid after the service restarts.

### 3. Initialize Application Tables

```bash
psql -h 127.0.0.1 -U postgres -d apis_agent -f sql/apis_agent_pg.sql
```

LangGraph tables are still created by the framework's setup process.

### 4. Start

```bash
python -m app.main
```

- Frontend: <http://localhost:8080/>
- OpenAPI: <http://localhost:8080/docs>
- OpenAPI JSON: <http://localhost:8080/openapi.json>
- Liveness: <http://localhost:8080/health/live>
- Readiness: <http://localhost:8080/health/ready>

To run local dependency services, use Docker Compose:

```bash
docker compose up -d postgres redis minio milvus
```

## API

Except for the Skills and authentication routers, which already include their full
prefixes, all business routers are mounted under `/api/v1` during application
assembly. Most endpoints use POST with JSON, uploads use multipart, and streaming
endpoints return SSE.

### Conversations, Tasks, and Administration

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/v1/chat` | Recommended unified conversation endpoint |
| POST | `/api/v1/agent/pptx/download` | Download a generated presentation |
| POST | `/api/v1/agent/stop` | Publish a stop signal through Redis |
| POST | `/api/v1/agent/shell/confirm` | Approve or reject a pending shell command |
| POST | `/api/v1/agent/task/status` | Query the status of a task owned by the user |
| POST | `/api/v1/agent/task/stream` | Retrieve an SSE snapshot of task status |
| POST | `/api/v1/agent/task/list` | List tasks for the current user |
| POST | `/api/v1/agent/task/cancel` | Cancel a task owned by the current user |
| POST | `/api/v1/agent/task/resume` | Resume a `waiting_human` task |
| POST | `/api/v1/agent/feedback` | Submit conversation feedback |
| POST | `/api/v1/agent/admin/gateway` | Query model gateway status |
| POST | `/api/v1/agent/admin/gateway/switch` | Switch the active model |

### Sessions

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/v1/session` | Create a session ID |
| POST | `/api/v1/session/list` | Paginated list of sessions for the current user |
| POST | `/api/v1/session/detail` | Session details and messages |
| POST | `/api/v1/session/delete` | Delete a session owned by the current user |

### Files

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/v1/file/list` | Paginated list of files for the current user |
| POST | `/api/v1/file/upload` | Multipart file upload |
| POST | `/api/v1/file/info` | File metadata |
| POST | `/api/v1/file/content` | Parsed text |
| POST | `/api/v1/file/delete` | Delete the file, object, and vector chunks |
| POST | `/api/v1/file/exists` | Check whether a file exists for the current user |
| POST | `/api/v1/file/progress` | Document processing progress over SSE |

### Authentication

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/v1/auth/register` | Register and issue a JWT |
| POST | `/api/v1/auth/login` | Log in and issue a JWT |
| POST | `/api/v1/auth/sync` | Migrate anonymous sessions and files to the authenticated user |
| GET | `/api/v1/auth/me` | Return the current identity and anonymous status |

Identity resolution order: `Authorization: Bearer <token>` -> `X-Anonymous-Id` ->
request-scoped temporary anonymous ID.

### Skills

| Method | Endpoint | Description |
|---|---|---|
| GET | `/api/v1/skills` | List Skills stored in the database |
| POST | `/api/v1/skills/upload` | Upload a zip archive containing `SKILL.md` |
| PUT | `/api/v1/skills/{name}/toggle` | Enable or disable a Skill |
| DELETE | `/api/v1/skills/{name}` | Delete the database record and Skill directory |

`app/skills` contains only the read-only built-in Skills tracked in version control.
Uploaded content is written to `DATA_DIR/MANAGED_SKILLS_DIR`. Neither location is the
Codex user-level `~/.agents/skills` directory.

## Project Structure

```text
apis-agent/
|-- pyproject.toml                  # Project metadata and runtime/development dependencies
|-- .env.example                   # Environment variable template
|-- compose.yaml                   # Local dependency services
|-- app/
|   |-- main.py                    # Production entrypoint and infrastructure preflight checks
|   |-- api/
|   |   |-- main.py                # FastAPI app, lifespan, middleware, and route assembly
|   |   |-- middleware/
|   |   |   `-- rate_limit.py      # Redis/in-memory sliding-window rate limiting
|   |   `-- routes/
|   |       |-- chat_routes.py     # Synchronous chat and SSE output
|   |       |-- task_routes.py     # Background task queries, cancellation, and resume
|   |       |-- gateway_routes.py  # Model status and hot switching
|   |       |-- artifact_routes.py # Presentation, stop, and shell confirmation
|   |       |-- feedback_routes.py # User feedback
|   |       |-- session.py         # Session endpoints
|   |       |-- file.py            # File endpoints and processing progress
|   |       |-- auth_routes.py     # Registration, login, and anonymous data migration
|   |       `-- skill_routes.py    # Runtime Skills management
|   |-- agent/
|   |   |-- agent_factory.py       # Unified DeepAgent factory for Triage/Executor
|   |   `-- executor_agent.py      # Background execution and checkpoint-resume adapter
|   |-- subagents/                 # Six declarative Specialist AGENT.md files
|   |-- bootstrap/                 # ApplicationContainer and dependency assembly
|   |-- modules/
|   |   |-- chat/                  # Sessions, titles, feedback, and persistence ports
|   |   |-- documents/             # Upload, parsing, indexing, retrieval, and GraphRAG
|   |   |-- identity/              # JWT, users, and anonymous data migration
|   |   |-- skills/                # Built-in/managed Skill lifecycle
|   |   `-- tasks/                 # Task context, execution, events, and failure retries
|   |-- infrastructure/
|   |   |-- postgres/              # Application ORM, transactions, and LangGraph Store
|   |   |-- redis/                 # Locks, stop signals, and Pub/Sub
|   |   |-- milvus/                # file_chunks vector store
|   |   |-- minio/                 # Object storage client
|   |   `-- neo4j/                 # Optional graph store
|   |-- prompt/                    # Triage/Executor system prompts
|   |-- tool/
|   |   |-- registry.py            # TOOL_REGISTRY and conflict detection
|   |   |-- task_tools.py          # Background task creation and queries
|   |   |-- approval_tools.py      # HITL approval and Journal tools
|   |   `-- ...                    # Search, files, shell, grep, and tool_search
|   |-- harness/                   # Hot reload capabilities
|   |   |-- tool_hot_reloader.py   # Tool hot reload
|   |   `-- subagent_hot_reloader.py
|   |-- gateway/
|   |   |-- model_gateway.py       # Model chain, health metrics, and hot switching
|   |   |-- middleware.py          # Dynamic GatewayModelWrapper
|   |   |-- circuit_breaker.py     # Three-state circuit breaker
|   |   |-- health_probe.py        # Periodic health probes
|   |   `-- status_events.py       # SSE fallback-status bridge
|   |-- readers/                   # MinerU and other document parsers
|   |-- memory/                    # Cross-session semantic memory
|   |-- context/                   # Token statistics and context compression tools
|   |-- skills/                    # Read-only built-in SKILL.md files
|   |-- evaluation/                # Online/offline Agent and RAG evaluation
|   |-- common/                    # LLM, logging, exceptions, SSE, and Langfuse
|   |-- config/settings.py         # Pydantic Settings
|   |-- utils/                     # Image recognition and general utilities
|   `-- static/                    # Frontend static assets served by FastAPI
`-- tests/
    |-- unit/                      # No external systems
    |-- contract/                  # API and SSE contracts
    |-- integration/               # Real infrastructure such as PostgreSQL
    `-- e2e/                       # Deployment-level smoke tests
```

## Extending the Project

### Add a Specialist

Create `app/subagents/<directory>/AGENT.md`:

```markdown
---
name: my_specialist
description: A domain agent specializing in a particular type of task
allowed_tools: tavily_search, read_file
---

# Workflow

1. Analyze the task.
2. Use approved tools to complete it.
3. Return verifiable results.
```

`allowed_tools` accepts comma-separated names; do not use YAML array syntax. After
the file is saved, `SubAgentHotReloader` triggers a rebuild of Triage and Executor.

### Add a Tool

Create a Python module under `app/tool/`:

```python
from langchain_core.tools import tool

from app.tool.registry import register_tool


@register_tool
@tool
async def my_search(query: str) -> str:
    return f"Search results: {query}"
```

Modules are discovered automatically when `app.tool` is initialized. When a file is
modified at runtime, ToolHotReloader updates the registry and rebuilds the Agents.
Duplicate tool names across modules are rejected.

### Add a Runtime Skill

For a built-in Skill, create `app/skills/<name>/SKILL.md` with `name` and
`description` frontmatter. It is distributed with the repository and remains
read-only. User-uploaded zip archives are written to `DATA_DIR/MANAGED_SKILLS_DIR`,
and SkillManager synchronizes both types of definitions to `agentx_skill`.

### Tests

```bash
pytest -m unit
pytest -m contract
pytest -m integration       # Import sql/apis_agent_pg.sql and start PostgreSQL first
```

Tests are organized into `unit`, `contract`, and `integration` layers. The
`integration` suite requires a real PostgreSQL instance and the application table
schema.

Quality checks:

```bash
ruff check app tests
mypy app/config app/bootstrap app/infrastructure/reliability.py app/modules/identity
```

Offline evaluation entrypoints:

```bash
python -m app.evaluation.offline_eval_agent
python -m app.evaluation.offline_eval_rag
python -m app.evaluation.offline_eval_ragas --validate-only
python -m app.evaluation.offline_eval_ragas
```

The Ragas runner uses `app/evaluation/datasets/ragas_smoke_dataset.json` by default.
After signing in, use **RAG Evaluation** in the sidebar to create background evaluations and
inspect run history, phase scores, metric guidance, dataset snapshots, and model metadata.
Set `RAGAS_JUDGE_MODEL` to a stronger judge model; it reuses the main LLM API key and
base URL. See [`docs/ragas-evaluation.md`](docs/ragas-evaluation.md) for the dataset
schema, metric selection, report format, and optimization workflow.

## Current Limitations

- `GraphRAGService` is implemented but is not yet connected to the default RAG pipeline.
- Context compression tools exist but are not yet injected into the current DeepAgent middleware chain.
- Task restart recovery supports only `waiting_human`; running tasks are marked as cancelled.
- Milvus currently uses a shared `file_chunks` Collection with logical filtering by file ID rather than physical multi-tenant isolation.
- Application repositories use use-case-level synchronous SQLAlchemy transactions, which asynchronous APIs invoke through a thread pool; LangGraph uses a separate asynchronous connection pool.
- Skills management and gateway management endpoints do not yet have separate administrator authorization.
- Password hashing currently uses a lightweight SHA-256 scheme; production deployments should migrate to a password hashing algorithm such as Argon2id.

## License

Internal use.
