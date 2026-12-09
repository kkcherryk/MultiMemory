"""Tables that hold facts, where they came from, how they connect, and why.

Most foreign keys include workspace_id, so the database itself refuses links between workspaces.
"""

from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Computed,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Identity,
    Index,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.registry import EMBEDDING_DIMENSIONS


class Source(Base):
    __tablename__ = "sources"
    __table_args__ = (
        UniqueConstraint("workspace_id", "type", "name", name="uq_sources_workspace_type_name"),
        UniqueConstraint("workspace_id", "id", name="uq_sources_workspace_id"),
        CheckConstraint(
            "type IN ('user_chat', 'document', 'system_log', 'api', 'web')", name="ck_sources_type"
        ),
        CheckConstraint("trust_score BETWEEN 0 AND 1", name="ck_sources_trust"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID]
    type: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    trust_score: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Memory(Base):
    """One fact. Never deleted: it leaves service by changing status."""

    __tablename__ = "memories"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_memories_workspace_id"),
        ForeignKeyConstraint(
            ["workspace_id", "subject_entity_id"],
            ["entities.workspace_id", "entities.id"],
            name="fk_memories_subject",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "object_entity_id"],
            ["entities.workspace_id", "entities.id"],
            name="fk_memories_object",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "predicate"],
            ["predicate_registry.workspace_id", "predicate_registry.name"],
            name="fk_memories_predicate",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["sources.workspace_id", "sources.id"],
            name="fk_memories_source",
        ),
        CheckConstraint(
            "status IN ('active', 'historical', 'rejected', 'merged', 'disputed')",
            name="ck_memories_status",
        ),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="ck_memories_confidence"),
        CheckConstraint("valid_from_latest >= valid_from", name="ck_memories_valid_from_range"),
        CheckConstraint("valid_to >= valid_from", name="ck_memories_valid_to"),
        CheckConstraint(
            "valid_from_precision IN ('exact', 'day', 'week', 'month', 'year')",
            name="ck_memories_precision",
        ),
        CheckConstraint(
            "(valid_from_basis = 'stated' AND valid_from_precision IS NOT NULL)"
            " OR (valid_from_basis = 'assumed' AND valid_from_precision IS NULL)",
            name="ck_memories_valid_from_basis",
        ),
        # A historical fact must say when it ended.
        CheckConstraint(
            "status <> 'historical' OR valid_to IS NOT NULL", name="ck_memories_historical_ended"
        ),
        CheckConstraint(
            "(status IN ('active', 'disputed')) = (invalidated_at IS NULL)",
            name="ck_memories_invalidated",
        ),
        Index("ix_memories_lookup", "workspace_id", "subject_entity_id", "predicate", "status"),
        Index("ix_memories_object", "workspace_id", "object_entity_id"),
        Index("ix_memories_recorded", "workspace_id", "recorded_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID]
    subject_entity_id: Mapped[UUID]
    predicate: Mapped[str] = mapped_column(Text)
    object_value: Mapped[str] = mapped_column(Text)
    object_entity_id: Mapped[UUID | None]  # set when the value is itself an entity (M5)
    negated: Mapped[bool] = mapped_column(server_default="false")
    raw_text: Mapped[str] = mapped_column(Text)
    context: Mapped[dict[str, str]] = mapped_column(JSONB, server_default="{}")

    # World time. The fact began between valid_from and valid_from_latest.
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_from_latest: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_from_precision: Mapped[str | None] = mapped_column(Text)
    # "assumed" means the text gave no time, so we used the time when it was written.
    valid_from_basis: Mapped[str] = mapped_column(Text)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    # System time: when we learned the fact, and when we stopped treating it as current.
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    source_id: Mapped[UUID]
    confidence: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(Text, server_default="active")
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))


# Filled by Postgres, for keyword search. A column of the table, but not an attribute of Memory, so
# it is not loaded with every memory.
SEARCH_TEXT_SQL = (
    "setweight(to_tsvector('english', replace(predicate, '_', ' ') || ' ' || object_value), 'A')"
    " || setweight(to_tsvector('english', raw_text), 'D')"
)
SEARCH_TEXT = Column("search_text", TSVECTOR, Computed(SEARCH_TEXT_SQL, persisted=True))
MEMORIES = cast(Table, Memory.__table__)
MEMORIES.append_column(SEARCH_TEXT)
Index("ix_memories_search", SEARCH_TEXT, postgresql_using="gin")


