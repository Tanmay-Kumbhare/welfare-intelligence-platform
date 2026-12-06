"""Phase 4: Citizen Profile Facts and Document Provenance Integration

Revision ID: 0015_fact_provenance
Revises: 0014_doc_extraction_comparison
Create Date: 2026-11-06 15:30:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic (max 32 chars)
revision: str = "0015_fact_provenance"
down_revision: str | None = "0014_doc_extraction_comparison"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    # 1. Profile Fact verification status
    op.add_column(
        "tbl_profile_fact",
        sa.Column(
            "verification_status",
            sa.String(length=30),
            nullable=False,
            server_default="USER_PROVIDED",
        ),
    )
    op.create_index(
        "ix_profile_fact_verification_status",
        "tbl_profile_fact",
        ["verification_status"],
    )

    # 2. Provenance audit columns
    op.add_column(
        "tbl_profile_fact_provenance",
        sa.Column("previous_value", sa.Text(), nullable=True),
    )
    op.add_column(
        "tbl_profile_fact_provenance",
        sa.Column("new_value", sa.Text(), nullable=True),
    )
    op.add_column(
        "tbl_profile_fact_provenance",
        sa.Column("action_performed", sa.String(length=50), nullable=True),
    )
    op.add_column(
        "tbl_profile_fact_provenance",
        sa.Column("acting_user_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "tbl_profile_fact_provenance",
        sa.Column("reason", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_fact_provenance_document",
        "tbl_profile_fact_provenance",
        ["document_id"],
    )


def downgrade() -> None:
    # 1. Drop provenance columns and index
    op.drop_index("ix_fact_provenance_document", table_name="tbl_profile_fact_provenance")
    op.drop_column("tbl_profile_fact_provenance", "reason")
    op.drop_column("tbl_profile_fact_provenance", "acting_user_id")
    op.drop_column("tbl_profile_fact_provenance", "action_performed")
    op.drop_column("tbl_profile_fact_provenance", "new_value")
    op.drop_column("tbl_profile_fact_provenance", "previous_value")

    # 2. Drop profile fact column and index
    op.drop_index("ix_profile_fact_verification_status", table_name="tbl_profile_fact")
    op.drop_column("tbl_profile_fact", "verification_status")

