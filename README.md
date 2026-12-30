<h1 align="center">MultiMemory</h1>

<p align="center"><b>Many sources, one current truth.</b></p>

<p align="center">
![Python](https://img.shields.io/badge/Python-0D1117?style=flat-square&logo=python&logoColor=22D3EE) ![FastAPI](https://img.shields.io/badge/FastAPI-0D1117?style=flat-square&logo=fastapi&logoColor=22D3EE) ![PostgreSQL](https://img.shields.io/badge/PostgreSQL-0D1117?style=flat-square&logo=postgresql&logoColor=22D3EE) ![pgvector](https://img.shields.io/badge/pgvector-0D1117?style=flat-square&logo=postgresql&logoColor=22D3EE) ![Next.js](https://img.shields.io/badge/Next.js-0D1117?style=flat-square&logo=nextdotjs&logoColor=22D3EE) ![TypeScript](https://img.shields.io/badge/TypeScript-0D1117?style=flat-square&logo=typescript&logoColor=22D3EE) ![Docker](https://img.shields.io/badge/Docker-0D1117?style=flat-square&logo=docker&logoColor=22D3EE)
<br>
<a href="https://github.com/kkcherryk/MultiMemory/actions/workflows/ci.yml"><img src="https://github.com/kkcherryk/MultiMemory/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
</p>

A conflict-aware, temporal memory system for AI agents. When new information arrives, it will
decide whether to replace, refine, keep alongside, merge, reject or flag what it already knows,
and explain why.

Built for the SpectoV National Hackathon (SNH'26), challenge SNH-AI-03.

> Status: **Modules 0 to 10 built, plus S1 (login, workspaces, roles, API keys), S2 (Python SDK, webhooks, API guide) S3 (plans, usage limits, rate limits, Razorpay billing) S4 (background worker, monitoring, production Docker, deploy pipeline) and S5 (public landing page).** Deploy guide: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). Still to do: the final evaluation runs, and the first real deploy. Demo guide: [docs/DEMO.md](docs/DEMO.md).

## Why it exists

Most agent memory is a pile of text chunks: when facts change, old and new versions sit side by side and the agent can't tell which is true now, or what was true last month. MultiMemory stores facts with time and source, detects when new information conflicts with old, and keeps a decision log a person can review.

## Highlights

- **Conflict resolution with reasons.** Each incoming fact is classified (replace, refine, keep alongside, merge, reject or flag) and the decision is logged with an explanation.
- **Temporal queries.** Ask what is true now, or what was true on a given date, with numbered evidence.
- **Source trust.** User chat, documents, system logs, APIs and the web are trusted differently.
- **Agent-ready.** An MCP server (`remember`, `ask`, `what_is_true`, `history`, `conflicts`, `flag_as_wrong`), a typed Python SDK and signed webhooks.
- **Product features.** Workspaces, roles, API keys, plans and rate limits, Razorpay billing, a background worker and monitoring.
- **Engineering.** FastAPI, PostgreSQL 16 + pgvector, 12 Alembic migrations, a Next.js dashboard, CI with a pgvector Postgres service, Docker and a deploy pipeline.

## Evaluation

A code-scored harness in [`eval/`](eval) compares MultiMemory with two baselines. On the 20-scenario dev set ([report](eval/reports/report-dev.md)):

| | Naive RAG | Date-aware RAG | MultiMemory |
|---|---|---|---|
| All questions | 66% (21/32) | 94% (30/32) | **100% (32/32)** |
| Past facts (as of a date) | 12% (1/8) | 100% (8/8) | **100% (8/8)** |

The gain over naive RAG is outside the 95% interval; the gain over date-aware RAG is small and may be luck. This is a small dev set, and the final evaluation runs are still to do.

## Screenshots

| Memory graph | Timeline |
|---|---|
| ![Memory graph](docs/screenshots/2-graph.jpg) | ![Timeline](docs/screenshots/3-timeline.jpg) |
| **Conflicts inbox** | **Decision log** |
| ![Conflicts](docs/screenshots/4-conflicts.jpg) | ![Decisions](docs/screenshots/5-decisions.jpg) |

The data in them was taught by an AI agent through the MCP server.

## Architecture

```mermaid
flowchart LR
    User --> Web[Next.js dashboard]
    Web --> API[FastAPI backend]
    API --> DB[(PostgreSQL 16 + pgvector)]
    API --> LLM[Gemini / Groq / OpenAI]
    API --> EMB[MiniLM embeddings]
```

## Run it

You need Docker. Once, create your settings file and change the password in it:

```
cp .env.example .env
```

Then:

```
docker compose up
```

- Dashboard: http://localhost:3000
- API docs: http://localhost:8000/docs
- Health check: http://localhost:8000/health

If Docker says a port is already allocated, change `API_PORT`, `WEB_PORT` or `POSTGRES_PORT`
in `.env`.

After pulling new code, use `docker compose up --build`. Postgres only reads the password when
its data volume is first created, so choose it before the first start.

## Use it from an AI agent (MCP)

MultiMemory can be the memory of any AI app that speaks the Model Context Protocol, such as a desktop AI
assistant, Cursor or your own agent. The API must be running (`docker compose up`).

Install the backend once (see Develop below). That creates the command `multimemory-mcp`. Make an
API key in the dashboard (Settings, API keys). Then add this to your app's MCP settings, with your own
path, your key and the port of `API_PORT` in `.env`:

```json
{
  "mcpServers": {
    "multimemory": {
      "command": "D:\\Memorymash\\backend\\.venv\\Scripts\\multimemory-mcp.exe",
      "env": {
        "MULTIMEMORY_API_URL": "http://127.0.0.1:8000",
        "MULTIMEMORY_API_KEY": "mmk_..."
      }
    }
  }
}
```

| Tool | What it does |
|---|---|
| `remember` | Reads the facts in a text and decides what each does to what is known |
| `ask` | Answers with numbered evidence, also about the past |
| `what_is_true` | Everything true about a thing now, without an LLM |
| `history` | Every value of every relation over time |
| `conflicts` | What waits for a human |
| `flag_as_wrong` | Sends a fact to the conflicts inbox. Nothing is deleted |

An agent can say what kind of source a text comes from (`source_type`: user_chat, document, system_log,
api or web), because that decides how far it is trusted. Without it, `api` is used.

## Use it from your code

- **Python SDK** in [sdk/python](sdk/python): `Client().add(...)`, `.query(...)`, `.timeline(...)`.
- **Webhooks** tell your app when a fact waits for a human, is flagged, or a conflict is settled.
  Every event is signed.
- **API guide** with a quickstart, errors, webhooks and an agent example: [docs/API.md](docs/API.md).

## Develop

```
cd backend
python -m venv .venv
.venv/Scripts/activate        # Windows; on Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
pytest
pre-commit install
```

Try live extraction (needs an LLM key in `.env`, no database):

```
backend/.venv/Scripts/python scripts/try_extraction.py "Server A moved to Python 3.12 yesterday"
```

`RUN_MODEL_TESTS=1` tests matching with the real embedding model (downloads about 90 MB).

Postgres tests are opt-in (`RUN_DB_TESTS=1`) because they wipe tables and drop the `vector`
extension. They only ever connect to a database named `multimemory_test`. CI always runs it.

## Folders

| Folder | What is in it |
|---|---|
| `backend/` | FastAPI app, migrations, tests |
| `frontend/` | Next.js dashboard |
| `eval/` | Evaluation: scenarios, baselines, harness and reports |
| `scripts/` | Demo stories and the seed script |
| `sdk/python/` | Python SDK |
| `docs/` | Learning notes |
