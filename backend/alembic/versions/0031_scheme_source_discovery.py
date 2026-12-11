"""Add source discovery candidates and progress-capable job types.

Revision ID: 0031_scheme_source_discovery
Revises: 0030_durable_background_jobs
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0031_scheme_source_discovery"
down_revision = "0030_durable_background_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tbl_scheme_source", sa.Column("source_kind", sa.String(30), nullable=False, server_default="PORTAL"))
    op.add_column("tbl_scheme_source", sa.Column("seed_scheme_name", sa.String(255)))
    op.add_column("tbl_scheme_source", sa.Column("allowed_domains", postgresql.JSONB(), nullable=False, server_default="[]"))
    op.add_column("tbl_scheme_source", sa.Column("monitor_interval_hours", sa.Integer(), nullable=False, server_default="168"))
    op.add_column("tbl_scheme_source", sa.Column("crawl_max_depth", sa.Integer(), nullable=False, server_default="2"))
    op.add_column("tbl_scheme_source", sa.Column("crawl_page_limit", sa.Integer(), nullable=False, server_default="30"))
    op.execute("UPDATE tbl_scheme_source SET source_kind = 'GR_PDF' WHERE source_type = 'GOVERNMENT_PDF'")
    op.create_check_constraint("ck_scheme_source_kind", "tbl_scheme_source", "source_kind IN ('PORTAL','SCHEME_PAGE','GR_PDF','NOTIFICATION')")
    op.create_check_constraint("ck_scheme_source_discovery_limits", "tbl_scheme_source", "monitor_interval_hours BETWEEN 1 AND 720 AND crawl_max_depth BETWEEN 0 AND 5 AND crawl_page_limit BETWEEN 1 AND 100")

    op.add_column("tbl_background_job", sa.Column("progress_json", postgresql.JSONB()))
    op.add_column("tbl_background_job", sa.Column("retry_parent_job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_background_job.job_id", ondelete="SET NULL")))
    op.drop_constraint("ck_background_job_type", "tbl_background_job", type_="check")
    op.create_check_constraint("ck_background_job_type", "tbl_background_job", "job_type IN ('SOURCE_FETCH','RESOURCE_FETCH','SOURCE_DISCOVERY')")
    op.drop_constraint("ck_background_job_status", "tbl_background_job", type_="check")
    op.create_check_constraint("ck_background_job_status", "tbl_background_job", "status IN ('QUEUED','RUNNING','CRAWLING','DISCOVERING_LINKS','DOWNLOADING_DOCUMENTS','IDENTIFYING_SCHEMES','RETRY_WAIT','SUCCEEDED','FAILED')")

    op.create_table(
        "tbl_scheme_discovery_candidate",
        sa.Column("candidate_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_source.source_id", ondelete="CASCADE"), nullable=False),
        sa.Column("discovery_job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_background_job.job_id", ondelete="SET NULL")),
        sa.Column("source_resource_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_source_resource.resource_id", ondelete="SET NULL")),
        sa.Column("matched_scheme_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_master.scheme_id", ondelete="SET NULL")),
        sa.Column("scheme_name", sa.String(255), nullable=False),
        sa.Column("department_name", sa.String(255)),
        sa.Column("scheme_url", sa.String(1000), nullable=False),
        sa.Column("normalized_url", sa.String(1000), nullable=False),
        sa.Column("source_url", sa.String(1000), nullable=False),
        sa.Column("discovery_timestamp", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("processing_status", sa.String(30), nullable=False, server_default="DISCOVERED"),
        sa.Column("review_status", sa.String(20), nullable=False, server_default="DISCOVERED"),
        sa.Column("match_status", sa.String(30), nullable=False, server_default="UNCERTAIN"),
        sa.Column("match_confidence", sa.Float()),
        sa.Column("evidence_json", postgresql.JSONB()),
        sa.Column("error_detail", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("processing_status IN ('DISCOVERED','DOWNLOADING','READY_FOR_EXTRACTION','FAILED')", name="ck_discovery_candidate_processing"),
        sa.CheckConstraint("review_status IN ('DISCOVERED','SELECTED','EXCLUDED')", name="ck_discovery_candidate_review"),
        sa.CheckConstraint("match_status IN ('NEW','EXACT_MATCH','POTENTIAL_DUPLICATE','UNCERTAIN')", name="ck_discovery_candidate_match"),
        sa.UniqueConstraint("source_id", "normalized_url", name="uq_discovery_candidate_source_url"),
    )
    op.create_index("ix_discovery_candidate_review", "tbl_scheme_discovery_candidate", ["review_status", "processing_status", "discovery_timestamp"])
    op.create_index("ix_discovery_candidate_job", "tbl_scheme_discovery_candidate", ["discovery_job_id"])
    op.create_table(
        "tbl_scheme_discovery_document",
        sa.Column("discovery_document_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("candidate_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_discovery_candidate.candidate_id", ondelete="CASCADE"), nullable=False),
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_source_resource.resource_id", ondelete="SET NULL")),
        sa.Column("source_document_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_source_document.source_document_id", ondelete="SET NULL")),
        sa.Column("document_url", sa.String(1000), nullable=False),
        sa.Column("document_title", sa.String(500)),
        sa.Column("document_type", sa.String(40), nullable=False, server_default="OTHER"),
        sa.Column("status", sa.String(20), nullable=False, server_default="DISCOVERED"),
        sa.Column("error_detail", sa.Text()),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('DISCOVERED','DOWNLOADING','DOWNLOADED','FAILED','EXCLUDED')", name="ck_discovery_document_status"),
        sa.UniqueConstraint("candidate_id", "document_url", name="uq_discovery_document_candidate_url"),
    )
    op.create_index("ix_discovery_document_resource", "tbl_scheme_discovery_document", ["resource_id"])
    op.execute("ALTER TABLE tbl_scheme_discovery_candidate ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tbl_scheme_discovery_document ENABLE ROW LEVEL SECURITY")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                EXECUTE 'REVOKE ALL ON TABLE tbl_scheme_discovery_candidate FROM anon';
                EXECUTE 'REVOKE ALL ON TABLE tbl_scheme_discovery_document FROM anon';
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                EXECUTE 'REVOKE ALL ON TABLE tbl_scheme_discovery_candidate FROM authenticated';
                EXECUTE 'REVOKE ALL ON TABLE tbl_scheme_discovery_document FROM authenticated';
            END IF;
        END $$;
    """)


def downgrade() -> None:
    op.drop_table("tbl_scheme_discovery_document")
    op.drop_table("tbl_scheme_discovery_candidate")
    op.drop_constraint("ck_background_job_status", "tbl_background_job", type_="check")
    op.create_check_constraint("ck_background_job_status", "tbl_background_job", "status IN ('QUEUED','RUNNING','RETRY_WAIT','SUCCEEDED','FAILED')")
    op.drop_constraint("ck_background_job_type", "tbl_background_job", type_="check")
    op.create_check_constraint("ck_background_job_type", "tbl_background_job", "job_type IN ('SOURCE_FETCH','RESOURCE_FETCH')")
    op.drop_column("tbl_background_job", "retry_parent_job_id")
    op.drop_column("tbl_background_job", "progress_json")
    op.drop_constraint("ck_scheme_source_discovery_limits", "tbl_scheme_source", type_="check")
    op.drop_constraint("ck_scheme_source_kind", "tbl_scheme_source", type_="check")
    for column in ("crawl_page_limit", "crawl_max_depth", "monitor_interval_hours", "allowed_domains", "seed_scheme_name", "source_kind"):
        op.drop_column("tbl_scheme_source", column)
