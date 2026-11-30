"""Try live fact extraction. Needs an LLM key in .env, but no database.

backend/.venv/Scripts/python scripts/try_extraction.py "Server A moved to Python 3.12 yesterday"
"""

import asyncio
import sys

import httpx
from app.core.config import get_settings
from app.schemas.ingestion import IngestRequest
from app.services.extraction.extractor import extract_facts
from app.services.extraction.predicates import STARTER_PREDICATES
from app.services.llm.provider import LLMError, create_provider


async def main(text: str) -> None:
    known = {name: cardinality for name, cardinality, _ in STARTER_PREDICATES}
    async with httpx.AsyncClient(timeout=60) as client:
        provider = create_provider(get_settings(), client)
        facts = await extract_facts(provider, IngestRequest(text=text), known)
    sys.stdout.buffer.write(facts.model_dump_json(indent=2).encode() + b"\n")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit('usage: try_extraction.py "some text"')
    try:
        asyncio.run(main(sys.argv[1]))
    except LLMError as error:
        sys.exit(f"Extraction failed: {error}")
