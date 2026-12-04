"""citizen document storage

Revision ID: 0015_citizen_document_storage
Revises: 0014_scheme_rule_version
Create Date: 2026-11-03 23:45:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0015_citizen_document_storage"
down_revision: str | None = "0014_scheme_rule_version"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    # Additive columns to tbl_citizen_document for local secure file storage
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_cols = {col["name"] for col in inspector.get_columns("tbl_citizen_document")}

    if "storage_path" not in existing_cols:
        op.add_column(
            "tbl_citizen_document",
            sa.Column("storage_path", sa.String(length=500), nullable=True),
        )
    if "file_hash" not in existing_cols:
        op.add_column(
            "tbl_citizen_document",
            sa.Column("file_hash", sa.String(length=64), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_cols = {col["name"] for col in inspector.get_columns("tbl_citizen_document")}

    if "file_hash" in existing_cols:
        op.drop_column("tbl_citizen_document", "file_hash")
    if "storage_path" in existing_cols:
        op.drop_column("tbl_citizen_document", "storage_path")
