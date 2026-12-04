"""A human can say that a fact which was flagged as wrong was right after all.

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | None = None
depends_on: str | None = None

OLD = "'REPLACE', 'UPDATE', 'COEXIST', 'REJECT', 'MERGE', 'FLAG_FOR_REVIEW', 'CASCADE', 'IMPACT'"


def set_actions(names: str) -> None:
    op.drop_constraint("ck_decisions_action", "decisions")
    op.create_check_constraint("ck_decisions_action", "decisions", f"action IN ({names})")


def upgrade() -> None:
    set_actions(f"{OLD}, 'RESTORE'")


def downgrade() -> None:
    op.execute("DELETE FROM decisions WHERE action = 'RESTORE'")
    set_actions(OLD)
