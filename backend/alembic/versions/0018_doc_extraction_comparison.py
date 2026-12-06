"""document extraction and comparison fields

Revision ID: 0014_doc_extraction_comparison
Revises: 0013_document_ocr_fields
Create Date: 2026-11-04 13:38:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic. (Max 32 chars)
revision: str = "0014_doc_extraction_comparison"
down_revision: str | None = "0013_document_ocr_fields"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    # Structured extraction columns
    op.add_column(
        "tbl_citizen_document",
        sa.Column(
            "extracted_data",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "tbl_citizen_document",
        sa.Column(
            "extraction_status",
            sa.String(length=50),
            nullable=False,
            server_default="NOT_PROCESSED",
        ),
    )
    op.add_column(
        "tbl_citizen_document",
        sa.Column("extraction_error", sa.Text(), nullable=True),
    )
    op.add_column(
        "tbl_citizen_document",
        sa.Column(
            "extracted_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    # Profile comparison columns
    op.add_column(
        "tbl_citizen_document",
        sa.Column(
            "comparison_data",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "tbl_citizen_document",
        sa.Column(
            "comparison_status",
            sa.String(length=50),
            nullable=False,
            server_default="NOT_PROCESSED",
        ),
    )
    op.add_column(
        "tbl_citizen_document",
        sa.Column(
            "compared_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("tbl_citizen_document", "compared_at")
    op.drop_column("tbl_citizen_document", "comparison_status")
    op.drop_column("tbl_citizen_document", "comparison_data")
    op.drop_column("tbl_citizen_document", "extracted_at")
    op.drop_column("tbl_citizen_document", "extraction_error")
    op.drop_column("tbl_citizen_document", "extraction_status")
    op.drop_column("tbl_citizen_document", "extracted_data")

