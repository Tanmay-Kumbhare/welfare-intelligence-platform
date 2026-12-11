"""Add state and reviewable changes for scheduled source monitoring."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0033_source_monitoring"
down_revision = "0032_scheme_intelligence_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name, type_ in (
        ("objectives", sa.Text()),
        ("plain_language_explanation", sa.Text()),
        ("application_procedure", sa.Text()),
        ("official_eligibility_text", sa.Text()),
        ("target_beneficiaries", sa.Text()),
        ("alternate_names_json", postgresql.JSONB()),
        ("benefits_json", postgresql.JSONB()),
    ):
        op.add_column("tbl_scheme_master", sa.Column(name, type_, nullable=True))
    op.create_table(
        "tbl_scheme_source_monitor_state",
        sa.Column("source_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_source.source_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True)),
        sa.Column("next_check_at", sa.DateTime(timezone=True)),
        sa.Column("last_status", sa.String(20), nullable=False, server_default="NEVER"),
        sa.Column("last_job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_background_job.job_id", ondelete="SET NULL")),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("last_status IN ('NEVER','QUEUED','RUNNING','COMPLETED','FAILED')", name="ck_source_monitor_status"),
    )
    op.create_index("ix_source_monitor_next_check", "tbl_scheme_source_monitor_state", ["next_check_at"])
    op.create_table(
        "tbl_scheme_source_change",
        sa.Column("change_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_source.source_id", ondelete="CASCADE"), nullable=False),
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_source_resource.resource_id", ondelete="SET NULL")),
        sa.Column("previous_document_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_source_document.source_document_id", ondelete="SET NULL")),
        sa.Column("current_document_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_source_document.source_document_id", ondelete="CASCADE"), nullable=False),
        sa.Column("candidate_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_scheme_discovery_candidate.candidate_id", ondelete="SET NULL")),
        sa.Column("change_type", sa.String(30), nullable=False),
        sa.Column("materiality", sa.String(20), nullable=False, server_default="UNKNOWN"),
        sa.Column("review_status", sa.String(20), nullable=False, server_default="NEW"),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("comparison_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("reviewed_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tbl_user_account.user_id", ondelete="SET NULL")),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("change_type IN ('NEW_DOCUMENT','UPDATED_DOCUMENT')", name="ck_source_change_type"),
        sa.CheckConstraint("materiality IN ('POTENTIAL','NON_MATERIAL','UNKNOWN')", name="ck_source_change_materiality"),
        sa.CheckConstraint("review_status IN ('NEW','REVIEWED','IGNORED')", name="ck_source_change_review"),
        sa.UniqueConstraint("source_id", "current_document_id", name="uq_source_change_current_doc"),
    )
    op.create_index("ix_source_change_reviewed_detected", "tbl_scheme_source_change", ["review_status", "detected_at"])
    for table in ("tbl_scheme_source_monitor_state", "tbl_scheme_source_change"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN EXECUTE 'REVOKE ALL ON TABLE {table} FROM anon'; END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN EXECUTE 'REVOKE ALL ON TABLE {table} FROM authenticated'; END IF;
        END $$;""")


def downgrade() -> None:
    op.drop_table("tbl_scheme_source_change")
    op.drop_table("tbl_scheme_source_monitor_state")
    for name in ("benefits_json", "alternate_names_json", "target_beneficiaries", "official_eligibility_text", "application_procedure", "plain_language_explanation", "objectives"):
        op.drop_column("tbl_scheme_master", name)
