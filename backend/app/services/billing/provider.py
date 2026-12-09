"""Payment providers behind one small interface. Razorpay today; Stripe would be one more class.

MultiMemory never sees card or bank details. Checkout opens the provider's own payment page, and the
provider tells us the result through a signed webhook.
"""

import base64
import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

RAZORPAY_API = "https://api.razorpay.com/v1"
# Razorpay's subscription statuses, in our words (see models/billing.py).
STATUSES = {
    "created": "created",
    "authenticated": "created",  # the payment method is set up, the first payment is not done
    "active": "active",
    "pending": "pending",  # a payment failed and is being retried
    "halted": "halted",  # retries ran out
    "paused": "halted",
    "cancelled": "cancelled",
    "completed": "completed",
    "expired": "completed",
}


class BillingError(Exception):
    """503 when billing is not set up or the provider fails. The message is safe to show."""


class BillingStateError(Exception):
    """409: not possible now, for example paying twice. The message is safe to show."""


class BillingSignatureError(Exception):
    """400: a webhook whose signature is wrong. It is ignored."""


@dataclass(frozen=True)
class Checkout:
    subscription_id: str
    url: str  # the provider's payment page


@dataclass(frozen=True)
class SubscriptionUpdate:
    event_id: str
    event_type: str
    subscription_id: str
    status: str  # one of ours
    current_period_end: datetime | None


class BillingProvider(Protocol):
    name: str

    async def start(self, plan_id: str, workspace_id: str, plan: str) -> Checkout: ...

    async def cancel(self, subscription_id: str) -> None: ...

    def read_webhook(self, body: bytes, headers: dict[str, str]) -> SubscriptionUpdate | None: ...


class Razorpay:
    name = "razorpay"

    def __init__(
        self, client: httpx.AsyncClient, key_id: str, key_secret: str, webhook_secret: str
    ) -> None:
        self._client = client
        token = base64.b64encode(f"{key_id}:{key_secret}".encode()).decode()
        self._headers = {"authorization": f"Basic {token}"}
        self._webhook_secret = webhook_secret

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._client.post(
                RAZORPAY_API + path, json=body, headers=self._headers, timeout=20
            )
        except httpx.HTTPError as error:
            raise BillingError("The payment provider cannot be reached. Try again.") from error
        if not response.is_success:
            # Razorpay's own error text can contain account details, so it is only logged by code.
            raise BillingError(
                f"The payment provider refused the request ({response.status_code})."
            )
        data: dict[str, Any] = response.json()
        return data

    async def start(self, plan_id: str, workspace_id: str, plan: str) -> Checkout:
        data = await self._post(
            "/subscriptions",
            {
                "plan_id": plan_id,
                "total_count": 120,  # monthly, for up to 10 years or until cancelled
                "quantity": 1,
                "customer_notify": 1,
                "notes": {"workspace_id": workspace_id, "plan": plan},
            },
        )
        return Checkout(subscription_id=str(data["id"]), url=str(data["short_url"]))

    async def cancel(self, subscription_id: str) -> None:
        # At the end of the paid month, so the customer keeps what they paid for.
        await self._post(f"/subscriptions/{subscription_id}/cancel", {"cancel_at_cycle_end": 1})

    def read_webhook(self, body: bytes, headers: dict[str, str]) -> SubscriptionUpdate | None:
        """Checks the signature first. None for events that are not about subscriptions."""
        expected = hmac.new(self._webhook_secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, headers.get("x-razorpay-signature", "")):
            raise BillingSignatureError("The payment webhook's signature is wrong.")
        data = httpx.Response(200, content=body).json()
        event = str(data.get("event", ""))
        entity = (data.get("payload", {}).get("subscription") or {}).get("entity")
        if not event.startswith("subscription.") or not isinstance(entity, dict):
            return None
        end = entity.get("current_end")
        return SubscriptionUpdate(
            # Razorpay sends the id in a header; the same event sent again has the same id.
            event_id=headers.get("x-razorpay-event-id") or f"{entity['id']}:{event}:{end}",
            event_type=event,
            subscription_id=str(entity["id"]),
            status=STATUSES.get(str(entity.get("status")), "halted"),
            current_period_end=datetime.fromtimestamp(end, UTC) if end else None,
        )
