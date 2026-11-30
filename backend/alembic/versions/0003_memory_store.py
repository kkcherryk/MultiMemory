"""Create the memory store: sources, memories, edges and decisions.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | None = None
depends_on: str | None = None


def time(name: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def time_now(name: str, *, clock: bool = False) -> sa.Column[object]:
    default = sa.func.clock_timestamp() if clock else sa.func.now()
    return sa.Column(name, sa.DateTime(timezone=True), server_default=default, nullable=False)


def uuid(name: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, sa.Uuid(), nullable=nullable)


def text(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.Text(), nullable=False)


def same_workspace(
    column: str, table: str, name: str, target: str = "id"
) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["workspace_id", column], [f"{table}.workspace_id", f"{table}.{target}"], name=name
    )


def upgrade() -> None:
    # Foreign keys that include the workspace need a matching unique rule to point at.
    op.create_unique_constraint("uq_entities_workspace_id", "entities", ["workspace_id", "id"])
    op.create_table(
        "sources",
        sa.Column("id", sa.Uuid(), primary_key=True),
        uuid("workspace_id"),
        text("type"),
        text("name"),
        sa.Column("trust_score", sa.Float(), nullable=False),
        time_now("created_at"),
        sa.UniqueConstraint("workspace_id", "type", "name", name="uq_sources_workspace_type_name"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_sources_workspace_id"),
        sa.CheckConstraint(
            "type IN ('user_chat', 'document', 'system_log', 'api', 'web')", name="ck_sources_type"
        ),
        sa.CheckConstraint("trust_score BETWEEN 0 AND 1", name="ck_sources_trust"),
    )
    op.create_table(
        "memories",
        sa.Column("id", sa.Uuid(), primary_key=True),
        uuid("workspace_id"),
        uuid("subject_entity_id"),
        text("predicate"),
        text("object_value"),
        uuid("object_entity_id", nullable=True),
        sa.Column("negated", sa.Boolean(), server_default=sa.false(), nullable=False),
        text("raw_text"),
        sa.Column("context", postgresql.JSONB(), server_default="{}", nullable=False),
        time("valid_from"),
        time("valid_from_latest"),
        sa.Column("valid_from_precision", sa.Text(), nullable=True),
        text("valid_from_basis"),
        time("valid_to", nullable=True),
        time("observed_at"),
        time_now("recorded_at", clock=True),
        time("invalidated_at", nullable=True),
        uuid("source_id"),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.UniqueConstraint("workspace_id", "id", name="uq_memories_workspace_id"),
        same_workspace("subject_entity_id", "entities", "fk_memories_subject"),
        same_workspace("object_entity_id", "entities", "fk_memories_object"),
        same_workspace("predicate", "predicate_registry", "fk_memories_predicate", "name"),
        same_workspace("source_id", "sources", "fk_memories_source"),
        sa.CheckConstraint(
            "status IN ('active', 'historical', 'rejected', 'merged', 'disputed')",
            name="ck_memories_status",
        ),
        sa.CheckConstraint("confidence BETWEEN 0 AND 1", name="ck_memories_confidence"),
        sa.CheckConstraint("valid_from_latest >= valid_from", name="ck_memories_valid_from_range"),
        sa.CheckConstraint("valid_to >= valid_from", name="ck_memories_valid_to"),
        sa.CheckConstraint(
            "valid_from_precision IN ('exact', 'day', 'week', 'month', 'year')",
            name="ck_memories_precision",
        ),
        sa.CheckConstraint(
            "(valid_from_basis = 'stated' AND valid_from_precision IS NOT NULL)"
            " OR (valid_from_basis = 'assumed' AND valid_from_precision IS NULL)",
            name="ck_memories_valid_from_basis",
        ),
        sa.CheckConstraint(
            "status <> 'historical' OR valid_to IS NOT NULL", name="ck_memories_historical_ended"
        ),
        sa.CheckConstraint(
            "(status IN ('active', 'disputed')) = (invalidated_at IS NULL)",
            name="ck_memories_invalidated",
        ),
    )
    op.create_index(
        "ix_memories_lookup",
        "memories",
        ["workspace_id", "subject_entity_id", "predicate", "status"],
    )
    op.create_index("ix_memories_recorded", "memories", ["workspace_id", "recorded_at"])
    op.create_table(
        "memory_edges",
        sa.Column("id", sa.Uuid(), primary_key=True),
        uuid("workspace_id"),
        uuid("from_memory_id"),
        uuid("to_memory_id"),
        text("type"),
        time_now("created_at"),
        sa.UniqueConstraint("from_memory_id", "to_memory_id", "type", name="uq_memory_edges"),
        same_workspace("from_memory_id", "memories", "fk_memory_edges_from"),
        same_workspace("to_memory_id", "memories", "fk_memory_edges_to"),
        sa.CheckConstraint("from_memory_id <> to_memory_id", name="ck_memory_edges_not_self"),
        sa.CheckConstraint(
            "type IN ('supersedes', 'refines', 'contradicts', 'duplicate_of', 'depends_on',"
            " 'coexists_with')",
            name="ck_memory_edges_type",
        ),
    )
    op.create_index("ix_memory_edges_to", "memory_edges", ["to_memory_id"])
    op.create_table(
        "entity_edges",
        sa.Column("id", sa.Uuid(), primary_key=True),
        uuid("workspace_id"),
        uuid("from_entity_id"),
        uuid("to_entity_id"),
        text("type"),
        time_now("created_at"),
        sa.UniqueConstraint("from_entity_id", "to_entity_id", "type", name="uq_entity_edges"),
        same_workspace("from_entity_id", "entities", "fk_entity_edges_from"),
        same_workspace("to_entity_id", "entities", "fk_entity_edges_to"),
        sa.CheckConstraint("from_entity_id <> to_entity_id", name="ck_entity_edges_not_self"),
        sa.CheckConstraint("type IN ('depends_on')", name="ck_entity_edges_type"),
    )
    op.create_index("ix_entity_edges_to", "entity_edges", ["to_entity_id"])
    op.create_table(
        "decisions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        uuid("workspace_id"),
        uuid("new_memory_id"),
        sa.Column("candidate_memory_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        text("action"),
        text("method"),
        text("explanation"),
        sa.Column("signals", postgresql.JSONB(), server_default="{}", nullable=False),
        time_now("created_at", clock=True),
        same_workspace("new_memory_id", "memories", "fk_decisions_new_memory"),
        sa.CheckConstraint(
            "action IN ('REPLACE', 'UPDATE', 'COEXIST', 'REJECT', 'MERGE', 'FLAG_FOR_REVIEW')",
            name="ck_decisions_action",
        ),
        sa.CheckConstraint("method IN ('rule', 'llm', 'human')", name="ck_decisions_method"),
        sa.CheckConstraint("explanation ~ '[^[:space:]]'", name="ck_decisions_explanation"),
    )
    op.create_index("ix_decisions_created", "decisions", ["workspace_id", "created_at"])
    op.create_index("ix_decisions_new_memory", "decisions", ["new_memory_id"])


def downgrade() -> None:
    for table in ("decisions", "entity_edges", "memory_edges", "memories", "sources"):
        op.drop_table(table)
    op.drop_constraint("uq_entities_workspace_id", "entities")
