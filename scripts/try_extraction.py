"""Try live fact extraction. Needs an LLM key in .env, but no database.

backend/.venv/Scripts/python scripts/try_extraction.py "Server A moved to Python 3.12 yesterday"
"""

import asyncio
import sys
from datetime import datetime

import httpx
from app.core.config import get_settings
from app.schemas.ingestion import IngestRequest
from app.services.extraction.extractor import extract_facts
from app.services.extraction.predicates import STARTER_PREDICATES
from app.services.extraction.times import resolve_time
from app.services.llm.factory import create_provider
from app.services.llm.provider import LLMError


async def main(text: str) -> None:
    known = {name: cardinality for name, cardinality, _ in STARTER_PREDICATES}
    async with httpx.AsyncClient(timeout=60) as client:
        provider = create_provider(get_settings(), client)
        # This computer's clock and timezone, so "yesterday" means your yesterday.
        request = IngestRequest(text=text, timestamp=datetime.now().astimezone())
        facts = await extract_facts(provider, request, known)
    times = [resolve_time(fact, request.local_timestamp, text) for fact in facts.facts]
    sys.stdout.buffer.write(facts.model_dump_json(indent=2).encode() + b"\n")
    for fact, when in zip(facts.facts, times, strict=True):
        period = (
            f"{when.start} to {when.end} ({when.precision})"
            if when
            else "time not stated"
        )
        print(
            f"{'NOT ' if fact.negated else ''}{fact.predicate} = {fact.object}: {period}"
        )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit('usage: try_extraction.py "some text"')
    try:
        asyncio.run(main(sys.argv[1]))
    except LLMError as error:
        sys.exit(f"Extraction failed: {error}")
