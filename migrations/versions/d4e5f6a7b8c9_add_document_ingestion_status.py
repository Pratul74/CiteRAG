"""Track durable document ingestion state and private spool keys."""

from alembic import op
import sqlalchemy as sa


revision = "d4e5f6a7b8c9"
down_revision = "c9d2e3f4a5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "document",
        sa.Column("ingestion_status", sa.String(length=20), server_default="ready", nullable=False),
    )
    op.add_column("document", sa.Column("ingestion_error_code", sa.String(length=64), nullable=True))
    op.add_column("document", sa.Column("ingestion_error_reason", sa.Text(), nullable=True))
    op.add_column("document", sa.Column("storage_key", sa.String(length=255), nullable=True))
    op.add_column(
        "document",
        sa.Column("ingestion_attempts", sa.Integer(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("document", "ingestion_attempts")
    op.drop_column("document", "storage_key")
    op.drop_column("document", "ingestion_error_reason")
    op.drop_column("document", "ingestion_error_code")
    op.drop_column("document", "ingestion_status")
