# MultiMemory API guide

MultiMemory is a memory API for AI agents and chatbots that keeps memory **correct over time**. You
send it facts and questions. It decides whether a new fact replaces, refines, coexists with or
contradicts what it knows, keeps the history, and answers with evidence.

The full reference of every endpoint, with every field, is generated from the code: open
`http://127.0.0.1:8000/docs` while the API runs (`docker compose up`).

## 1. Quickstart (5 minutes)

1. Start MultiMemory: `docker compose up`
2. Open http://localhost:3000 and create an account. You get a private workspace.
3. Make an API key: **Settings, API keys, Make a key**. Copy it: it is shown once.
4. Install the Python SDK and teach it something:

```powershell
pip install -e sdk/python
$env:MULTIMEMORY_API_KEY = "mmk_..."
```

```python
from multimemory import Client

# Reads MULTIMEMORY_API_KEY, and MULTIMEMORY_API_URL (default http://127.0.0.1:8000).
memory = Client()

memory.add("Server A uses Python 3.10", source_type="document")
[fact] = memory.add("Server A was migrated to Python 3.12", source_type="system_log")
print(fact["action"], fact["explanation"])
# REPLACE  Replaced: the new fact is newer and from system_log ...

answer = memory.query("Which Python does Server A use?")
print(answer["text"])  # 3.12 ... Previously 3.10.
print(answer["citations"])  # the numbered facts the answer used

print(memory.timeline("Server A", predicate="uses_python_version"))
```

## 2. Logging in and keys

Every endpoint except `/health` and the `/auth/*` login endpoints needs
`Authorization: Bearer <token>`. The token is one of these:

| Token | For | How long it works |
|---|---|---|
| API key (`mmk_...`) | Programs: the SDK, the MCP server, scripts | Until revoked |
| Access token (a JWT from `/auth/login`) | People, through the dashboard | 15 minutes, renewed with the refresh token |

- An API key belongs to one workspace. A **read** key can ask but not teach; a **write** key can do
  both. Only owners and admins make keys.
- A person in several workspaces chooses one with the header `X-Workspace-Id`. Without it, their
  first workspace is used. Nobody can choose a workspace they are not a member of.

| Role | Can |
|---|---|
| member | Read, teach, ask, settle conflicts |
| admin | Also manage members, API keys, webhooks and source trust |
| owner | Also make or remove owners |

## 3. Endpoints by task

| Task | Endpoint | SDK |
|---|---|---|
| Teach a text | `POST /ingest` | `add(text, source_type=, at=, context=)` |
| Teach up to 50 texts | `POST /ingest/batch` (JSON or CSV) | `add_batch(items)` |
| Teach up to 1,000 texts without waiting | `POST /ingest/batch/background` → 202 and a job | |
| How a background job went | `GET /jobs/{id}`, `GET /jobs` | |
| Ask, about now or any time | `POST /query` | `query(question, at=, context=)` |
| What is true about X now | `GET /entities/{id}/now` | `what_is_true("Server A")` |
| History of X | `GET /entities/{id}/timeline` | `timeline("Server A", predicate=)` |
| Stored facts | `GET /memories` | `memories(status="active")` |
| Why something was decided | `GET /decisions` | |
| The graph | `GET /graph` | |
| What waits for a human | `GET /conflicts` | `conflicts()` |
| Settle a conflict | `POST /conflicts/{memory_id}/resolve` | `resolve(memory_id, "reject", "reason")` |
| Say a fact is wrong | `POST /memories/{id}/flag` | `flag(memory_id, "reason")` |
| Trust of sources | `GET /sources`, `PATCH /sources/{id}` | |
| Members, keys, webhooks | `/members`, `/api-keys`, `/webhooks` | |

**Background jobs.** `/ingest/batch/background` takes the same JSON or CSV, answers at once with a
job (`status` is `queued`), and the worker teaches the rows in order. `GET /jobs/{id}` shows
`running`, then `done` with the same `result` that `/ingest/batch` would have given, or `failed`
with the reason. A job whose worker stopped is taken up again; a text taught twice is merged as a
duplicate, so that is safe.

**Answers are cached** while nothing in the workspace changes: asking the same question twice
costs one LLM call. Any new fact, resolved conflict or trust change makes the next answer fresh.

**Times.** Every time needs a timezone (`2026-11-14T12:00:00+05:30`), or "yesterday" would be
ambiguous. A text's `timestamp` is when it was written; the facts inside it can be about other times
("last March"), and MultiMemory works those out.

**Sources and trust.** `source_type` is `user_chat`, `document`, `system_log`, `api` or `web`. It sets
how far a new source is trusted. A weak source cannot overrule a strong one.

**Context.** `context={"setting": "work"}` keeps facts that are only true somewhere apart: "Python at
college, JavaScript at work" are both true.

