"""extend rule candidate table for unified AST bundles and provenance

Revision ID: 0023_rule_candidate_ast
Revises: 0022_metadata_candidates
Create Date: 2026-12-07 00:15:00.000000

Batch 3B additive migration:
  Extends tbl_scheme_rule_candidate to safely store complete nested AST
  bundles (AND / OR / NOT / EXCLUSION / IN / NOT_IN / EXISTS / NOT_EXISTS /
  DATE_* operators), links to NORMALIZED, EXTRACTED_TEXT, and Batch 3A
  metadata candidates, per-condition provenance, validation status/warnings,
  and candidate AST revision history without breaking existing rows.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0023_rule_candidate_ast"
down_revision: str | None = "0022_metadata_candidates"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def _col_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {col["name"] for col in inspector.get_columns(table_name)}


def _check_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {c["name"] for c in inspector.get_check_constraints(table_name) if c.get("name")}


def _index_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {ix["name"] for ix in inspector.get_indexes(table_name) if ix.get("name")}


def _fk_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {fk["name"] for fk in inspector.get_foreign_keys(table_name) if fk.get("name")}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tbl = "tbl_scheme_rule_candidate"

    cols = _col_names(inspector, tbl)
    checks = _check_names(inspector, tbl)
    fks = _fk_names(inspector, tbl)
    indexes = _index_names(inspector, tbl)

    # Expand operator and group_operator check constraints to full AstEvaluator grammar
    if "ck_rule_candidate_operator" in checks:
        op.drop_constraint("ck_rule_candidate_operator", tbl, type_="check")
    op.create_check_constraint(
        "ck_rule_candidate_operator",
        tbl,
        "operator IN ('<','<=','>','>=','==','!=','IN','NOT_IN','EXISTS','NOT_EXISTS',"
        "'DATE_BEFORE','DATE_ON_OR_BEFORE','DATE_AFTER','DATE_ON_OR_AFTER','AST_BUNDLE')",
    )

    if "ck_rule_candidate_group_op" in checks:
        op.drop_constraint("ck_rule_candidate_group_op", tbl, type_="check")
    op.create_check_constraint(
        "ck_rule_candidate_group_op",
        tbl,
        "group_operator IN ('AND','OR','NOT')",
    )

    # Add nullable Batch 3B AST & provenance columns
    if "normalized_content_id" not in cols:
        op.add_column(
            tbl,
            sa.Column(
                "normalized_content_id",
                postgresql.UUID(as_uuid=True),
                nullable=True,
            ),
        )
    if "extracted_content_id" not in cols:
        op.add_column(
            tbl,
            sa.Column(
                "extracted_content_id",
                postgresql.UUID(as_uuid=True),
                nullable=True,
            ),
        )
    if "metadata_candidate_id" not in cols:
        op.add_column(
            tbl,
            sa.Column(
                "metadata_candidate_id",
                postgresql.UUID(as_uuid=True),
                nullable=True,
            ),
        )
    if "source_content_hash" not in cols:
        op.add_column(tbl, sa.Column("source_content_hash", sa.String(length=64), nullable=True))
    if "extraction_version" not in cols:
        op.add_column(tbl, sa.Column("extraction_version", sa.String(length=50), nullable=True))
    if "ast_schema_version" not in cols:
        op.add_column(tbl, sa.Column("ast_schema_version", sa.String(length=30), nullable=True))
    if "original_source_text" not in cols:
        op.add_column(tbl, sa.Column("original_source_text", sa.Text(), nullable=True))
    if "validation_status" not in cols:
        op.add_column(
            tbl,
            sa.Column(
                "validation_status",
                sa.String(length=30),
                nullable=True,
                server_default="VALID",
            ),
        )
    if "validation_warnings" not in cols:
        op.add_column(
            tbl,
            sa.Column("validation_warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        )
    if "condition_provenance_json" not in cols:
        op.add_column(
            tbl,
            sa.Column(
                "condition_provenance_json",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=True,
            ),
        )
    if "candidate_version" not in cols:
        op.add_column(
            tbl,
            sa.Column("candidate_version", sa.Integer(), nullable=True, server_default="1"),
        )
    if "ast_history_json" not in cols:
        op.add_column(
            tbl,
            sa.Column("ast_history_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        )

    if "fk_rule_candidate_norm_content" not in fks:
        op.create_foreign_key(
            "fk_rule_candidate_norm_content",
            tbl,
            "tbl_scheme_source_content",
            ["normalized_content_id"],
            ["content_id"],
            ondelete="SET NULL",
        )
    if "fk_rule_candidate_ext_content" not in fks:
        op.create_foreign_key(
            "fk_rule_candidate_ext_content",
            tbl,
            "tbl_scheme_source_content",
            ["extracted_content_id"],
            ["content_id"],
            ondelete="SET NULL",
        )
    if "fk_rule_candidate_metadata_cand" not in fks:
        op.create_foreign_key(
            "fk_rule_candidate_metadata_cand",
            tbl,
            "tbl_scheme_metadata_candidate",
            ["metadata_candidate_id"],
            ["candidate_id"],
            ondelete="SET NULL",
        )

    if "ix_rule_candidate_metadata_cand" not in indexes:
        op.create_index("ix_rule_candidate_metadata_cand", tbl, ["metadata_candidate_id"])

    if "ck_rule_candidate_validation_status" not in checks:
        op.create_check_constraint(
            "ck_rule_candidate_validation_status",
            tbl,
            "validation_status IS NULL OR validation_status IN ('VALID','NEEDS_REVIEW','INVALID')",
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tbl = "tbl_scheme_rule_candidate"

    cols = _col_names(inspector, tbl)
    checks = _check_names(inspector, tbl)
    fks = _fk_names(inspector, tbl)
    indexes = _index_names(inspector, tbl)

    if "ck_rule_candidate_validation_status" in checks:
        op.drop_constraint("ck_rule_candidate_validation_status", tbl, type_="check")
    if "ix_rule_candidate_metadata_cand" in indexes:
        op.drop_index("ix_rule_candidate_metadata_cand", table_name=tbl)

    for fk_name in (
        "fk_rule_candidate_metadata_cand",
        "fk_rule_candidate_ext_content",
        "fk_rule_candidate_norm_content",
    ):
        if fk_name in fks:
            op.drop_constraint(fk_name, tbl, type_="foreignkey")

    for col_name in (
        "ast_history_json",
        "candidate_version",
        "condition_provenance_json",
        "validation_warnings",
        "validation_status",
        "original_source_text",
        "ast_schema_version",
        "extraction_version",
        "source_content_hash",
        "metadata_candidate_id",
        "extracted_content_id",
        "normalized_content_id",
    ):
        if col_name in cols:
            op.drop_column(tbl, col_name)

    # Coerce any Batch 3B extended operator rows cleanly before restoring strict check constraints
    op.execute(
        sa.text(
            "UPDATE tbl_scheme_rule_candidate SET operator = '==' "
            "WHERE operator NOT IN ('<','<=','>','>=','==','!=','IN')"
        )
    )
    op.execute(
        sa.text(
            "UPDATE tbl_scheme_rule_candidate SET group_operator = 'AND' "
            "WHERE group_operator NOT IN ('AND','OR')"
        )
    )

    if "ck_rule_candidate_group_op" in checks:
        op.drop_constraint("ck_rule_candidate_group_op", tbl, type_="check")
    op.create_check_constraint(
        "ck_rule_candidate_group_op",
        tbl,
        "group_operator IN ('AND','OR')",
    )

    if "ck_rule_candidate_operator" in checks:
        op.drop_constraint("ck_rule_candidate_operator", tbl, type_="check")
    op.create_check_constraint(
        "ck_rule_candidate_operator",
        tbl,
        "operator IN ('<','<=','>','>=','==','!=','IN')",
    )
