"""Candidate eligibility rules + extraction evidence: tbl_scheme_rule_candidate.

Additive, fully reversible migration.
Creates tbl_scheme_rule_candidate for structured eligibility rules extracted
from ingested source document snapshots prior to human review and publication.

Invariants:
- Additive only: does not alter or touch any existing table, column, or row.
- Reversible: downgrade drops all constraints, indexes, and the table cleanly.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013_scheme_rule_candidate"
down_revision: str | None = "0012_admin_audit_log"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "tbl_scheme_rule_candidate",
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
                name="fk_rule_candidate_document",
            ),
            nullable=False,
        ),
        sa.Column(
            "scheme_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "tbl_scheme_master.scheme_id",
                ondelete="SET NULL",
                name="fk_rule_candidate_scheme",
            ),
            nullable=True,
        ),
        sa.Column(
            "resource_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "tbl_scheme_source_resource.resource_id",
                ondelete="SET NULL",
                name="fk_rule_candidate_resource",
            ),
            nullable=True,
        ),
        sa.Column(
            "group_name",
            sa.String(100),
            nullable=False,
            server_default="Default Group",
        ),
        sa.Column(
            "group_operator",
            sa.String(5),
            nullable=False,
            server_default="AND",
        ),
        sa.Column("group_priority", sa.Integer, server_default="1"),
        sa.Column("parameter_name", sa.String(100), nullable=False),
        sa.Column("operator", sa.String(5), nullable=False),
        sa.Column("required_value", sa.String(255), nullable=False),
        sa.Column("unit", sa.String(50), nullable=True),
        sa.Column("rule_description", sa.Text, nullable=True),
        sa.Column("rule_priority", sa.Integer, server_default="1"),
        sa.Column("failure_stage_code", sa.String(50), nullable=True),
        sa.Column("remedy_template", sa.Text, nullable=True),
        sa.Column("source_text", sa.Text, nullable=False),
        sa.Column("source_span", sa.Text, nullable=True),
        sa.Column("source_page", sa.Integer, nullable=True),
        sa.Column("source_section", sa.String(255), nullable=True),
        sa.Column("source_reference", sa.String(255), nullable=True),
        sa.Column(
            "extraction_method",
            sa.String(50),
            nullable=False,
            server_default="NLP_RULE_BASED",
        ),
        sa.Column("model_provider", sa.String(100), nullable=True),
        sa.Column("model_version", sa.String(100), nullable=True),
        sa.Column("confidence", sa.Numeric(4, 3), nullable=True),
        sa.Column(
            "status",
            sa.String(30),
            nullable=False,
            server_default="EXTRACTED",
        ),
        sa.Column(
            "reviewed_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "tbl_user_account.user_id",
                ondelete="SET NULL",
                name="fk_rule_candidate_reviewer",
            ),
            nullable=True,
        ),
        sa.Column("reviewed_at", TS, nullable=True),
        sa.Column("review_notes", sa.Text, nullable=True),
        sa.Column("raw_extraction_payload", postgresql.JSONB, nullable=True),
        sa.Column(
            "extracted_at",
            TS,
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "created_at",
            TS,
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            TS,
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('EXTRACTED','IN_REVIEW','APPROVED','REJECTED','CHANGES_REQUESTED')",
            name="ck_rule_candidate_status",
        ),
        sa.CheckConstraint(
            "operator IN ('<','<=','>','>=','==','!=','IN')",
            name="ck_rule_candidate_operator",
        ),
        sa.CheckConstraint(
            "group_operator IN ('AND','OR')",
            name="ck_rule_candidate_group_op",
        ),
    )

    op.create_index(
        "ix_rule_candidate_document",
        "tbl_scheme_rule_candidate",
        ["source_document_id"],
    )
    op.create_index(
        "ix_rule_candidate_scheme",
        "tbl_scheme_rule_candidate",
        ["scheme_id"],
    )
    op.create_index(
        "ix_rule_candidate_status",
        "tbl_scheme_rule_candidate",
        ["status"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_rule_candidate_status", table_name="tbl_scheme_rule_candidate"
    )
    op.drop_index(
        "ix_rule_candidate_scheme", table_name="tbl_scheme_rule_candidate"
    )
    op.drop_index(
        "ix_rule_candidate_document", table_name="tbl_scheme_rule_candidate"
    )
    op.drop_table("tbl_scheme_rule_candidate")
