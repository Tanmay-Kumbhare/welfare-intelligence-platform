"""document ocr fields

Revision ID: 0013_document_ocr_fields
Revises: 0012_citizen_document_storage
Create Date: 2026-11-04 12:15:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0013_document_ocr_fields"
down_revision: str | None = "0012_citizen_document_storage"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    # Additive OCR columns to tbl_citizen_document
    op.add_column(
        "tbl_citizen_document",
        sa.Column("extracted_text", sa.Text(), nullable=True),
    )
    op.add_column(
        "tbl_citizen_document",
        sa.Column(
            "ocr_status",
            sa.String(length=50),
            nullable=False,
            server_default="NOT_PROCESSED",
        ),
    )
    op.add_column(
        "tbl_citizen_document",
        sa.Column("ocr_error", sa.Text(), nullable=True),
    )
    op.add_column(
        "tbl_citizen_document",
        sa.Column(
            "ocr_processed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("tbl_citizen_document", "ocr_processed_at")
    op.drop_column("tbl_citizen_document", "ocr_error")
    op.drop_column("tbl_citizen_document", "ocr_status")
    op.drop_column("tbl_citizen_document", "extracted_text")

