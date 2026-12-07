"""add scheme candidate bundle linking tables and foreign keys

Revision ID: 0024_scheme_candidate_linking
Revises: 0023_rule_candidate_ast
Create Date: 2026-12-07 08:45:00.000000

Batch 4A additive migration:
  - Creates tbl_scheme_candidate_bundle to represent a common logical scheme
    identity uniting scheme metadata, required-document, and eligibility AST
    candidates across one or more source documents prior to human review.
  - Adds nullable bundle_id foreign keys (ON DELETE SET NULL) and indexes on
    tbl_scheme_metadata_candidate, tbl_scheme_document_candidate, and
    tbl_scheme_rule_candidate without altering existing candidate rows or
    published scheme tables.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0024_scheme_candidate_linking"
down_revision: str | None = "0023_rule_candidate_ast"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def _table_exists(inspector: sa.Inspector, table_name: str) -> bool:
    return table_name in set(inspector.get_table_names())


def _col_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table_name)}


def _index_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {ix["name"] for ix in inspector.get_indexes(table_name) if ix.get("name")}


def _fk_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {fk["name"] for fk in inspector.get_foreign_keys(table_name) if fk.get("name")}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not _table_exists(inspector, "tbl_scheme_candidate_bundle"):
        op.create_table(
            "tbl_scheme_candidate_bundle",
            sa.Column(
                "bundle_id",
                postgresql.UUID(as_uuid=True),
                primary_key=True,
                server_default=sa.text("gen_random_uuid()"),
            ),
            sa.Column(
                "scheme_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_master.scheme_id",
                    ondelete="SET NULL",
                    name="fk_candidate_bundle_scheme",
                ),
                nullable=True,
            ),
            sa.Column("canonical_scheme_name", sa.String(length=255), nullable=False),
            sa.Column("normalized_name_key", sa.String(length=255), nullable=False),
            sa.Column("official_scheme_identifier", sa.String(length=100), nullable=True),
            sa.Column("normalized_identifier_key", sa.String(length=100), nullable=True),
            sa.Column("department_name", sa.String(length=255), nullable=True),
            sa.Column("scheme_category", sa.String(length=50), nullable=True),
            sa.Column(
                "status",
                sa.String(length=30),
                nullable=False,
                server_default="EXTRACTED",
            ),
            sa.Column(
                "conflicts_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True
            ),
            sa.Column(
                "link_history_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True
            ),
            sa.Column(
                "reviewed_by_user_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_user_account.user_id",
                    ondelete="SET NULL",
                    name="fk_candidate_bundle_reviewer",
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
                name="ck_candidate_bundle_status",
            ),
        )
        op.create_index(
            "ix_candidate_bundle_scheme",
            "tbl_scheme_candidate_bundle",
            ["scheme_id"],
        )
        op.create_index(
            "ix_candidate_bundle_name_key",
            "tbl_scheme_candidate_bundle",
            ["normalized_name_key"],
        )
        op.create_index(
            "ix_candidate_bundle_ident_key",
            "tbl_scheme_candidate_bundle",
            ["normalized_identifier_key"],
        )
        op.create_index(
            "ix_candidate_bundle_status",
            "tbl_scheme_candidate_bundle",
            ["status"],
        )

    for tbl, fk_name, ix_name in (
        (
            "tbl_scheme_metadata_candidate",
            "fk_metadata_candidate_bundle",
            "ix_metadata_candidate_bundle",
        ),
        (
            "tbl_scheme_document_candidate",
            "fk_doc_candidate_bundle",
            "ix_doc_candidate_bundle",
        ),
        (
            "tbl_scheme_rule_candidate",
            "fk_rule_candidate_bundle",
            "ix_rule_candidate_bundle",
        ),
    ):
        cols = _col_names(inspector, tbl)
        fks = _fk_names(inspector, tbl)
        indexes = _index_names(inspector, tbl)
        if "bundle_id" not in cols:
            op.add_column(
                tbl,
                sa.Column("bundle_id", postgresql.UUID(as_uuid=True), nullable=True),
            )
        if fk_name not in fks:
            op.create_foreign_key(
                fk_name,
                tbl,
                "tbl_scheme_candidate_bundle",
                ["bundle_id"],
                ["bundle_id"],
                ondelete="SET NULL",
            )
        if ix_name not in indexes:
            op.create_index(ix_name, tbl, ["bundle_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    for tbl, fk_name, ix_name in (
        (
            "tbl_scheme_rule_candidate",
            "fk_rule_candidate_bundle",
            "ix_rule_candidate_bundle",
        ),
        (
            "tbl_scheme_document_candidate",
            "fk_doc_candidate_bundle",
            "ix_doc_candidate_bundle",
        ),
        (
            "tbl_scheme_metadata_candidate",
            "fk_metadata_candidate_bundle",
            "ix_metadata_candidate_bundle",
        ),
    ):
        if _table_exists(inspector, tbl):
            cols = _col_names(inspector, tbl)
            fks = _fk_names(inspector, tbl)
            indexes = _index_names(inspector, tbl)
            if ix_name in indexes:
                op.drop_index(ix_name, table_name=tbl)
            if fk_name in fks:
                op.drop_constraint(fk_name, tbl, type_="foreignkey")
            if "bundle_id" in cols:
                op.drop_column(tbl, "bundle_id")

    if _table_exists(inspector, "tbl_scheme_candidate_bundle"):
        indexes = _index_names(inspector, "tbl_scheme_candidate_bundle")
        for ix_name in (
            "ix_candidate_bundle_status",
            "ix_candidate_bundle_ident_key",
            "ix_candidate_bundle_name_key",
            "ix_candidate_bundle_scheme",
        ):
            if ix_name in indexes:
                op.drop_index(ix_name, table_name="tbl_scheme_candidate_bundle")
        op.drop_table("tbl_scheme_candidate_bundle")
