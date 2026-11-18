"""Add ownership to documents and conversations."""

from alembic import op
import sqlalchemy as sa


revision = "e6f7a8b9c0d1"
down_revision = "d4e5f6a7b8c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document", sa.Column("owner_id", sa.String(length=128), server_default="legacy", nullable=False))
    op.add_column("conversations", sa.Column("owner_id", sa.String(length=128), server_default="legacy", nullable=False))
    op.create_index("ix_document_owner_id", "document", ["owner_id"])
    op.create_index("ix_conversations_owner_id", "conversations", ["owner_id"])
    op.alter_column("document", "owner_id", server_default=None)
    op.alter_column("conversations", "owner_id", server_default=None)


def downgrade() -> None:
    op.drop_index("ix_conversations_owner_id", table_name="conversations")
    op.drop_index("ix_document_owner_id", table_name="document")
    op.drop_column("conversations", "owner_id")
    op.drop_column("document", "owner_id")
