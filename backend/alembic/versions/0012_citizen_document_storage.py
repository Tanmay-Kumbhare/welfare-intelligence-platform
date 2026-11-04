"""citizen document storage

Revision ID: 0012_citizen_document_storage
Revises: 0011_source_resource_foundation
Create Date: 2026-11-03 23:45:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0012_citizen_document_storage"
down_revision: str | None = "0011_source_resource_foundation"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    # Additive columns to tbl_citizen_document for local secure file storage
    op.add_column(
        "tbl_citizen_document",
        sa.Column("storage_path", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "tbl_citizen_document",
        sa.Column("file_hash", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("tbl_citizen_document", "file_hash")
    op.drop_column("tbl_citizen_document", "storage_path")

