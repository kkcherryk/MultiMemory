"""Keep every version of a memory, so past beliefs can be rebuilt.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | None = None
depends_on: str | None = None

# All changes of one transaction get one time, taken at its first change (after its locks).
# So a past belief never shows a half-finished transaction.
RECORD_VERSION = """
CREATE FUNCTION record_memory_version() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    moment text := NULLIF(current_setting('multimemory.change_time', true), '');
BEGIN
    IF moment IS NULL THEN
        moment := clock_timestamp()::text;
        PERFORM set_config('multimemory.change_time', moment, true);
    END IF;
    INSERT INTO memory_versions (workspace_id, memory_id, status, valid_to, confidence, changed_at)
    VALUES (NEW.workspace_id, NEW.id, NEW.status, NEW.valid_to, NEW.confidence,
            moment::timestamptz);
    RETURN NULL;
END $$
"""
REFUSE_CHANGE = """
CREATE FUNCTION refuse_version_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'memory_versions is append-only';
END $$
"""


def upgrade() -> None:
    op.create_table(
        "memory_versions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("memory_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "memory_id"],
            ["memories.workspace_id", "memories.id"],
            name="fk_memory_versions_memory",
        ),
    )
    op.create_index("ix_memory_versions_memory", "memory_versions", ["memory_id", "id"])
    # Earlier beliefs about existing memories are lost, so their present state is version 1.
    op.execute(
        "INSERT INTO memory_versions"
        " (workspace_id, memory_id, status, valid_to, confidence, changed_at)"
        " SELECT workspace_id, id, status, valid_to, confidence, recorded_at FROM memories"
    )
    op.execute(RECORD_VERSION)
    op.execute(
        "CREATE TRIGGER memories_insert_version AFTER INSERT ON memories"
        " FOR EACH ROW EXECUTE FUNCTION record_memory_version()"
    )
    op.execute(
        "CREATE TRIGGER memories_update_version AFTER UPDATE ON memories FOR EACH ROW"
        " WHEN ((OLD.status, OLD.valid_to, OLD.confidence)"
        " IS DISTINCT FROM (NEW.status, NEW.valid_to, NEW.confidence))"
        " EXECUTE FUNCTION record_memory_version()"
    )
    op.execute(REFUSE_CHANGE)
    op.execute(
        "CREATE TRIGGER memory_versions_append_only BEFORE UPDATE OR DELETE ON memory_versions"
        " FOR EACH ROW EXECUTE FUNCTION refuse_version_change()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER memories_insert_version ON memories")
    op.execute("DROP TRIGGER memories_update_version ON memories")
    op.drop_table("memory_versions")
    op.execute("DROP FUNCTION record_memory_version()")
    op.execute("DROP FUNCTION refuse_version_change()")
