"""Adding, listing and removing webhooks. Owners and admins only (checked by the caller)."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.webhook import Webhook, WebhookDelivery
from app.services.store.errors import RecordNotFoundError
from app.services.webhooks.addresses import WebhookError, check_url
from app.services.webhooks.events import queue
from app.services.webhooks.signing import new_secret

MAX_PER_WORKSPACE = 10


async def create(
    session: AsyncSession,
    workspace_id: UUID,
    user_id: UUID | None,
    url: str,
    events: list[str],
    allow_private: bool,
) -> Webhook:
    check_url(url, allow_private)
    count = await session.scalar(
        select(func.count()).select_from(Webhook).where(Webhook.workspace_id == workspace_id)
    )
    if (count or 0) >= MAX_PER_WORKSPACE:
        raise WebhookError(f"A workspace can have at most {MAX_PER_WORKSPACE} webhooks.")
    hook = Webhook(
        workspace_id=workspace_id,
        url=url,
        secret=new_secret(),
        events=sorted(set(events)),
        created_by=user_id,
    )
    session.add(hook)
    await session.flush()
    await session.refresh(hook)
    return hook


async def get(session: AsyncSession, workspace_id: UUID, webhook_id: UUID) -> Webhook:
    hook = await session.get(Webhook, webhook_id)
    if hook is None or hook.workspace_id != workspace_id:
        raise RecordNotFoundError("webhook not found")
    return hook


async def list_all(session: AsyncSession, workspace_id: UUID) -> list[Webhook]:
    rows = await session.scalars(
        select(Webhook).where(Webhook.workspace_id == workspace_id).order_by(Webhook.created_at)
    )
    return list(rows)


async def delete(session: AsyncSession, workspace_id: UUID, webhook_id: UUID) -> None:
    await session.delete(await get(session, workspace_id, webhook_id))
    await session.flush()


async def ping(session: AsyncSession, workspace_id: UUID, webhook_id: UUID) -> WebhookDelivery:
    hook = await get(session, workspace_id, webhook_id)
    return await queue(session, hook, "ping", {"message": "This is a test from MultiMemory."})


async def deliveries(
    session: AsyncSession, workspace_id: UUID, webhook_id: UUID, limit: int = 50
) -> list[WebhookDelivery]:
    await get(session, workspace_id, webhook_id)
    rows = await session.scalars(
        select(WebhookDelivery)
        .where(WebhookDelivery.webhook_id == webhook_id)
        .order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.id)
        .limit(limit)
    )
    return list(rows)
