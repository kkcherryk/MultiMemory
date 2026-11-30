"""Tables that say what a fact is about (entities) and what it claims (predicates)."""

from datetime import datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import CheckConstraint, DateTime, Float, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

EMBEDDING_DIMENSIONS = 384  # all-MiniLM-L6-v2. Changing the model size needs a migration.


class Entity(Base):
    __tablename__ = "entities"
    __table_args__ = (
        UniqueConstraint("workspace_id", "normalized_name", name="uq_entities_workspace_name"),
        UniqueConstraint("workspace_id", "id", name="uq_entities_workspace_id"),
        CheckConstraint("status IN ('active', 'deleted')", name="ck_entities_status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(Text)
    # "Server A" and "server-a" share one normalized name, so they cannot both be inserted.
    normalized_name: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text, server_default="other")
    aliases: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    status: Mapped[str] = mapped_column(Text, server_default="active")
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Predicate(Base):
    __tablename__ = "predicate_registry"
    __table_args__ = (
        UniqueConstraint("workspace_id", "name", name="uq_predicates_workspace_name"),
        CheckConstraint("cardinality IN ('single', 'multi')", name="ck_predicates_cardinality"),
        CheckConstraint("default_decay > 0", name="ck_predicates_decay"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(Text)
    cardinality: Mapped[str] = mapped_column(Text)
    synonyms: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    # Half-life in days. NULL means that the fact does not fade.
    default_decay: Mapped[float | None] = mapped_column(Float)
    # False means an LLM guessed the cardinality and no human has confirmed it.
    reviewed: Mapped[bool] = mapped_column(server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
