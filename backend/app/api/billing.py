"""The plan, usage and payments of the workspace. Only the owner pays or cancels."""

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.deps import Shared, Who, get_caller, rate_limit
from app.core.config import get_settings
from app.models.billing import Subscription
from app.schemas.billing import BillingOut, CheckoutOut, CheckoutRequest, PlanOut, UsageOut
from app.services.auth.accounts import ForbiddenError
from app.services.auth.secrets import utc_now
from app.services.billing import service
from app.services.billing.plans import PLANS
from app.services.billing.provider import BillingError, BillingProvider
from app.services.billing.usage import member_count, memory_count, plan_of, used

router = APIRouter(tags=["billing"])
signed_in = [Depends(get_caller), Depends(rate_limit)]


def _owner(caller: Who) -> None:
    if not caller.at_least("owner"):
        raise ForbiddenError("Only an owner of the workspace can pay or cancel.")


def _provider(services: Shared) -> BillingProvider:
    if services.billing is None:
        raise BillingError("Payments are not set up on this server. Everyone has the free plan.")
    return services.billing


Payments = Annotated[BillingProvider, Depends(_provider)]


@router.get("/billing", dependencies=signed_in)
async def billing(caller: Who, services: Shared) -> BillingOut:
    now = utc_now()
    workspace = caller.workspace_id
    async with services.sessions() as session:
        plan = await plan_of(session, workspace, now)
        counts = await used(session, workspace, now)
        row = await session.get(Subscription, workspace)
        memories = await memory_count(session, workspace)
        members = await member_count(session, workspace)
    usage = [
        UsageOut(what=metric, used=counts.get(metric, 0), limit=plan.limit(metric), monthly=True)
        for metric in ("ingests", "queries", "llm_tokens")
    ]
    usage += [
        UsageOut(what="memories", used=memories, limit=plan.memories, monthly=False),
        UsageOut(what="members", used=members, limit=plan.members, monthly=False),
    ]
    return BillingOut(
        plan=PlanOut(**asdict(plan)),
        status=row.status if row else None,
        current_period_end=row.current_period_end if row else None,
        usage=usage,
        plans=[PlanOut(**asdict(p)) for p in PLANS.values()],
        payments_enabled=services.billing is not None,
    )


@router.post("/billing/checkout", dependencies=signed_in)
async def checkout(
    body: CheckoutRequest, caller: Who, services: Shared, payments: Payments
) -> CheckoutOut:
    """Starts a subscription and returns Razorpay's payment page. The plan changes only when
    Razorpay confirms the payment."""
    _owner(caller)
    settings = get_settings()
    plan_id = settings.razorpay_plan_pro if body.plan == "pro" else settings.razorpay_plan_team
    if not plan_id:
        raise BillingError(f"The {body.plan} plan is not set up in Razorpay yet.")
    async with services.sessions.begin() as session:
        started = await service.start_checkout(
            session, payments, caller.workspace_id, body.plan, plan_id
        )
    return CheckoutOut(url=started.url)


@router.post("/billing/cancel", status_code=202, dependencies=signed_in)
async def cancel(caller: Who, services: Shared, payments: Payments) -> dict[str, str]:
    """Cancels at the end of the paid month. The plan stays until then."""
    _owner(caller)
    async with services.sessions.begin() as session:
        await service.cancel(session, payments, caller.workspace_id)
    return {"status": "cancelling"}


@router.post("/billing/razorpay/webhook", include_in_schema=False)
async def razorpay_webhook(
    request: Request, services: Shared, payments: Payments
) -> dict[str, str]:
    """Called by Razorpay, not by people: no login, but the signature is checked first."""
    body = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}
    async with services.sessions.begin() as session:
        result = await service.handle_webhook(session, payments, body, headers, utc_now())
    return {"result": result}
