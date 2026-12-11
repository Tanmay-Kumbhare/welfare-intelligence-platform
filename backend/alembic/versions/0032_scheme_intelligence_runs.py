"""Add review-only scheme intelligence extraction runs.

Revision ID: 0032_scheme_intelligence_runs
Revises: 0031_scheme_source_discovery
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0032_scheme_intelligence_runs"
down_revision = "0031_scheme_source_discovery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tbl_scheme_metadata_candidate", sa.Column("objectives", sa.Text()))
    op.add_column("tbl_scheme_metadata_candidate", sa.Column("plain_language_explanation", sa.Text()))
    op.add_column("tbl_scheme_metadata_candidate", sa.Column("application_procedure", sa.Text()))
    op.drop_constraint("ck_background_job_type", "tbl_background_job", type_="check")
    op.create_check_constraint("ck_background_job_type", "tbl_background_job", "job_type IN ('SOURCE_FETCH','RESOURCE_FETCH','SOURCE_DISCOVERY','SCHEME_INTELLIGENCE')")
    op.drop_constraint("ck_background_job_status", "tbl_background_job", type_="check")
    op.create_check_constraint("ck_background_job_status", "tbl_background_job", "status IN ('QUEUED','RUNNING','CRAWLING','DISCOVERING_LINKS','DOWNLOADING_DOCUMENTS','IDENTIFYING_SCHEMES','EXTRACTING','VALIDATING','RETRY_WAIT','SUCCEEDED','FAILED')")
    op.create_table(
        "tbl_scheme_intelligence_run",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("discovery_candidate_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_discovery_candidate.candidate_id", ondelete="CASCADE"), nullable=False),
        sa.Column("background_job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_background_job.job_id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("requested_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_user_account.user_id", ondelete="SET NULL")),
        sa.Column("status", sa.String(24), nullable=False, server_default="QUEUED"),
        sa.Column("schema_version", sa.String(40), nullable=False, server_default="scheme-intelligence-v1"),
        sa.Column("provider_preference", sa.String(40)),
        sa.Column("progress_json", postgresql.JSONB()),
        sa.Column("result_json", postgresql.JSONB()),
        sa.Column("error_detail", sa.Text()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('QUEUED','EXTRACTING','VALIDATING','REVIEW_REQUIRED','FAILED')", name="ck_scheme_intelligence_run_status"),
    )
    op.create_index("ix_intelligence_run_candidate", "tbl_scheme_intelligence_run", ["discovery_candidate_id", "created_at"])
    op.create_index("ix_intelligence_run_status", "tbl_scheme_intelligence_run", ["status", "created_at"])
    op.execute("ALTER TABLE tbl_scheme_intelligence_run ENABLE ROW LEVEL SECURITY")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                EXECUTE 'REVOKE ALL ON TABLE tbl_scheme_intelligence_run FROM anon';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                EXECUTE 'REVOKE ALL ON TABLE tbl_scheme_intelligence_run FROM authenticated';
            END IF;
        END $$;
    """)


def downgrade() -> None:
    op.drop_table("tbl_scheme_intelligence_run")
    op.drop_column("tbl_scheme_metadata_candidate", "application_procedure")
    op.drop_column("tbl_scheme_metadata_candidate", "plain_language_explanation")
    op.drop_column("tbl_scheme_metadata_candidate", "objectives")
    op.drop_constraint("ck_background_job_status", "tbl_background_job", type_="check")
    op.create_check_constraint("ck_background_job_status", "tbl_background_job", "status IN ('QUEUED','RUNNING','CRAWLING','DISCOVERING_LINKS','DOWNLOADING_DOCUMENTS','IDENTIFYING_SCHEMES','RETRY_WAIT','SUCCEEDED','FAILED')")
    op.drop_constraint("ck_background_job_type", "tbl_background_job", type_="check")
    op.create_check_constraint("ck_background_job_type", "tbl_background_job", "job_type IN ('SOURCE_FETCH','RESOURCE_FETCH','SOURCE_DISCOVERY')")
