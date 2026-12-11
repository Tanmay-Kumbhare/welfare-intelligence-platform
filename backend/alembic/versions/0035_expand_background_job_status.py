"""Allow descriptive background job progress states to fit in status column.

Revision ID: 0035_expand_background_job_status
Revises: 0034_expand_crawl_capacity
"""
from alembic import op
import sqlalchemy as sa


revision = "0035_expand_job_status"
down_revision = "0034_expand_crawl_capacity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "tbl_background_job",
        "status",
        existing_type=sa.String(length=20),
        type_=sa.String(length=40),
        existing_nullable=False,
        existing_server_default="QUEUED",
    )


def downgrade() -> None:
    # PostgreSQL refuses this narrowing if a longer descriptive status is still
    # stored. That failure is deliberate: do not truncate active job state.
    op.alter_column(
        "tbl_background_job",
        "status",
        existing_type=sa.String(length=40),
        type_=sa.String(length=20),
        existing_nullable=False,
        existing_server_default="QUEUED",
    )
