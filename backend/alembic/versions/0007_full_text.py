"""Keyword search. Postgres keeps the column up to date by itself.

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # The fact itself weighs more (A) than the text it came from (D), which may hold other facts.
    op.execute(
        """
        ALTER TABLE memories ADD COLUMN search_text tsvector GENERATED ALWAYS AS (
            setweight(
                to_tsvector('english', replace(predicate, '_', ' ') || ' ' || object_value), 'A'
            )
            || setweight(to_tsvector('english', raw_text), 'D')
        ) STORED
        """
    )
    op.create_index("ix_memories_search", "memories", ["search_text"], postgresql_using="gin")


def downgrade() -> None:
    op.drop_index("ix_memories_search", "memories")
    op.drop_column("memories", "search_text")
