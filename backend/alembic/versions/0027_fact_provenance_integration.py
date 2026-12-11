"""Citizen profile facts and document provenance integration

Revision ID: 0027_fact_provenance
Revises: 0026_doc_extraction_comparison
Create Date: 2026-12-07 10:05:00.000000

Integrated from origin/main (originally prefixed 0019/0015_fact_provenance)
and chained cleanly after 0026_doc_extraction_comparison.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0027_fact_provenance"
down_revision: str | None = "0026_doc_extraction_comparison"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def _column_exists(inspector: sa.Inspector, table_name: str, column_name: str) -> bool:
    return column_name in {col["name"] for col in inspector.get_columns(table_name)}


def _index_exists(inspector: sa.Inspector, table_name: str, index_name: str) -> bool:
    return index_name in {idx["name"] for idx in inspector.get_indexes(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # 1. Profile fact verification status
    if not _column_exists(inspector, "tbl_profile_fact", "verification_status"):
        op.add_column(
            "tbl_profile_fact",
            sa.Column(
                "verification_status",
                sa.String(length=30),
                nullable=False,
                server_default="USER_PROVIDED",
            ),
        )
    if not _index_exists(
        inspector, "tbl_profile_fact", "ix_profile_fact_verification_status"
    ):
        op.create_index(
            "ix_profile_fact_verification_status",
            "tbl_profile_fact",
            ["verification_status"],
        )

    # 2. Provenance audit columns and document lookup index
    provenance_columns: list[tuple[str, sa.Column]] = [
        ("previous_value", sa.Column("previous_value", sa.Text(), nullable=True)),
        ("new_value", sa.Column("new_value", sa.Text(), nullable=True)),
        (
            "action_performed",
            sa.Column("action_performed", sa.String(length=50), nullable=True),
        ),
        (
            "acting_user_id",
            sa.Column("acting_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        ),
        ("reason", sa.Column("reason", sa.Text(), nullable=True)),
    ]
    for col_name, col_def in provenance_columns:
        if not _column_exists(inspector, "tbl_profile_fact_provenance", col_name):
            op.add_column("tbl_profile_fact_provenance", col_def)

    if not _index_exists(
        inspector, "tbl_profile_fact_provenance", "ix_fact_provenance_document"
    ):
        op.create_index(
            "ix_fact_provenance_document",
            "tbl_profile_fact_provenance",
            ["document_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if _index_exists(
        inspector, "tbl_profile_fact_provenance", "ix_fact_provenance_document"
    ):
        op.drop_index(
            "ix_fact_provenance_document", table_name="tbl_profile_fact_provenance"
        )

    for col_name in (
        "reason",
        "acting_user_id",
        "action_performed",
        "new_value",
        "previous_value",
    ):
        if _column_exists(inspector, "tbl_profile_fact_provenance", col_name):
            op.drop_column("tbl_profile_fact_provenance", col_name)

    if _index_exists(
        inspector, "tbl_profile_fact", "ix_profile_fact_verification_status"
    ):
        op.drop_index(
            "ix_profile_fact_verification_status", table_name="tbl_profile_fact"
        )
    if _column_exists(inspector, "tbl_profile_fact", "verification_status"):
        op.drop_column("tbl_profile_fact", "verification_status")
