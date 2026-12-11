"""add raw_resource_url and snapshot PDF storage metadata

Revision ID: 0019_raw_url_and_pdf_storage
Revises: 0018_foreign_key_indexes
Create Date: 2026-12-06 16:15:00.000000

Batch 1B additive migration:
  - tbl_scheme_source_resource.raw_resource_url (VARCHAR(1000), nullable)
    Preserves exact operator-submitted URLs (including query params like str=)
    for HTTP fetching while normalized resource_url remains the deduplication key.
  - tbl_scheme_source_document.storage_path (VARCHAR(500), nullable)
  - tbl_scheme_source_document.source_filename (VARCHAR(255), nullable)
  - tbl_scheme_source_document.ingestion_mode (VARCHAR(30), nullable)
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0019_raw_url_and_pdf_storage"
down_revision: str | None = "0018_foreign_key_indexes"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def _col_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    res_cols = _col_names(inspector, "tbl_scheme_source_resource")
    if "raw_resource_url" not in res_cols:
        op.add_column(
            "tbl_scheme_source_resource",
            sa.Column("raw_resource_url", sa.String(length=1000), nullable=True),
        )

    doc_cols = _col_names(inspector, "tbl_scheme_source_document")
    if "storage_path" not in doc_cols:
        op.add_column(
            "tbl_scheme_source_document",
            sa.Column("storage_path", sa.String(length=500), nullable=True),
        )
    if "source_filename" not in doc_cols:
        op.add_column(
            "tbl_scheme_source_document",
            sa.Column("source_filename", sa.String(length=255), nullable=True),
        )
    if "ingestion_mode" not in doc_cols:
        op.add_column(
            "tbl_scheme_source_document",
            sa.Column("ingestion_mode", sa.String(length=30), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    doc_cols = _col_names(inspector, "tbl_scheme_source_document")
    if "ingestion_mode" in doc_cols:
        op.drop_column("tbl_scheme_source_document", "ingestion_mode")
    if "source_filename" in doc_cols:
        op.drop_column("tbl_scheme_source_document", "source_filename")
    if "storage_path" in doc_cols:
        op.drop_column("tbl_scheme_source_document", "storage_path")

    res_cols = _col_names(inspector, "tbl_scheme_source_resource")
    if "raw_resource_url" in res_cols:
        op.drop_column("tbl_scheme_source_resource", "raw_resource_url")
