# MultiMemory

**Many sources, one current truth.**

A conflict-aware, temporal memory system for AI agents. When new information arrives, it will
decide whether to replace, refine, keep alongside, merge, reject or flag what it already knows,
and explain why.

Built for the SpectoV National Hackathon (SNH'26), challenge SNH-AI-03.

> Status: **Module 4 (temporal reasoning)**. Conflicts are resolved and history can be queried; there is no API yet.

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
| `eval/` | Evaluation datasets and reports (planned) |
| `scripts/` | Demo data (planned) |
| `sdk/python/` | Python SDK (planned) |
| `docs/` | Learning notes |
