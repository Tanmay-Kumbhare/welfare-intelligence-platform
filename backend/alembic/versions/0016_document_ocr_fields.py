"""document ocr fields

Revision ID: 0016_document_ocr_fields
Revises: 0015_citizen_document_storage
Create Date: 2026-11-04 12:15:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0016_document_ocr_fields"
down_revision: str | None = "0015_citizen_document_storage"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    # Additive OCR columns to tbl_citizen_document
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_cols = {col["name"] for col in inspector.get_columns("tbl_citizen_document")}

    if "extracted_text" not in existing_cols:
        op.add_column(
            "tbl_citizen_document",
            sa.Column("extracted_text", sa.Text(), nullable=True),
        )
    if "ocr_status" not in existing_cols:
        op.add_column(
            "tbl_citizen_document",
            sa.Column(
                "ocr_status",
                sa.String(length=50),
                nullable=False,
                server_default="NOT_PROCESSED",
            ),
        )
    if "ocr_error" not in existing_cols:
        op.add_column(
            "tbl_citizen_document",
            sa.Column("ocr_error", sa.Text(), nullable=True),
        )
    if "ocr_processed_at" not in existing_cols:
        op.add_column(
            "tbl_citizen_document",
            sa.Column(
                "ocr_processed_at",
                sa.DateTime(timezone=True),
                nullable=True,
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_cols = {col["name"] for col in inspector.get_columns("tbl_citizen_document")}

    if "ocr_processed_at" in existing_cols:
        op.drop_column("tbl_citizen_document", "ocr_processed_at")
    if "ocr_error" in existing_cols:
        op.drop_column("tbl_citizen_document", "ocr_error")
    if "ocr_status" in existing_cols:
        op.drop_column("tbl_citizen_document", "ocr_status")
    if "extracted_text" in existing_cols:
        op.drop_column("tbl_citizen_document", "extracted_text")
