"""
Scheme publication version ORM model (Batch 4B).

Tables:
  - tbl_scheme_publication_version    Immutable snapshots of coordinated scheme
                                      metadata, required-document requirements,
                                      and active eligibility rule versions.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base

if TYPE_CHECKING:  # pragma: no cover
    from app.models.auth import UserAccount
    from app.models.scheme import SchemeMaster
    from app.models.scheme_candidate_bundle import SchemeCandidateBundle
    from app.models.scheme_rule_version import SchemeRuleVersion

PUBLICATION_STATUSES = (
    "ACTIVE",
    "SUPERSEDED",
    "ROLLED_BACK",
)

PUBLICATION_MODES = (
    "METADATA_ONLY",
    "DOCUMENTS_ONLY",
    "RULES_ONLY",
    "COORDINATED",
    "SELECTED_COMPONENTS",
    "ROLLBACK",
)


class SchemePublicationVersion(Base):
    """Immutable coordinated scheme publication snapshot and rollback anchor."""

    __tablename__ = "tbl_scheme_publication_version"
    __table_args__ = (
        UniqueConstraint("scheme_id", "publication_number", name="uq_scheme_pub_number"),
        CheckConstraint(
            "status IN ('ACTIVE','SUPERSEDED','ROLLED_BACK')",
            name="ck_scheme_pub_status",
        ),
        CheckConstraint(
            "publish_mode IN ('METADATA_ONLY','DOCUMENTS_ONLY','RULES_ONLY','COORDINATED','SELECTED_COMPONENTS','ROLLBACK')",
            name="ck_scheme_pub_mode",
        ),
        Index("ix_scheme_pub_scheme_status", "scheme_id", "status"),
        Index("ix_scheme_pub_bundle", "bundle_id"),
        Index("ix_scheme_pub_sig_hash", "scheme_id", "source_signature_hash"),
        Index(
            "uq_scheme_pub_active",
            "scheme_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )

    publication_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    scheme_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_master.scheme_id",
            ondelete="CASCADE",
            name="fk_scheme_pub_scheme",
        ),
        nullable=False,
    )
    bundle_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_candidate_bundle.bundle_id",
            ondelete="SET NULL",
            name="fk_scheme_pub_bundle",
        ),
        nullable=True,
    )
    publication_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")
    publish_mode: Mapped[str] = mapped_column(String(40), nullable=False)

    published_components_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False
    )
    metadata_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False
    )
    previous_metadata_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True
    )
    documents_snapshot_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False
    )
    previous_documents_snapshot_json: Mapped[list[dict[str, Any]] | None] = (
        mapped_column(JSONB, nullable=True)
    )

    rule_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_rule_version.version_id",
            ondelete="SET NULL",
            name="fk_scheme_pub_rule_version",
        ),
        nullable=True,
    )
    previous_rule_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    source_signature_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    rolled_back_from_publication_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    change_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    published_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_user_account.user_id",
            ondelete="SET NULL",
            name="fk_scheme_pub_publisher",
        ),
        nullable=True,
    )
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    scheme: Mapped[SchemeMaster] = relationship()
    bundle: Mapped[SchemeCandidateBundle | None] = relationship()
    rule_version: Mapped[SchemeRuleVersion | None] = relationship()
    publisher: Mapped[UserAccount | None] = relationship()

    def __repr__(self) -> str:
        return (
            f"<SchemePublicationVersion {self.publication_id} "
            f"scheme={self.scheme_id} p{self.publication_number} ({self.status})>"
        )


__all__ = [
    "PUBLICATION_MODES",
    "PUBLICATION_STATUSES",
    "SchemePublicationVersion",
]
