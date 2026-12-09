"""What the billing endpoints accept and return."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class PlanOut(BaseModel):
    name: str
    title: str
    price_inr: int
    ingests: int | None
    queries: int | None
    llm_tokens: int | None
    memories: int | None
    members: int | None
    per_minute: int


class UsageOut(BaseModel):
    what: str  # ingests, queries, llm_tokens, memories, members
    used: int
    limit: int | None
    monthly: bool  # false for memories and members, which are counted at any moment


class BillingOut(BaseModel):
    plan: PlanOut
    status: str | None  # of the paid subscription; None on the free plan
    current_period_end: datetime | None
    usage: list[UsageOut]
    plans: list[PlanOut]
    payments_enabled: bool  # false until Razorpay keys are set


class CheckoutRequest(BaseModel):
    plan: Literal["pro", "team"]


class CheckoutOut(BaseModel):
    url: str  # Razorpay's payment page; open it in the browser
