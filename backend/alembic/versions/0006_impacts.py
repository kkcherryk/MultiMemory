"""Impact alerts. Drops entity_edges, because depends_on memories already say it, with dates.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | None = None
depends_on: str | None = None

OLD_ACTIONS = "'REPLACE', 'UPDATE', 'COEXIST', 'REJECT', 'MERGE', 'FLAG_FOR_REVIEW'"


def set_actions(names: str) -> None:
    op.drop_constraint("ck_decisions_action", "decisions")
    op.create_check_constraint("ck_decisions_action", "decisions", f"action IN ({names})")


def upgrade() -> None:
    op.drop_table("entity_edges")
    op.create_index("ix_memories_object", "memories", ["workspace_id", "object_entity_id"])
    set_actions(f"{OLD_ACTIONS}, 'CASCADE', 'IMPACT'")
    op.create_table(
        "impacts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("cause_memory_id", sa.Uuid(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("path", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("memory_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.Text(), server_default="open", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.UniqueConstraint("cause_memory_id", "entity_id", name="uq_impacts"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "cause_memory_id"],
            ["memories.workspace_id", "memories.id"],
            name="fk_impacts_cause",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "entity_id"],
            ["entities.workspace_id", "entities.id"],
            name="fk_impacts_entity",
        ),
        sa.CheckConstraint("status IN ('open', 'cleared')", name="ck_impacts_status"),
        sa.CheckConstraint("ends_at > starts_at", name="ck_impacts_window"),
    )
    op.create_index("ix_impacts_entity", "impacts", ["workspace_id", "entity_id"])


def downgrade() -> None:
    op.drop_table("impacts")
    # The older version does not know these actions.
    op.execute("DELETE FROM decisions WHERE action IN ('CASCADE', 'IMPACT')")
    set_actions(OLD_ACTIONS)
    op.drop_index("ix_memories_object", "memories")
    op.create_table(
        "entity_edges",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("from_entity_id", sa.Uuid(), nullable=False),
        sa.Column("to_entity_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("from_entity_id", "to_entity_id", "type", name="uq_entity_edges"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "from_entity_id"],
            ["entities.workspace_id", "entities.id"],
            name="fk_entity_edges_from",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "to_entity_id"],
            ["entities.workspace_id", "entities.id"],
            name="fk_entity_edges_to",
        ),
        sa.CheckConstraint("from_entity_id <> to_entity_id", name="ck_entity_edges_not_self"),
        sa.CheckConstraint("type IN ('depends_on')", name="ck_entity_edges_type"),
    )
    op.create_index("ix_entity_edges_to", "entity_edges", ["to_entity_id"])
