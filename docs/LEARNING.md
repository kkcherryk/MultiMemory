# Learning notes

## Module 0: Project setup

### What it does

It is the foundation. Three programs start together and can talk to each other:

```
Browser -> Next.js (3000) -> FastAPI (8000) -> PostgreSQL + pgvector (5432)
```

There is no LLM and no RAG yet. This module only proves that the parts connect.

### What happens on `docker compose up`

1. `db` starts. Compose waits until Postgres accepts connections.
2. `migrate` runs `alembic upgrade head`, which enables pgvector, then exits.
3. `backend` starts only if the migration succeeded.
4. `frontend` starts only when `/health` returns 200.
5. Opening the page makes the Next.js server call `/health` and show the result.

### Key files

| File | Job |
|---|---|
| `backend/app/core/config.py` | Reads and validates every setting |
| `backend/app/core/db.py` | Creates the database engine (connection pool) |
| `backend/app/core/logging.py` | Prints logs as JSON |
| `backend/app/api/health.py` | The `/health` endpoint |
| `backend/app/main.py` | Builds the app; startup and shutdown |
| `backend/alembic/` | Database version history |
| `frontend/src/lib/health.ts` | Calls the backend |
| `frontend/src/components/system-status.tsx` | Shows the result |
| `docker-compose.yml` | Runs everything together |
| `.github/workflows/ci.yml` | Checks every push |

### Decisions and why

- **One database.** Facts, edges and vectors share Postgres, so one transaction can save all of
  them or none. With a separate vector database, one save could succeed and the other fail.
- **Settings are validated at startup.** A missing password stops the app immediately.
  `SecretStr` hides the password if settings are printed.
- **`/health` queries the database.** An API that is running but has no database is not healthy.
  It returns 503 so Docker and hosting platforms can tell.
- **Migrations are a separate step.** If every API copy migrated on startup, several copies could
  try at the same time.
- **Next.js calls the API from its server.** The browser does not need the API address, and we
  do not need CORS yet.
- **Database tests use real Postgres.** SQLite has no pgvector, so passing there proves little.
- **Ruff only.** It lints and formats, so Black is not needed.
- **Next.js 16, not 14.** Version 14 no longer receives security fixes.
- **The page checks the shape of the reply.** During testing another program was on port 8000 and
  the page first called it reachable. TypeScript types vanish at runtime, so outside data must be
  checked.
- **JSON logs.** Hosting platforms can filter by field, for example all errors.

### Interview questions

**1. Why PostgreSQL with pgvector instead of Pinecone and Neo4j?**
A memory needs its facts, links and embedding saved together, and one Postgres transaction
guarantees that. Our graph is small, so an edges table is enough. At very large vector counts or
with deep graph queries, I would measure and reconsider.

**2. What happens if the database goes down while the API is running?**
The API keeps running, but `/health` returns 503 with `database: down`. `pool_pre_ping` checks a
pooled connection before using it and replaces dead ones, so the API recovers when Postgres
returns. One test connects to a closed port with the real driver to prove the 503.

**3. Why Alembic instead of creating tables when the app starts?**
`create_all` creates missing tables but does not change existing ones. Alembic stores each change
as an ordered file, so every database can move to the same version and, when the change is
reversible, move back. CI tests upgrade, downgrade and upgrade again.
