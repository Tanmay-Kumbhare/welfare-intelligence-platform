"""Add durable background job and attempt records.

Revision ID: 0030_durable_background_jobs
Revises: 0029_single_account_roles
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0030_durable_background_jobs"
down_revision = "0029_single_account_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tbl_background_job",
        sa.Column("job_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("job_type", sa.String(40), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="QUEUED"),
        sa.Column("payload_json", postgresql.JSONB(), nullable=False),
        sa.Column("idempotency_key", sa.String(160), nullable=False, unique=True),
        sa.Column("requested_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_user_account.user_id", ondelete="SET NULL")),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("result_json", postgresql.JSONB()),
        sa.Column("last_error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("job_type IN ('SOURCE_FETCH','RESOURCE_FETCH')", name="ck_background_job_type"),
        sa.CheckConstraint("status IN ('QUEUED','RUNNING','RETRY_WAIT','SUCCEEDED','FAILED')", name="ck_background_job_status"),
        sa.CheckConstraint("attempt_count >= 0 AND max_attempts > 0", name="ck_background_job_attempts"),
    )
    op.create_index("ix_background_job_claim", "tbl_background_job", ["status", "available_at", "created_at"])
    op.create_index("ix_background_job_requester", "tbl_background_job", ["requested_by_user_id", "created_at"])
    op.create_table(
        "tbl_background_job_attempt",
        sa.Column("attempt_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_background_job.job_id", ondelete="CASCADE"), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="RUNNING"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.String(80)),
        sa.Column("error_detail", sa.Text()),
        sa.CheckConstraint("status IN ('RUNNING','SUCCEEDED','FAILED')", name="ck_background_job_attempt_status"),
        sa.UniqueConstraint("job_id", "attempt_number", name="uq_background_job_attempt_number"),
    )
    op.create_index("ix_tbl_background_job_attempt_job_id", "tbl_background_job_attempt", ["job_id"])
    op.execute("ALTER TABLE tbl_background_job ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tbl_background_job_attempt ENABLE ROW LEVEL SECURITY")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                EXECUTE 'REVOKE ALL ON TABLE tbl_background_job FROM anon';
                EXECUTE 'REVOKE ALL ON TABLE tbl_background_job_attempt FROM anon';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                EXECUTE 'REVOKE ALL ON TABLE tbl_background_job FROM authenticated';
                EXECUTE 'REVOKE ALL ON TABLE tbl_background_job_attempt FROM authenticated';
            END IF;
        END $$;
    """)


def downgrade() -> None:
    op.drop_table("tbl_background_job_attempt")
    op.drop_table("tbl_background_job")
