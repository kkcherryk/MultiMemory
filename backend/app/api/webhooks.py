"""Webhooks of the workspace. Owners and admins only: a webhook sends this workspace's facts out."""

from uuid import UUID

from fastapi import APIRouter, Response

from app.api.deps import AdminWorkspace, Shared, Who
from app.core.config import get_settings
from app.schemas.webhooks import DeliveryOut, NewWebhook, WebhookCreated, WebhookOut
from app.services.webhooks import service

router = APIRouter(tags=["webhooks"])


@router.get("/webhooks")
async def list_webhooks(workspace: AdminWorkspace, services: Shared) -> list[WebhookOut]:
    async with services.sessions() as session:
        rows = await service.list_all(session, workspace)
        return [WebhookOut.model_validate(row) for row in rows]


@router.post("/webhooks", status_code=201)
async def create_webhook(
    body: NewWebhook, workspace: AdminWorkspace, caller: Who, services: Shared
) -> WebhookCreated:
    """The secret is in this answer only. Use it to check the MultiMemory-Signature header."""
    allow = get_settings().webhook_allow_private
    async with services.sessions.begin() as session:
        hook = await service.create(
            session, workspace, caller.user_id, body.url, list(body.events), allow
        )
        return WebhookCreated(**WebhookOut.model_validate(hook).model_dump(), secret=hook.secret)


@router.delete("/webhooks/{webhook_id}", status_code=204)
async def delete_webhook(webhook_id: UUID, workspace: AdminWorkspace, services: Shared) -> Response:
    async with services.sessions.begin() as session:
        await service.delete(session, workspace, webhook_id)
    return Response(status_code=204)


@router.post("/webhooks/{webhook_id}/test", status_code=202)
async def test_webhook(
    webhook_id: UUID, workspace: AdminWorkspace, services: Shared
) -> DeliveryOut:
    """Queues a "ping" event. Its result shows up in the deliveries within seconds."""
    async with services.sessions.begin() as session:
        return DeliveryOut.model_validate(await service.ping(session, workspace, webhook_id))


@router.get("/webhooks/{webhook_id}/deliveries")
async def list_deliveries(
    webhook_id: UUID, workspace: AdminWorkspace, services: Shared
) -> list[DeliveryOut]:
    """The latest 50 events, newest first, and how sending each one went."""
    async with services.sessions() as session:
        rows = await service.deliveries(session, workspace, webhook_id)
        return [DeliveryOut.model_validate(row) for row in rows]
