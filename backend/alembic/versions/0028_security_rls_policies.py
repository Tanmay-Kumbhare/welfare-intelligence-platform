"""Enable PostgreSQL Row-Level Security (RLS) on citizen, auth, and audit tables.

Revision ID: 0028_security_rls_policies
Revises: 0027_fact_provenance
Create Date: 2026-12-06 18:45:00.000000

Defense-in-depth for Supabase / PostgreSQL:
  - Enables ROW LEVEL SECURITY on all tables storing user accounts, session hashes,
    citizen profiles, uploaded documents, profile facts, submissions, assessments,
    and admin audit logs.
  - Because no permissive policies are granted to PostgREST 'anon' or 'authenticated'
    roles, direct Data API access with public anon keys is default-denied.
  - FastAPI backend connecting as table owner / postgres role continues operating
    normally without FORCE ROW LEVEL SECURITY.
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic (max 32 chars)
revision: str = "0028_security_rls_policies"
down_revision: str | None = "0027_fact_provenance"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_PROTECTED_TABLES: tuple[str, ...] = (
    "tbl_user_account",
    "tbl_user_role",
    "tbl_user_session",
    "tbl_citizen_master",
    "tbl_demographic_profile",
    "tbl_financial_profile",
    "tbl_location_profile",
    "tbl_education_profile",
    "tbl_employment_profile",
    "tbl_family_member",
    "tbl_agriculture_profile",
    "tbl_disability_profile",
    "tbl_asset_profile",
    "tbl_education_record",
    "tbl_citizen_document",
    "tbl_profile_fact",
    "tbl_profile_fact_provenance",
    "tbl_eligibility_assessment",
    "tbl_form_submission",
    "tbl_form_answer",
    "tbl_admin_audit_log",
)


def upgrade() -> None:
    for table_name in _PROTECTED_TABLES:
        op.execute(
            f"""
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_name = '{table_name}'
                ) THEN
                    EXECUTE 'ALTER TABLE public.{table_name} ENABLE ROW LEVEL SECURITY';
                    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                        EXECUTE 'REVOKE ALL ON TABLE public.{table_name} FROM anon';
                    END IF;
                    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                        EXECUTE 'REVOKE ALL ON TABLE public.{table_name} FROM authenticated';
                    END IF;
                END IF;
            END
            $$;
            """
        )


def downgrade() -> None:
    for table_name in _PROTECTED_TABLES:
        op.execute(
            f"""
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_name = '{table_name}'
                ) THEN
                    EXECUTE 'ALTER TABLE public.{table_name} DISABLE ROW LEVEL SECURITY';
                END IF;
            END
            $$;
            """
        )
