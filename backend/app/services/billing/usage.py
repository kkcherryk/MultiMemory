"""How much a workspace used this month, and whether its plan allows more.

Counters are added only after a request succeeded, and checked before the next one starts. Two
requests at the same moment can therefore both pass at the very edge of a limit, going a little
over. That is the usual trade: an exact check would make every request wait for the others.
"""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.account import Membership
from app.models.billing import Subscription, UsageCounter
from app.models.memory import Memory
from app.services.billing.plans import PLANS, Metric, Plan
from app.services.llm.provider import counting_tokens

# Statuses in which a paid plan counts. "pending" means a payment is being retried: the customer
# keeps the plan meanwhile. A cancelled plan counts until the paid month ends.
KEEPS_PLAN = ("active", "pending")
METRIC_WORDS = {"ingests": "texts taught", "queries": "questions", "llm_tokens": "LLM tokens"}


class PlanLimitError(Exception):
    """402: the plan's limit is reached. The message says which, and what to do."""


def month_of(now: datetime) -> date:
    return now.astimezone(UTC).date().replace(day=1)


async def plan_of(session: AsyncSession, workspace_id: UUID, now: datetime) -> Plan:
    row = await session.get(Subscription, workspace_id)
    if row is None:
        return PLANS["free"]
    paid_until = row.current_period_end
    if row.status in KEEPS_PLAN or (
        row.status == "cancelled" and paid_until is not None and paid_until > now
    ):
        return PLANS[row.plan]  # type: ignore[index]  # the database checks the name
    return PLANS["free"]


async def used(session: AsyncSession, workspace_id: UUID, now: datetime) -> dict[str, int]:
    rows = await session.execute(
        select(UsageCounter.metric, UsageCounter.count).where(
            UsageCounter.workspace_id == workspace_id, UsageCounter.month == month_of(now)
        )
    )
    return {metric: count for metric, count in rows.tuples()}


async def add(
    session: AsyncSession, workspace_id: UUID, metric: Metric, amount: int, now: datetime
) -> None:
    if amount <= 0:
        return
    statement = insert(UsageCounter).values(
        workspace_id=workspace_id, month=month_of(now), metric=metric, count=amount
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=["workspace_id", "month", "metric"],
            set_={"count": UsageCounter.count + amount},
        )
    )


async def memory_count(session: AsyncSession, workspace_id: UUID) -> int:
    found = await session.scalar(
        select(func.count()).select_from(Memory).where(Memory.workspace_id == workspace_id)
    )
    return int(found or 0)


async def member_count(session: AsyncSession, workspace_id: UUID) -> int:
    found = await session.scalar(
        select(func.count()).select_from(Membership).where(Membership.workspace_id == workspace_id)
    )
    return int(found or 0)


def _over(what: str, limit: int, plan: Plan) -> PlanLimitError:
    advice = "Upgrade on the Billing page" if plan.name != "team" else "Contact us for more"
    return PlanLimitError(
        f"The {plan.title} plan allows {limit:,} {what}, and this workspace has reached it. "
        f"{advice}."
    )


async def check(
    session: AsyncSession, workspace_id: UUID, metric: Metric, amount: int, now: datetime
) -> None:
    """Raises PlanLimitError if `amount` more would go over a monthly limit, or if the workspace
    is out of LLM tokens or (for teaching) out of room for facts."""
    plan = await plan_of(session, workspace_id, now)
    counts = await used(session, workspace_id, now)
    limit = plan.limit(metric)
    if limit is not None and counts.get(metric, 0) + amount > limit:
        raise _over(f"{METRIC_WORDS[metric]} a month", limit, plan)
    tokens = plan.llm_tokens
    if tokens is not None and counts.get("llm_tokens", 0) >= tokens:
        raise _over("LLM tokens a month", tokens, plan)
    if metric == "ingests" and plan.memories is not None:
        if await memory_count(session, workspace_id) >= plan.memories:
            raise _over("stored facts", plan.memories, plan)


async def check_members(session: AsyncSession, workspace_id: UUID, now: datetime) -> None:
    plan = await plan_of(session, workspace_id, now)
    if plan.members is not None and await member_count(session, workspace_id) >= plan.members:
        raise _over("members", plan.members, plan)


@asynccontextmanager
async def metered(
    sessions: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    metric: Metric,
    amount: int,
    now: datetime,
) -> AsyncIterator[None]:
    """Checks the plan first; afterwards counts the request (if it worked) and the LLM tokens it
    used (always: the LLM was used either way)."""
    async with sessions() as session:
        await check(session, workspace_id, metric, amount, now)
    succeeded = False
    with counting_tokens() as tokens:
        try:
            yield
            succeeded = True
        finally:
            async with sessions.begin() as session:
                if succeeded:
                    await add(session, workspace_id, metric, amount, now)
                await add(session, workspace_id, "llm_tokens", sum(tokens), now)


class Meter:
    """What the endpoints use, so tests without a database can swap it for a no-op."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    def __call__(
        self, workspace_id: UUID, metric: Metric, amount: int = 1
    ) -> AbstractAsyncContextManager[None]:
        from app.services.auth.secrets import utc_now

        return metered(self._sessions, workspace_id, metric, amount, utc_now())
