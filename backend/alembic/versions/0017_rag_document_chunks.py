"""rag document chunks with pgvector and hybrid search

Revision ID: 0017_rag_document_chunks
Revises: 0016_document_ocr_fields
Create Date: 2026-12-05 13:20:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0017_rag_document_chunks"
down_revision: str | None = "0016_document_ocr_fields"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "tbl_rag_document_chunks",
        sa.Column(
            "chunk_id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "scheme_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tbl_scheme_master.scheme_id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("chunk_type", sa.String(length=50), nullable=False),
        sa.Column("chunk_text", sa.Text(), nullable=False),
        sa.Column("parent_text", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.Column(
            "chunk_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("chunk_id"),
    )

    # Generated tsvector column for fast BM25/keyword hybrid search
    op.execute(
        "ALTER TABLE tbl_rag_document_chunks "
        "ADD COLUMN tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(chunk_text, ''))) STORED"
    )

    op.create_index("ix_rag_chunks_scheme_id", "tbl_rag_document_chunks", ["scheme_id"])
    op.create_index("ix_rag_chunks_content_hash", "tbl_rag_document_chunks", ["content_hash"])
    op.execute(
        "CREATE INDEX ix_rag_chunks_tsv ON tbl_rag_document_chunks USING GIN (tsv)"
    )
    op.execute(
        "CREATE INDEX ix_rag_chunks_embedding_hnsw ON tbl_rag_document_chunks "
        "USING hnsw (embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    op.drop_table("tbl_rag_document_chunks")
