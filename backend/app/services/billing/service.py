"""Changing plans: starting a checkout, cancelling, and the provider's webhook."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.billing import BillingEvent, Subscription
from app.services.billing.plans import PlanName
from app.services.billing.provider import BillingProvider, BillingStateError, Checkout

OPEN = ("created", "active", "pending")


async def start_checkout(
    session: AsyncSession,
    provider: BillingProvider,
    workspace_id: UUID,
    plan: PlanName,
    plan_id: str,
) -> Checkout:
    current = await session.get(Subscription, workspace_id, with_for_update=True)
    if current is not None and current.status in ("active", "pending"):
        raise BillingStateError(
            "This workspace already pays for a plan. Cancel it first: it stays until the month"
            " ends, and then you can choose another."
        )
    checkout = await provider.start(plan_id, str(workspace_id), plan)
    if current is not None:
        await session.delete(current)  # an unpaid or ended one: the new one replaces it
        await session.flush()
    session.add(
        Subscription(
            workspace_id=workspace_id,
            plan=plan,
            status="created",  # becomes active when the provider says it is paid
            provider=provider.name,
            provider_subscription_id=checkout.subscription_id,
        )
    )
    await session.flush()
    return checkout


async def cancel(session: AsyncSession, provider: BillingProvider, workspace_id: UUID) -> None:
    current = await session.get(Subscription, workspace_id, with_for_update=True)
    if current is None or current.status not in OPEN:
        raise BillingStateError("This workspace has no paid plan to cancel.")
    await provider.cancel(current.provider_subscription_id)
    # The provider confirms with a webhook; until the paid month ends the plan stays.


async def handle_webhook(
    session: AsyncSession,
    provider: BillingProvider,
    body: bytes,
    headers: dict[str, str],
    now: datetime,
) -> str:
    """Returns what happened, for the log. Raises BillingSignatureError for forged events."""
    update = provider.read_webhook(body, headers)
    if update is None:
        return "ignored"
    # Each event once: a second copy of the same event changes nothing.
    first = await session.scalar(
        insert(BillingEvent)
        .values(provider=provider.name, event_id=update.event_id, event_type=update.event_type)
        .on_conflict_do_nothing()
        .returning(BillingEvent.event_id)
    )
    if first is None:
        return "repeat"
    row = await session.scalar(
        select(Subscription)
        .where(
            Subscription.provider == provider.name,
            Subscription.provider_subscription_id == update.subscription_id,
        )
        .with_for_update()
    )
    if row is None:
        return "unknown subscription"  # for example one replaced by a newer checkout
    row.status = update.status
    if update.current_period_end is not None:
        row.current_period_end = update.current_period_end
    row.updated_at = now
    return update.status
