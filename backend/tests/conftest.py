import os

# Safe defaults so unit tests run without a .env file. CI overrides them.
os.environ.setdefault("POSTGRES_USER", "multimemory")
os.environ.setdefault("POSTGRES_PASSWORD", "test-only")
os.environ.setdefault("POSTGRES_DB", "multimemory_test")
