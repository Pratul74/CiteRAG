"""Persist successful ask responses for idempotent replay."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "f7a8b9c0d1e2"
down_revision = "e6f7a8b9c0d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ask_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("response", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_id", "idempotency_key", name="uq_ask_requests_owner_key"),
    )
    op.create_index("ix_ask_requests_owner_id", "ask_requests", ["owner_id"])
    op.create_index("ix_ask_requests_conversation_id", "ask_requests", ["conversation_id"])


def downgrade() -> None:
    op.drop_index("ix_ask_requests_conversation_id", table_name="ask_requests")
    op.drop_index("ix_ask_requests_owner_id", table_name="ask_requests")
    op.drop_table("ask_requests")
