"""What each plan allows. In code, not the database: a change is reviewed and tested like code.

Monthly limits reset on the 1st of each month (UTC). `None` means no limit.
"""

from dataclasses import dataclass
from typing import Literal

PlanName = Literal["free", "pro", "team"]
Metric = Literal["ingests", "queries", "llm_tokens"]


@dataclass(frozen=True)
class Plan:
    name: PlanName
    title: str
    price_inr: int  # per month, in rupees; 0 for free
    ingests: int | None  # texts taught per month (one row of a batch counts as one)
    queries: int | None  # questions per month
    llm_tokens: int | None  # tokens the LLM used for this workspace per month
    memories: int | None  # facts stored at any time
    members: int | None
    per_minute: int  # requests per minute for each key or person

    def limit(self, metric: Metric) -> int | None:
        limits: dict[str, int | None] = {
            "ingests": self.ingests,
            "queries": self.queries,
            "llm_tokens": self.llm_tokens,
        }
        return limits[metric]


PLANS: dict[PlanName, Plan] = {
    "free": Plan("free", "Free", 0, 500, 1_000, 1_000_000, 2_000, 3, 60),
    "pro": Plan("pro", "Pro", 1_499, 10_000, 20_000, 20_000_000, 50_000, 5, 300),
    "team": Plan("team", "Team", 4_999, 50_000, 100_000, 100_000_000, 250_000, 25, 1_200),
}
PAID: tuple[PlanName, ...] = ("pro", "team")
