"""Which decisions become webhook events, and putting them in the outbox."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.memory import Decision
from app.models.webhook import Webhook, WebhookDelivery

# What a webhook can ask for. "ping" is only sent by the test button.
EVENTS = ("conflict.created", "memory.flagged", "conflict.resolved", "dependency.changed")


def event_for(decision: Decision) -> str | None:
    """Only what someone should act on, not every ordinary decision."""
    if decision.action == "FLAG_FOR_REVIEW":
        return "memory.flagged" if decision.method == "human" else "conflict.created"
    if decision.method == "human":
        return "conflict.resolved"  # a human answered in the conflicts inbox
    if decision.action in ("CASCADE", "IMPACT"):
        return "dependency.changed"  # something this depends on was retired or changed
    return None


def payload(event_id: UUID, event: str, workspace_id: UUID, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(event_id),
        "type": event,
        "created_at": datetime.now(UTC).isoformat(),
        "workspace_id": str(workspace_id),
        "data": data,
    }


def decision_data(decision: Decision) -> dict[str, Any]:
    return {
        "decision_id": str(decision.id),
        "memory_id": str(decision.new_memory_id),
        "candidate_memory_ids": [str(c) for c in decision.candidate_memory_ids],
        "action": decision.action,
        "method": decision.method,
        "explanation": decision.explanation,
    }


async def queue(
    session: AsyncSession, webhook: Webhook, event: str, data: dict[str, Any]
) -> WebhookDelivery:
    event_id = uuid4()
    delivery = WebhookDelivery(
        webhook_id=webhook.id,
        event_id=event_id,
        event_type=event,
        payload=payload(event_id, event, webhook.workspace_id, data),
    )
    session.add(delivery)
    await session.flush()
    return delivery


async def queue_for_decision(session: AsyncSession, decision: Decision) -> None:
    """Runs inside the decision's own transaction: both are saved, or neither."""
    event = event_for(decision)
    if event is None:
        return
    hooks = await session.scalars(
        select(Webhook).where(
            Webhook.workspace_id == decision.workspace_id, Webhook.events.contains([event])
        )
    )
    for hook in hooks:
        await queue(session, hook, event, decision_data(decision))
