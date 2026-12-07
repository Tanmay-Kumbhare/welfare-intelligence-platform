"""document extraction and comparison fields

Revision ID: 0026_doc_extraction_comparison
Revises: 0025_scheme_publication_versions
Create Date: 2026-12-07 10:00:00.000000

Integrated from origin/main (originally prefixed 0018/0014_doc_extraction_comparison)
and chained cleanly after Batch 4B's 0025_scheme_publication_versions.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0026_doc_extraction_comparison"
down_revision: str | None = "0025_scheme_publication_versions"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def _column_exists(inspector: sa.Inspector, table_name: str, column_name: str) -> bool:
    return column_name in {col["name"] for col in inspector.get_columns(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    columns: list[tuple[str, sa.Column]] = [
        (
            "extracted_data",
            sa.Column(
                "extracted_data",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=True,
            ),
        ),
        (
            "extraction_status",
            sa.Column(
                "extraction_status",
                sa.String(length=50),
                nullable=False,
                server_default="NOT_PROCESSED",
            ),
        ),
        ("extraction_error", sa.Column("extraction_error", sa.Text(), nullable=True)),
        (
            "extracted_at",
            sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=True),
        ),
        (
            "comparison_data",
            sa.Column(
                "comparison_data",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=True,
            ),
        ),
        (
            "comparison_status",
            sa.Column(
                "comparison_status",
                sa.String(length=50),
                nullable=False,
                server_default="NOT_PROCESSED",
            ),
        ),
        (
            "compared_at",
            sa.Column("compared_at", sa.DateTime(timezone=True), nullable=True),
        ),
    ]

    for col_name, col_def in columns:
        if not _column_exists(inspector, "tbl_citizen_document", col_name):
            op.add_column("tbl_citizen_document", col_def)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    for col_name in (
        "compared_at",
        "comparison_status",
        "comparison_data",
        "extracted_at",
        "extraction_error",
        "extraction_status",
        "extracted_data",
    ):
        if _column_exists(inspector, "tbl_citizen_document", col_name):
            op.drop_column("tbl_citizen_document", col_name)
