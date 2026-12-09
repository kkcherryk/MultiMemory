# multimemory (Python SDK)

The Python client for MultiMemory, a conflict-aware, time-aware memory API for AI agents and chatbots.

```powershell
pip install -e sdk/python      # from the repository; not on PyPI yet
```

```python
from multimemory import Client

memory = Client(api_key="mmk_...", base_url="http://127.0.0.1:8000")
# or set MULTIMEMORY_API_KEY and MULTIMEMORY_API_URL, then: memory = Client()

memory.add("Server A uses Python 3.10", source_type="document")
memory.add("Server A was migrated to Python 3.12", source_type="system_log")

memory.query("Which Python does Server A use?")["text"]  # 3.12, previously 3.10, with evidence
memory.what_is_true("Server A")  # everything true now, without an LLM
memory.timeline("Server A", predicate="uses_python_version")
memory.conflicts()  # what waits for a human
```

For asyncio code, `AsyncClient` has the same methods: `await memory.add(...)`.

Errors are exceptions you can catch by kind: `AuthenticationError`, `PermissionDeniedError`,
`NotFoundError`, `ConflictError`, `InvalidRequestError` and `ServiceUnavailableError`, all
subclasses of `MultiMemoryError`, with `.status`, `.code` and `.request_id`.

Check webhook events with `verify_webhook(body, signature_header, secret)`.

More: [docs/API.md](../../docs/API.md). An agent example: [examples/agent_tools.py](examples/agent_tools.py).