class MemoryVersion(Base):
    """What we believed about a memory, and since when. Written only by a database trigger."""

    __tablename__ = "memory_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "memory_id"],
            ["memories.workspace_id", "memories.id"],
            name="fk_memory_versions_memory",
        ),
        Index("ix_memory_versions_memory", "memory_id", "id"),
        Index("ix_memory_versions_workspace", "workspace_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    workspace_id: Mapped[UUID]
    memory_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(Text)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confidence: Mapped[float] = mapped_column(Float)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MemoryEdge(Base):
    """The memory graph. Read it as a sentence: `from` supersedes `to`."""

    __tablename__ = "memory_edges"
    __table_args__ = (
        UniqueConstraint("from_memory_id", "to_memory_id", "type", name="uq_memory_edges"),
        ForeignKeyConstraint(
            ["workspace_id", "from_memory_id"],
            ["memories.workspace_id", "memories.id"],
            name="fk_memory_edges_from",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "to_memory_id"],
            ["memories.workspace_id", "memories.id"],
            name="fk_memory_edges_to",
        ),
        CheckConstraint("from_memory_id <> to_memory_id", name="ck_memory_edges_not_self"),
        CheckConstraint(
            "type IN ('supersedes', 'refines', 'contradicts', 'duplicate_of', 'depends_on',"
            " 'coexists_with')",
            name="ck_memory_edges_type",
        ),
        Index("ix_memory_edges_to", "to_memory_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID]
    from_memory_id: Mapped[UUID]
    to_memory_id: Mapped[UUID]
    type: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Impact(Base):
    """An alert: this entity may be affected, because something it depends on was retired."""

    __tablename__ = "impacts"
    __table_args__ = (
        UniqueConstraint("cause_memory_id", "entity_id", name="uq_impacts"),
        ForeignKeyConstraint(
            ["workspace_id", "cause_memory_id"],
            ["memories.workspace_id", "memories.id"],
            name="fk_impacts_cause",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "entity_id"],
            ["entities.workspace_id", "entities.id"],
            name="fk_impacts_entity",
        ),
        CheckConstraint("status IN ('open', 'cleared')", name="ck_impacts_status"),
        CheckConstraint("ends_at > starts_at", name="ck_impacts_window"),
        Index("ix_impacts_entity", "workspace_id", "entity_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID]
    cause_memory_id: Mapped[UUID]  # the status that retired the first entity of the path
    entity_id: Mapped[UUID]
    path: Mapped[list[UUID]] = mapped_column(ARRAY(Uuid))
    memory_ids: Mapped[list[UUID]] = mapped_column(ARRAY(Uuid))  # depends_on, along the path
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, server_default="open")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class Decision(Base):
    """Audit log: what the contradiction engine did and why."""

    __tablename__ = "decisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "new_memory_id"],
            ["memories.workspace_id", "memories.id"],
            name="fk_decisions_new_memory",
        ),
        CheckConstraint(
            "action IN ('REPLACE', 'UPDATE', 'COEXIST', 'REJECT', 'MERGE', 'FLAG_FOR_REVIEW',"
            " 'CASCADE', 'IMPACT', 'RESTORE')",
            name="ck_decisions_action",
        ),
        # "human" is for answers given in the conflicts inbox (M8).
        CheckConstraint("method IN ('rule', 'llm', 'human')", name="ck_decisions_method"),
        CheckConstraint("explanation ~ '[^[:space:]]'", name="ck_decisions_explanation"),
        Index("ix_decisions_created", "workspace_id", "created_at"),
        Index("ix_decisions_new_memory", "new_memory_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID]
    new_memory_id: Mapped[UUID]
    # Postgres arrays cannot have foreign keys, so the decision service checks these ids.
    candidate_memory_ids: Mapped[list[UUID]] = mapped_column(ARRAY(Uuid))
    action: Mapped[str] = mapped_column(Text)
    method: Mapped[str] = mapped_column(Text)
    explanation: Mapped[str] = mapped_column(Text)
    signals: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
