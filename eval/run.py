"""The command. See harness/run.py for how to use it."""

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "eval")]

import httpx  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import create_engine  # noqa: E402
from app.services.extraction.embeddings import FastEmbedder  # noqa: E402
from app.services.llm.factory import DEFAULT_MODELS  # noqa: E402
from harness.data import load  # noqa: E402
from harness.replies import (  # noqa: E402
    MissingReplyError,
    QuotaReachedError,
    SavedReplies,
    counting_provider,
)
from harness.report import write_report  # noqa: E402
from harness.run import PROVIDERS, Results, run_all, save  # noqa: E402
from harness.systems import MultiMemory, Rag, System  # noqa: E402

EVAL = ROOT / "eval"
QUOTA_PAUSE = 20 * 60


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "test", "long"], required=True)
    parser.add_argument("--offline", action="store_true", help="only saved replies, no key")
    parser.add_argument("--wait", action="store_true", help="wait for quota and go on")
    parser.add_argument("--only", help="one scenario, without a report")
    parser.add_argument("--provider", choices=["gemini", "groq"], help="only for dev")
    args = parser.parse_args()
    if args.provider and args.split != "dev":
        parser.error("the reported runs always use the same model")
    settings = get_settings()
    name = args.provider or PROVIDERS[args.split]
    model = DEFAULT_MODELS[name]
    scenarios = [s for s in load(args.split) if args.only in (None, s.id)]
    engine = create_engine(settings)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with httpx.AsyncClient(timeout=60) as client:
        provider = None
        if not args.offline:
            secret = settings.gemini_api_key if name == "gemini" else settings.groq_api_key
            if secret is None:
                print(f"Set {name.upper()}_API_KEY in .env, or use --offline")
                return 2
            provider = counting_provider(client, name, secret.get_secret_value(), model)
        path = EVAL / "replies" / f"{model.replace('/', '_')}.jsonl"
        replies = SavedReplies(path, model, provider)
        embedder = FastEmbedder()
        await embedder.embed("warm up")  # loading the model is not the latency of the first text
        systems: list[System] = [
            Rag("naive", "Naive RAG", replies, embedder, careful=False),
            Rag("careful", "Date-aware RAG", replies, embedder, careful=True),
        ]
        if args.split == "long":
            # Reads four times as much. Nearly everything that a story has to offer.
            title = "Date-aware RAG, top 20"
            systems.append(Rag("careful20", title, replies, embedder, careful=True, top_k=20))
        systems.append(MultiMemory(sessions, replies, embedder, settings))
        try:
            while True:
                try:
                    found = await run_all(systems, scenarios, replies.meter)
                    break
                except QuotaReachedError:
                    print("The quota is empty. Nothing is lost: run the same command again.")
                    if not args.wait:
                        return 3
                    # The limit per day is a rolling window, so a little comes back all the time.
                    await asyncio.sleep(QUOTA_PAUSE)
        except MissingReplyError as error:
            print(error)
            return 4
        finally:
            await engine.dispose()
    if args.only:
        for result in found:
            print(result.model_dump_json(indent=1))
        return 0
    results = Results(
        split=args.split,
        model=model,
        rehearsal=False,
        titles={s.name: s.title for s in systems},
        results=found,
    )
    save(results, EVAL / "reports")
    print(write_report(results, EVAL / "reports"))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
