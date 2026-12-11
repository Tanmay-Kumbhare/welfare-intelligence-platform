"""add extraction evidence metadata to tbl_scheme_source_content

Revision ID: 0020_extraction_evidence
Revises: 0019_raw_url_and_pdf_storage
Create Date: 2026-12-06 16:45:00.000000

Batch 2A additive migration:
  - tbl_scheme_source_content.ocr_engine (VARCHAR(50), nullable)
  - tbl_scheme_source_content.confidence (FLOAT, nullable)
  - tbl_scheme_source_content.page_map_json (JSONB, nullable)
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0020_extraction_evidence"
down_revision: str | None = "0019_raw_url_and_pdf_storage"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def _col_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = _col_names(inspector, "tbl_scheme_source_content")

    if "ocr_engine" not in cols:
        op.add_column(
            "tbl_scheme_source_content",
            sa.Column("ocr_engine", sa.String(length=50), nullable=True),
        )
    if "confidence" not in cols:
        op.add_column(
            "tbl_scheme_source_content",
            sa.Column("confidence", sa.Float(), nullable=True),
        )
    if "page_map_json" not in cols:
        op.add_column(
            "tbl_scheme_source_content",
            sa.Column(
                "page_map_json",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=True,
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = _col_names(inspector, "tbl_scheme_source_content")

    if "page_map_json" in cols:
        op.drop_column("tbl_scheme_source_content", "page_map_json")
    if "confidence" in cols:
        op.drop_column("tbl_scheme_source_content", "confidence")
    if "ocr_engine" in cols:
        op.drop_column("tbl_scheme_source_content", "ocr_engine")
