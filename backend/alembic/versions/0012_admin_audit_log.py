"""Admin security + audit foundation: tbl_admin_audit_log.

Additive, fully reversible migration. Creates one new append-only table; no
existing table, column, or row is touched.

Append-only by design: the application exposes no UPDATE/DELETE route for
audit rows. ``actor_user_id`` is ON DELETE SET NULL so deleting an
administrator never destroys the trail; ``actor_email`` keeps attribution.

Indexes cover the expected read patterns (filter by actor, action, entity,
and newest-first listing) without over-indexing.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_admin_audit_log"
down_revision: str | None = "0011_source_resource_foundation"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "tbl_admin_audit_log",
        sa.Column(
            "audit_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "actor_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "tbl_user_account.user_id",
                ondelete="SET NULL",
                name="fk_admin_audit_actor",
            ),
            nullable=True,
        ),
        sa.Column("actor_email", sa.String(255), nullable=True),
        sa.Column("action", sa.String(50), nullable=False),
        sa.Column("entity_type", sa.String(50), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("before_state", postgresql.JSONB, nullable=True),
        sa.Column("after_state", postgresql.JSONB, nullable=True),
        sa.Column("context", postgresql.JSONB, nullable=True),
        sa.Column(
            "outcome",
            sa.String(20),
            nullable=False,
            server_default=sa.text("'SUCCESS'"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )

    op.create_index("ix_audit_actor", "tbl_admin_audit_log", ["actor_user_id"])
    op.create_index("ix_audit_action", "tbl_admin_audit_log", ["action"])
    op.create_index(
        "ix_audit_entity",
        "tbl_admin_audit_log",
        ["entity_type", "entity_id"],
    )
    op.create_index("ix_audit_created", "tbl_admin_audit_log", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_audit_created", table_name="tbl_admin_audit_log")
    op.drop_index("ix_audit_entity", table_name="tbl_admin_audit_log")
    op.drop_index("ix_audit_action", table_name="tbl_admin_audit_log")
    op.drop_index("ix_audit_actor", table_name="tbl_admin_audit_log")
    op.drop_table("tbl_admin_audit_log")
