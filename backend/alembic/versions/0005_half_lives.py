"""Give the starter predicates a half-life in days.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | None = None
depends_on: str | None = None

# A copy on purpose: a migration must not change when the application code changes later.
HALF_LIVES = {
    "has_status": 30,
    "has_ip_address": 180,
    "uses_python_version": 365,
    "works_at": 730,
    "has_role": 730,
    "lives_in": 1095,
}


def upgrade() -> None:
    op.create_check_constraint("ck_predicates_decay", "predicate_registry", "default_decay > 0")
    update = sa.text(
        "UPDATE predicate_registry SET default_decay = :days"
        " WHERE name = :name AND reviewed AND default_decay IS NULL"
    )
    for name, days in HALF_LIVES.items():
        op.execute(update.bindparams(name=name, days=float(days)))


def downgrade() -> None:
    # The values stay: they may have been edited, and the old code ignores them.
    op.drop_constraint("ck_predicates_decay", "predicate_registry")
