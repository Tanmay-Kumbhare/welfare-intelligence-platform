"""add coordinated scheme publication version table

Revision ID: 0025_scheme_publication_versions
Revises: 0024_scheme_candidate_linking
Create Date: 2026-12-07 09:30:00.000000

Batch 4B additive migration:
  - Creates tbl_scheme_publication_version storing immutable snapshots of
    coordinated scheme metadata, required-document checklists, and linked
    SchemeRuleVersion records per publication/rollback event.
  - Enforces monotonic publication_number per scheme and a partial unique
    index allowing at most one ACTIVE publication per scheme_id.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0025_scheme_publication_versions"
down_revision: str | None = "0024_scheme_candidate_linking"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def _table_exists(inspector: sa.Inspector, table_name: str) -> bool:
    return table_name in set(inspector.get_table_names())


def _index_names(inspector: sa.Inspector, table_name: str) -> set[str]:
    return {ix["name"] for ix in inspector.get_indexes(table_name) if ix.get("name")}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not _table_exists(inspector, "tbl_scheme_publication_version"):
        op.create_table(
            "tbl_scheme_publication_version",
            sa.Column(
                "publication_id",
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
                    name="fk_scheme_pub_scheme",
                ),
                nullable=False,
            ),
            sa.Column(
                "bundle_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_candidate_bundle.bundle_id",
                    ondelete="SET NULL",
                    name="fk_scheme_pub_bundle",
                ),
                nullable=True,
            ),
            sa.Column("publication_number", sa.Integer(), nullable=False),
            sa.Column(
                "status",
                sa.String(length=30),
                nullable=False,
                server_default="ACTIVE",
            ),
            sa.Column("publish_mode", sa.String(length=40), nullable=False),
            sa.Column(
                "published_components_json",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
            ),
            sa.Column(
                "metadata_snapshot_json",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
            ),
            sa.Column(
                "previous_metadata_snapshot_json",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=True,
            ),
            sa.Column(
                "documents_snapshot_json",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
            ),
            sa.Column(
                "previous_documents_snapshot_json",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=True,
            ),
            sa.Column(
                "rule_version_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_scheme_rule_version.version_id",
                    ondelete="SET NULL",
                    name="fk_scheme_pub_rule_version",
                ),
                nullable=True,
            ),
            sa.Column(
                "previous_rule_version_id",
                postgresql.UUID(as_uuid=True),
                nullable=True,
            ),
            sa.Column("source_signature_hash", sa.String(length=64), nullable=False),
            sa.Column(
                "rolled_back_from_publication_id",
                postgresql.UUID(as_uuid=True),
                nullable=True,
            ),
            sa.Column("change_summary", sa.Text(), nullable=True),
            sa.Column(
                "published_by_user_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "tbl_user_account.user_id",
                    ondelete="SET NULL",
                    name="fk_scheme_pub_publisher",
                ),
                nullable=True,
            ),
            sa.Column(
                "published_at",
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
            sa.UniqueConstraint(
                "scheme_id", "publication_number", name="uq_scheme_pub_number"
            ),
            sa.CheckConstraint(
                "status IN ('ACTIVE','SUPERSEDED','ROLLED_BACK')",
                name="ck_scheme_pub_status",
            ),
            sa.CheckConstraint(
                "publish_mode IN ('METADATA_ONLY','DOCUMENTS_ONLY','RULES_ONLY','COORDINATED','SELECTED_COMPONENTS','ROLLBACK')",
                name="ck_scheme_pub_mode",
            ),
        )
        op.create_index(
            "ix_scheme_pub_scheme_status",
            "tbl_scheme_publication_version",
            ["scheme_id", "status"],
        )
        op.create_index(
            "ix_scheme_pub_bundle",
            "tbl_scheme_publication_version",
            ["bundle_id"],
        )
        op.create_index(
            "ix_scheme_pub_sig_hash",
            "tbl_scheme_publication_version",
            ["scheme_id", "source_signature_hash"],
        )
        op.create_index(
            "uq_scheme_pub_active",
            "tbl_scheme_publication_version",
            ["scheme_id"],
            unique=True,
            postgresql_where=sa.text("status = 'ACTIVE'"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if _table_exists(inspector, "tbl_scheme_publication_version"):
        indexes = _index_names(inspector, "tbl_scheme_publication_version")
        for ix_name in (
            "uq_scheme_pub_active",
            "ix_scheme_pub_sig_hash",
            "ix_scheme_pub_bundle",
            "ix_scheme_pub_scheme_status",
        ):
            if ix_name in indexes:
                op.drop_index(ix_name, table_name="tbl_scheme_publication_version")
        op.drop_table("tbl_scheme_publication_version")
