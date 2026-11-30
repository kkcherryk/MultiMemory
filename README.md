# MultiMemory

**Many sources, one current truth.**

A conflict-aware, temporal memory system for AI agents. When new information arrives, it will
decide whether to replace, refine, keep alongside, merge, reject or flag what it already knows,
and explain why.

Built for the SpectoV National Hackathon (SNH'26), challenge SNH-AI-03.

> Status: **Module 0 (project setup)**. The memory engine is not built yet.

## Architecture

```mermaid
flowchart LR
    User --> Web[Next.js dashboard]
    Web --> API[FastAPI backend]
    API --> DB[(PostgreSQL 16 + pgvector)]
    API -. planned .-> LLM[Gemini / Groq / OpenAI]
    API -. planned .-> EMB[MiniLM embeddings]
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

The Postgres test is opt-in (`RUN_DB_TESTS=1`) because it drops the `vector` extension.
Point it only at a throwaway database. CI always runs it.

## Folders

| Folder | What is in it |
|---|---|
| `backend/` | FastAPI app, migrations, tests |
| `frontend/` | Next.js dashboard |
| `eval/` | Evaluation datasets and reports (planned) |
| `scripts/` | Demo data (planned) |
| `sdk/python/` | Python SDK (planned) |
| `docs/` | Learning notes |
