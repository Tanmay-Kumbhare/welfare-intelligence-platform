"""add language detection and translation provenance metadata

Revision ID: 0021_language_metadata
Revises: 0020_extraction_evidence
Create Date: 2026-12-06 19:45:00.000000

Batch 2B additive migration:
  tbl_scheme_source_document:
    - detected_language (VARCHAR(20), nullable)
    - language_detection_method (VARCHAR(50), nullable)
    - language_confidence (FLOAT, nullable)
    - language_overridden (BOOLEAN, nullable, server_default false)
    - translation_status (VARCHAR(30), nullable, CHECK in PENDING|PROCESSING|PROCESSED|REVIEW_REQUIRED|FAILED)
    - translation_error (TEXT, nullable)
  tbl_scheme_source_content:
    - source_content_id (UUID, nullable FK -> tbl_scheme_source_content.content_id ON DELETE SET NULL)
    - source_text_hash (VARCHAR(64), nullable)
    - translation_provider (VARCHAR(50), nullable)
    - translation_model (VARCHAR(120), nullable)
    - translation_warnings (JSONB, nullable)
    - normalized_at (TIMESTAMPTZ, nullable)
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0021_language_metadata"
down_revision: str | None = "0020_extraction_evidence"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def _col_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table_name)}


def _check_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {c["name"] for c in inspector.get_check_constraints(table_name) if c.get("name")}


def _fk_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {fk["name"] for fk in inspector.get_foreign_keys(table_name) if fk.get("name")}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    doc_cols = _col_names(inspector, "tbl_scheme_source_document")
    if "detected_language" not in doc_cols:
        op.add_column(
            "tbl_scheme_source_document",
            sa.Column("detected_language", sa.String(length=20), nullable=True),
        )
    if "language_detection_method" not in doc_cols:
        op.add_column(
            "tbl_scheme_source_document",
            sa.Column("language_detection_method", sa.String(length=50), nullable=True),
        )
    if "language_confidence" not in doc_cols:
        op.add_column(
            "tbl_scheme_source_document",
            sa.Column("language_confidence", sa.Float(), nullable=True),
        )
    if "language_overridden" not in doc_cols:
        op.add_column(
            "tbl_scheme_source_document",
            sa.Column(
                "language_overridden",
                sa.Boolean(),
                nullable=True,
                server_default=sa.false(),
            ),
        )
    if "translation_status" not in doc_cols:
        op.add_column(
            "tbl_scheme_source_document",
            sa.Column("translation_status", sa.String(length=30), nullable=True),
        )
    if "translation_error" not in doc_cols:
        op.add_column(
            "tbl_scheme_source_document",
            sa.Column("translation_error", sa.Text(), nullable=True),
        )

    doc_checks = _check_names(inspector, "tbl_scheme_source_document")
    if "ck_source_document_translation_status" not in doc_checks:
        op.create_check_constraint(
            "ck_source_document_translation_status",
            "tbl_scheme_source_document",
            "translation_status IS NULL OR translation_status IN "
            "('PENDING','PROCESSING','PROCESSED','REVIEW_REQUIRED','FAILED')",
        )

    content_cols = _col_names(inspector, "tbl_scheme_source_content")
    if "source_content_id" not in content_cols:
        op.add_column(
            "tbl_scheme_source_content",
            sa.Column("source_content_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
    content_fks = _fk_names(inspector, "tbl_scheme_source_content")
    if "fk_source_content_parent_content" not in content_fks:
        op.create_foreign_key(
            "fk_source_content_parent_content",
            "tbl_scheme_source_content",
            "tbl_scheme_source_content",
            ["source_content_id"],
            ["content_id"],
            ondelete="SET NULL",
        )
    if "source_text_hash" not in content_cols:
        op.add_column(
            "tbl_scheme_source_content",
            sa.Column("source_text_hash", sa.String(length=64), nullable=True),
        )
    if "translation_provider" not in content_cols:
        op.add_column(
            "tbl_scheme_source_content",
            sa.Column("translation_provider", sa.String(length=50), nullable=True),
        )
    if "translation_model" not in content_cols:
        op.add_column(
            "tbl_scheme_source_content",
            sa.Column("translation_model", sa.String(length=120), nullable=True),
        )
    if "translation_warnings" not in content_cols:
        op.add_column(
            "tbl_scheme_source_content",
            sa.Column(
                "translation_warnings",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=True,
            ),
        )
    if "normalized_at" not in content_cols:
        op.add_column(
            "tbl_scheme_source_content",
            sa.Column("normalized_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    content_fks = _fk_names(inspector, "tbl_scheme_source_content")
    if "fk_source_content_parent_content" in content_fks:
        op.drop_constraint(
            "fk_source_content_parent_content",
            "tbl_scheme_source_content",
            type_="foreignkey",
        )

    content_cols = _col_names(inspector, "tbl_scheme_source_content")
    for col in (
        "normalized_at",
        "translation_warnings",
        "translation_model",
        "translation_provider",
        "source_text_hash",
        "source_content_id",
    ):
        if col in content_cols:
            op.drop_column("tbl_scheme_source_content", col)

    doc_checks = _check_names(inspector, "tbl_scheme_source_document")
    if "ck_source_document_translation_status" in doc_checks:
        op.drop_constraint(
            "ck_source_document_translation_status",
            "tbl_scheme_source_document",
            type_="check",
        )

    doc_cols = _col_names(inspector, "tbl_scheme_source_document")
    for col in (
        "translation_error",
        "translation_status",
        "language_overridden",
        "language_confidence",
        "language_detection_method",
        "detected_language",
    ):
        if col in doc_cols:
            op.drop_column("tbl_scheme_source_document", col)