## 4. Errors

Every error has the same shape. The message never repeats what you sent, because it can be private.

```json
{"error": {"code": "forbidden", "message": "This API key may only read.", "details": [], "request_id": "8c1f..."}}
```

| Status | Code | SDK exception | Meaning |
|---|---|---|---|
| 401 | `unauthorized` | `AuthenticationError` | No token, a wrong one, or an expired login |
| 402 | `plan_limit` | `PlanLimitError` | The plan's monthly limit is used up (see below) |
| 403 | `forbidden` | `PermissionDeniedError` | Not allowed: a read key, a member role, another workspace |
| 404 | `not_found` | `NotFoundError` | Not in this workspace |
| 409 | `changed`, `account_problem` | `ConflictError` | Someone changed it first, or an account rule |
| 422 | `invalid_request`, `bad_webhook` | `InvalidRequestError` | A rule of the request is broken |
| 429 | `rate_limited` | `RateLimitError` | Too many requests a minute; wait `Retry-After` seconds |
| 502, 503 | `llm_*`, `database_unavailable` | `ServiceUnavailableError` | Try again later |

### Plans and limits

Each workspace has a plan. Monthly counts start again on the 1st (UTC). The Billing page and
`GET /billing` show the plan and what was used.

| | Free | Pro (₹1,499/month) | Team (₹4,999/month) |
|---|---|---|---|
| Texts taught a month (`/ingest`; each batch row counts) | 500 | 10,000 | 50,000 |
| Questions a month (`/query`) | 1,000 | 20,000 | 100,000 |
| LLM tokens a month | 1,000,000 | 20,000,000 | 100,000,000 |
| Stored facts | 2,000 | 50,000 | 250,000 |
| Members | 3 | 5 | 25 |
| Requests a minute, per key or person | 60 | 300 | 1,200 |

Every answer carries `X-RateLimit-Limit` and `X-RateLimit-Remaining`. Logging in is limited
separately: 10 tries per email and 50 per network address every 15 minutes.

Only an owner changes the plan: `POST /billing/checkout {"plan": "pro"}` returns Razorpay's payment
page, and the plan changes when Razorpay confirms the payment. `POST /billing/cancel` cancels at the
end of the paid month.

## 5. Webhooks

A webhook tells your app when something needs attention, so you do not have to ask again and again.
Owners and admins add them in the API:

```http
POST /webhooks
{"url": "https://your-app.example.com/multimemory", "events": ["conflict.created", "memory.flagged"]}
```

The answer has a `secret` (`whsec_...`), shown once.

| Event | When |
|---|---|
| `conflict.created` | A fact could not be settled and waits in the conflicts inbox |
| `memory.flagged` | Someone said a fact is wrong |
| `conflict.resolved` | A human settled a conflict |
| `dependency.changed` | Something a fact depends on was retired or changed |
| `ping` | Sent by `POST /webhooks/{id}/test` |

Each event is a POST with a JSON body:

```json
{"id": "6a3f...", "type": "conflict.created", "created_at": "2026-12-09T10:15:00+00:00",
 "workspace_id": "...", "data": {"memory_id": "...", "action": "FLAG_FOR_REVIEW", "explanation": "..."}}
```

**Check the signature before you trust an event.** The header
`MultiMemory-Signature: t=<unix time>,v1=<hex>` is HMAC-SHA256 with your secret over `"<t>.<body>"`:

```python
from multimemory import verify_webhook

body = await request.body()  # the raw bytes, before parsing the JSON
if not verify_webhook(body, request.headers.get("MultiMemory-Signature", ""), SECRET):
    return Response(status_code=400)
```

- Answer with any 2xx within 10 seconds. Otherwise the event is sent again after 1, 5, 30, 120 and
  720 minutes, and then given up.
- An event can arrive twice. Skip one whose `id` you have already seen.
- `GET /webhooks/{id}/deliveries` shows the last 50 events and how sending each went.
- Webhook URLs must be public `https` addresses. Private addresses such as `127.0.0.1`, `10.x.x.x` or
  `169.254.169.254` are refused. For local development only, set `WEBHOOK_ALLOW_PRIVATE=true`.

## 6. Use it from an AI agent

**MCP.** AI apps that speak the Model Context Protocol use the `multimemory-mcp` server. See "Use it
from an AI agent" in the README.

**Your own agent.** Give the agent two tools, one to remember and one to recall. The example
[sdk/python/examples/agent_tools.py](../sdk/python/examples/agent_tools.py) shows them as plain
functions and as LangChain tools. The important rules for the agent:

- Remember what the user says, with `source_type="user_chat"`. Remember what tools and logs report
  with `system_log` or `api`, so they are trusted more.
- Ask MultiMemory before answering from memory, and only say what the answer says. It says "I don't
  know" when it does not know, and the agent should too.
