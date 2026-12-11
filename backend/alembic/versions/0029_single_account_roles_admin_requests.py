"""Enforce one account type and add reviewed admin access requests.

Revision ID: 0029_single_account_roles
Revises: 0028_security_rls_policies
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0029_single_account_roles"
down_revision = "0028_security_rls_policies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing dual-role accounts become admin-only. Citizen profile rows remain
    # intact for provenance/history but are no longer part of the account role.
    op.execute(sa.text("""
        DELETE FROM tbl_user_role citizen_role
        USING tbl_user_role admin_role
        WHERE citizen_role.user_id = admin_role.user_id
          AND citizen_role.role = 'CITIZEN'
          AND admin_role.role = 'ADMIN'
    """))
    op.create_table(
        "tbl_admin_access_request",
        sa.Column("request_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_user_account.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="PENDING"),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("reviewed_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_user_account.user_id", ondelete="SET NULL"), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.CheckConstraint("status IN ('PENDING', 'APPROVED', 'REJECTED')", name="ck_admin_access_request_status"),
    )
    op.create_index("ix_tbl_admin_access_request_user_id", "tbl_admin_access_request", ["user_id"])
    op.create_index("uq_admin_access_request_pending_user", "tbl_admin_access_request", ["user_id"], unique=True, postgresql_where=sa.text("status = 'PENDING'"))
    op.create_index("ix_admin_access_request_status_requested", "tbl_admin_access_request", ["status", "requested_at"])
    op.execute("ALTER TABLE tbl_admin_access_request ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("tbl_admin_access_request")
    # Restore the pre-migration default role set for administrator accounts.
    op.execute(sa.text("""
        INSERT INTO tbl_user_role (user_role_id, user_id, role)
        SELECT gen_random_uuid(), admin_role.user_id, 'CITIZEN'
        FROM tbl_user_role admin_role
        WHERE admin_role.role = 'ADMIN'
          AND NOT EXISTS (
              SELECT 1 FROM tbl_user_role citizen_role
              WHERE citizen_role.user_id = admin_role.user_id
                AND citizen_role.role = 'CITIZEN'
          )
    """))
