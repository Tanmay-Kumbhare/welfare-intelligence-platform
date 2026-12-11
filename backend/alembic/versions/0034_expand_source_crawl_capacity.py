"""Allow a portal discovery run to cover large scheme catalogues.

Revision ID: 0034_expand_source_crawl_capacity
Revises: 0033_source_monitoring
"""
from alembic import op


revision = "0034_expand_crawl_capacity"
down_revision = "0033_source_monitoring"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_scheme_source_discovery_limits", "tbl_scheme_source", type_="check")
    op.create_check_constraint(
        "ck_scheme_source_discovery_limits",
        "tbl_scheme_source",
        "monitor_interval_hours BETWEEN 1 AND 720 AND crawl_max_depth BETWEEN 0 AND 5 AND crawl_page_limit BETWEEN 1 AND 300",
    )
    op.alter_column("tbl_scheme_source", "crawl_max_depth", server_default="3")
    op.alter_column("tbl_scheme_source", "crawl_page_limit", server_default="250")


def downgrade() -> None:
    # Restore the prior supported maximum while retaining each source row.
    # Crawl limits are operational settings; capping them keeps the old schema
    # valid without affecting snapshots or discovery history.
    op.execute("UPDATE tbl_scheme_source SET crawl_page_limit = 100 WHERE crawl_page_limit > 100")
    op.drop_constraint("ck_scheme_source_discovery_limits", "tbl_scheme_source", type_="check")
    op.create_check_constraint(
        "ck_scheme_source_discovery_limits",
        "tbl_scheme_source",
        "monitor_interval_hours BETWEEN 1 AND 720 AND crawl_max_depth BETWEEN 0 AND 5 AND crawl_page_limit BETWEEN 1 AND 100",
    )
    op.alter_column("tbl_scheme_source", "crawl_max_depth", server_default="2")
    op.alter_column("tbl_scheme_source", "crawl_page_limit", server_default="30")
