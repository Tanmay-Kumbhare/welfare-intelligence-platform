"""Scheme rule versioning foundation: tbl_scheme_rule_version.

Revision ID: 0014_scheme_rule_version
Revises: 0013_scheme_rule_candidate
Create Date: 2026-10-25

Additive, fully reversible migration.
Creates tbl_scheme_rule_version for immutable published eligibility rule
ASTs per scheme. Adds active_rule_version_id to tbl_scheme_master and
rule_version_id, scheme_version_number to tbl_eligibility_assessment.

Invariants:
- Additive only: does not remove or rewrite existing tables, columns, or data.
- Reversible: downgrade removes added columns and drops the table cleanly.
- Existing schemes continue functioning via legacy 2-level engine (active_rule_version_id is nullable).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014_scheme_rule_version"
down_revision: str | None = "0013_scheme_rule_candidate"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    # 1. Create tbl_scheme_rule_version
    op.create_table(
        "tbl_scheme_rule_version",
        sa.Column(
            "version_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "scheme_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "tbl_scheme_master.scheme_id",
                ondelete="CASCADE",
                name="fk_rule_version_scheme",
            ),
            nullable=False,
        ),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(30),
            nullable=False,
            server_default="ACTIVE",
        ),
        sa.Column("rule_tree", postgresql.JSONB(), nullable=False),
        sa.Column("tree_hash", sa.String(64), nullable=False),
        sa.Column("change_summary", sa.Text(), nullable=True),
        sa.Column(
            "candidate_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "tbl_scheme_rule_candidate.candidate_id",
                ondelete="SET NULL",
                name="fk_rule_version_candidate",
            ),
            nullable=True,
        ),
        sa.Column(
            "published_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "tbl_user_account.user_id",
                ondelete="SET NULL",
                name="fk_rule_version_publisher",
            ),
            nullable=True,
        ),
        sa.Column(
            "approved_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "tbl_user_account.user_id",
                ondelete="SET NULL",
                name="fk_rule_version_approver",
            ),
            nullable=True,
        ),
        sa.Column(
            "published_at",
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
        sa.UniqueConstraint(
            "scheme_id", "version_number", name="uq_scheme_rule_version_number"
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE','SUPERSEDED','ROLLED_BACK')",
            name="ck_rule_version_status",
        ),
    )

    op.create_index(
        "ix_scheme_rule_version_lookup",
        "tbl_scheme_rule_version",
        ["scheme_id", "status"],
    )
    op.create_index(
        "ix_scheme_rule_version_scheme",
        "tbl_scheme_rule_version",
        ["scheme_id"],
    )

    # 2. Add active_rule_version_id to tbl_scheme_master
    op.add_column(
        "tbl_scheme_master",
        sa.Column(
            "active_rule_version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "tbl_scheme_rule_version.version_id",
                ondelete="SET NULL",
                name="fk_scheme_active_rule_version",
            ),
            nullable=True,
        ),
    )

    # 3. Add rule_version_id and scheme_version_number to tbl_eligibility_assessment
    op.add_column(
        "tbl_eligibility_assessment",
        sa.Column(
            "rule_version_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "tbl_scheme_rule_version.version_id",
                ondelete="SET NULL",
                name="fk_assessment_rule_version",
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "tbl_eligibility_assessment",
        sa.Column("scheme_version_number", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    # 1. Remove assessment columns
    op.drop_constraint(
        "fk_assessment_rule_version",
        "tbl_eligibility_assessment",
        type_="foreignkey",
    )
    op.drop_column("tbl_eligibility_assessment", "scheme_version_number")
    op.drop_column("tbl_eligibility_assessment", "rule_version_id")

    # 2. Remove scheme master column
    op.drop_constraint(
        "fk_scheme_active_rule_version",
        "tbl_scheme_master",
        type_="foreignkey",
    )
    op.drop_column("tbl_scheme_master", "active_rule_version_id")

    # 3. Drop indexes and table
    op.drop_index(
        "ix_scheme_rule_version_scheme", table_name="tbl_scheme_rule_version"
    )
    op.drop_index(
        "ix_scheme_rule_version_lookup", table_name="tbl_scheme_rule_version"
    )
    op.drop_table("tbl_scheme_rule_version")
