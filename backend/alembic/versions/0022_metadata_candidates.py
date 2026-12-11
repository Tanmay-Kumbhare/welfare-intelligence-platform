"""add scheme metadata and required document candidates

Revision ID: 0022_metadata_candidates
Revises: 0021_language_metadata
Create Date: 2026-12-06 23:30:00.000000

Batch 3A additive migration:
  - tbl_scheme_metadata_candidate: reviewable scheme metadata candidates
    extracted from NORMALIZED English content while retaining explicit links
    to EXTRACTED_TEXT, source_document_id, page evidence, and conflicts.
  - tbl_scheme_document_candidate: reviewable required-document candidates
    extracted with verbatim evidence and nullable mandatory_flag (never
    guessing mandatory/optional status without explicit source evidence).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0022_metadata_candidates"
down_revision: str | None = "0021_language_metadata"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def _table_exists(inspector: sa.Inspector, table_name: str) -> bool:
    return table_name in set(inspector.get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not _table_exists(inspector, "tbl_scheme_metadata_candidate"):
        op.create_table(
            "tbl_scheme_metadata_candidate",
            sa.Column(
                "candidate_id",
                postgresql.UUID(as_uuid=True),
                primary_key=True,
                server_default=sa.text("gen_random_uuid()"),
            ),
            sa.Column(
                "source_document_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_source_document.source_document_id",
                    ondelete="CASCADE",
                    name="fk_metadata_candidate_document",
                ),
                nullable=False,
            ),
            sa.Column(
                "normalized_content_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_source_content.content_id",
                    ondelete="SET NULL",
                    name="fk_metadata_candidate_norm_content",
                ),
                nullable=True,
            ),
            sa.Column(
                "extracted_content_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_source_content.content_id",
                    ondelete="SET NULL",
                    name="fk_metadata_candidate_ext_content",
                ),
                nullable=True,
            ),
            sa.Column("source_content_hash", sa.String(length=64), nullable=True),
            sa.Column(
                "scheme_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_master.scheme_id",
                    ondelete="SET NULL",
                    name="fk_metadata_candidate_scheme",
                ),
                nullable=True,
            ),
            sa.Column(
                "resource_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_source_resource.resource_id",
                    ondelete="SET NULL",
                    name="fk_metadata_candidate_resource",
                ),
                nullable=True,
            ),
            sa.Column("scheme_name", sa.String(length=255), nullable=True),
            sa.Column("official_scheme_identifier", sa.String(length=100), nullable=True),
            sa.Column("department_name", sa.String(length=255), nullable=True),
            sa.Column("scheme_category", sa.String(length=50), nullable=True),
            sa.Column("target_persona", sa.String(length=50), nullable=True),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("benefit_description", sa.Text(), nullable=True),
            sa.Column("benefits_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("application_mode", sa.String(length=30), nullable=True),
            sa.Column("application_url", sa.String(length=500), nullable=True),
            sa.Column("official_source_url", sa.String(length=500), nullable=True),
            sa.Column("application_window_type", sa.String(length=30), nullable=True),
            sa.Column("start_date", sa.Date(), nullable=True),
            sa.Column("end_date", sa.Date(), nullable=True),
            sa.Column("deadlines_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column(
                "contact_details_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True
            ),
            sa.Column(
                "field_evidence_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True
            ),
            sa.Column("conflicts_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column(
                "missing_fields_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True
            ),
            sa.Column(
                "extraction_method",
                sa.String(length=50),
                nullable=False,
                server_default="DETERMINISTIC_FALLBACK",
            ),
            sa.Column("model_provider", sa.String(length=100), nullable=True),
            sa.Column("model_version", sa.String(length=100), nullable=True),
            sa.Column("confidence", sa.Float(), nullable=True),
            sa.Column(
                "raw_extraction_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True
            ),
            sa.Column(
                "status",
                sa.String(length=30),
                nullable=False,
                server_default="EXTRACTED",
            ),
            sa.Column(
                "reviewed_by_user_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_user_account.user_id",
                    ondelete="SET NULL",
                    name="fk_metadata_candidate_reviewer",
                ),
                nullable=True,
            ),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("review_notes", sa.Text(), nullable=True),
            sa.Column(
                "extracted_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.CheckConstraint(
                "status IN ('EXTRACTED','IN_REVIEW','APPROVED','REJECTED','CHANGES_REQUESTED')",
                name="ck_metadata_candidate_status",
            ),
            sa.CheckConstraint(
                "extraction_method IN ('LLM','DETERMINISTIC_FALLBACK','HYBRID','MANUAL')",
                name="ck_metadata_candidate_method",
            ),
            sa.CheckConstraint(
                "application_mode IS NULL OR application_mode IN ('ONLINE','OFFLINE','BOTH')",
                name="ck_metadata_candidate_app_mode",
            ),
        )
        op.create_index(
            "ix_metadata_candidate_document",
            "tbl_scheme_metadata_candidate",
            ["source_document_id"],
        )
        op.create_index(
            "ix_metadata_candidate_scheme",
            "tbl_scheme_metadata_candidate",
            ["scheme_id"],
        )
        op.create_index(
            "ix_metadata_candidate_status",
            "tbl_scheme_metadata_candidate",
            ["status"],
        )

    if not _table_exists(inspector, "tbl_scheme_document_candidate"):
        op.create_table(
            "tbl_scheme_document_candidate",
            sa.Column(
                "doc_candidate_id",
                postgresql.UUID(as_uuid=True),
                primary_key=True,
                server_default=sa.text("gen_random_uuid()"),
            ),
            sa.Column(
                "metadata_candidate_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_metadata_candidate.candidate_id",
                    ondelete="CASCADE",
                    name="fk_doc_candidate_metadata",
                ),
                nullable=False,
            ),
            sa.Column(
                "source_document_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_source_document.source_document_id",
                    ondelete="CASCADE",
                    name="fk_doc_candidate_source_doc",
                ),
                nullable=False,
            ),
            sa.Column(
                "normalized_content_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_source_content.content_id",
                    ondelete="SET NULL",
                    name="fk_doc_candidate_norm_content",
                ),
                nullable=True,
            ),
            sa.Column(
                "extracted_content_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_source_content.content_id",
                    ondelete="SET NULL",
                    name="fk_doc_candidate_ext_content",
                ),
                nullable=True,
            ),
            sa.Column(
                "scheme_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_master.scheme_id",
                    ondelete="SET NULL",
                    name="fk_doc_candidate_scheme",
                ),
                nullable=True,
            ),
            sa.Column("canonical_document_type", sa.String(length=100), nullable=True),
            sa.Column("document_name", sa.String(length=255), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("mandatory_flag", sa.Boolean(), nullable=True),
            sa.Column(
                "requirement_level",
                sa.String(length=20),
                nullable=False,
                server_default="UNSPECIFIED",
            ),
            sa.Column("source_page", sa.Integer(), nullable=True),
            sa.Column("source_section", sa.String(length=255), nullable=True),
            sa.Column("evidence_text", sa.Text(), nullable=False),
            sa.Column("original_evidence_text", sa.Text(), nullable=True),
            sa.Column("confidence", sa.Float(), nullable=True),
            sa.Column(
                "conflict_flag",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column("conflict_detail", sa.Text(), nullable=True),
            sa.Column(
                "status",
                sa.String(length=30),
                nullable=False,
                server_default="EXTRACTED",
            ),
            sa.Column(
                "reviewed_by_user_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_user_account.user_id",
                    ondelete="SET NULL",
                    name="fk_doc_candidate_reviewer",
                ),
                nullable=True,
            ),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("review_notes", sa.Text(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.CheckConstraint(
                "status IN ('EXTRACTED','IN_REVIEW','APPROVED','REJECTED','CHANGES_REQUESTED')",
                name="ck_doc_candidate_status",
            ),
            sa.CheckConstraint(
                "requirement_level IN ('MANDATORY','OPTIONAL','CONDITIONAL','UNSPECIFIED')",
                name="ck_doc_candidate_requirement_level",
            ),
        )
        op.create_index(
            "ix_doc_candidate_metadata",
            "tbl_scheme_document_candidate",
            ["metadata_candidate_id"],
        )
        op.create_index(
            "ix_doc_candidate_document",
            "tbl_scheme_document_candidate",
            ["source_document_id"],
        )
        op.create_index(
            "ix_doc_candidate_scheme",
            "tbl_scheme_document_candidate",
            ["scheme_id"],
        )
        op.create_index(
            "ix_doc_candidate_status",
            "tbl_scheme_document_candidate",
            ["status"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if _table_exists(inspector, "tbl_scheme_document_candidate"):
        op.drop_index("ix_doc_candidate_status", table_name="tbl_scheme_document_candidate")
        op.drop_index("ix_doc_candidate_scheme", table_name="tbl_scheme_document_candidate")
        op.drop_index("ix_doc_candidate_document", table_name="tbl_scheme_document_candidate")
        op.drop_index("ix_doc_candidate_metadata", table_name="tbl_scheme_document_candidate")
        op.drop_table("tbl_scheme_document_candidate")

    if _table_exists(inspector, "tbl_scheme_metadata_candidate"):
        op.drop_index("ix_metadata_candidate_status", table_name="tbl_scheme_metadata_candidate")
        op.drop_index("ix_metadata_candidate_scheme", table_name="tbl_scheme_metadata_candidate")
        op.drop_index("ix_metadata_candidate_document", table_name="tbl_scheme_metadata_candidate")
        op.drop_table("tbl_scheme_metadata_candidate")
