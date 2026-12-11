"""add justified foreign key and submission composite indexes

Revision ID: 0018_foreign_key_indexes
Revises: 0017_rag_document_chunks
Create Date: 2026-12-04 17:15:00.000000

Adds missing B-tree indexes on high-traffic foreign keys and composite
submission lookup columns identified in the Phase 4C P1A schema/query audit:
  - tbl_citizen_document (citizen_id)
  - tbl_scheme_document_master (scheme_id)
  - tbl_scheme_rule_group (scheme_id)
  - tbl_eligibility_assessment (scheme_id)
  - tbl_form_submission (citizen_id, form_id, status)

Note: tbl_eligibility_assessment (rule_version_id) was intentionally omitted
because no current application query predicates on that column and the target
tbl_scheme_rule_version rows are append-only/immutable.

Uses standard transactional DDL rather than CREATE INDEX CONCURRENTLY because
alembic/env.py executes migrations inside an explicit transaction block.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0018_foreign_key_indexes"
down_revision: str | None = "0017_rag_document_chunks"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


_INDEXES: tuple[tuple[str, str, list[str]], ...] = (
    ("ix_citizen_document_citizen", "tbl_citizen_document", ["citizen_id"]),
    ("ix_scheme_document_scheme", "tbl_scheme_document_master", ["scheme_id"]),
    ("ix_rule_group_scheme", "tbl_scheme_rule_group", ["scheme_id"]),
    ("ix_assessment_scheme", "tbl_eligibility_assessment", ["scheme_id"]),
    (
        "ix_form_submission_citizen_form_status",
        "tbl_form_submission",
        ["citizen_id", "form_id", "status"],
    ),
)


def _existing_index_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {
        idx["name"]
        for idx in inspector.get_indexes(table_name)
        if idx.get("name")
    }


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for index_name, table_name, columns in _INDEXES:
        if index_name not in _existing_index_names(inspector, table_name):
            op.create_index(index_name, table_name, columns, unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for index_name, table_name, _columns in reversed(_INDEXES):
        if index_name in _existing_index_names(inspector, table_name):
            op.drop_index(index_name, table_name=table_name)
