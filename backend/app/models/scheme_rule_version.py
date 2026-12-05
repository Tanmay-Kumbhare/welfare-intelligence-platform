"""
Scheme rule version ORM model.

Stores immutable snapshots of governed canonical eligibility rule ASTs
(CandidateGroup trees in PostgreSQL JSONB) per scheme.

Tables:
  - tbl_scheme_rule_version    Immutable published eligibility rule AST versions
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
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base

if TYPE_CHECKING:  # pragma: no cover
    from app.models.auth import UserAccount
    from app.models.scheme import SchemeMaster
    from app.models.scheme_rule_candidate import SchemeRuleCandidate

# Controlled version statuses
RULE_VERSION_STATUSES = (
    "ACTIVE",
    "SUPERSEDED",
    "ROLLED_BACK",
)


class SchemeRuleVersion(Base):
    """
    Immutable published eligibility rule version.

    The versioned canonical AST (rule_tree) is the authoritative governed
    source of truth for eligibility evaluation. Each version row is strictly
    append-only and immutable.

    Invariants:
      - rule_tree and tree_hash cannot be NULL.
      - (scheme_id, version_number) is unique.
      - Never directly mutates existing historical rows.
    """

    __tablename__ = "tbl_scheme_rule_version"
    __table_args__ = (
        UniqueConstraint(
            "scheme_id", "version_number", name="uq_scheme_rule_version_number"
        ),
        CheckConstraint(
            "status IN ('ACTIVE','SUPERSEDED','ROLLED_BACK')",
            name="ck_rule_version_status",
        ),
        Index("ix_scheme_rule_version_lookup", "scheme_id", "status"),
        Index("ix_scheme_rule_version_scheme", "scheme_id"),
    )

    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    scheme_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_master.scheme_id",
            ondelete="CASCADE",
            name="fk_rule_version_scheme",
        ),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="ACTIVE"
    )
    # Canonical CandidateGroup recursive AST in JSONB
    rule_tree: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # SHA-256 hash of canonical rule tree representation for tamper-proofing
    tree_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Human-readable summary of policy changes in this version
    change_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Optional reference to candidate rule that triggered publication
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_scheme_rule_candidate.candidate_id",
            ondelete="SET NULL",
            name="fk_rule_version_candidate",
        ),
        nullable=True,
    )

    # Governance: publisher and approver accounts
    published_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_user_account.user_id",
            ondelete="SET NULL",
            name="fk_rule_version_publisher",
        ),
        nullable=True,
    )
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "tbl_user_account.user_id",
            ondelete="SET NULL",
            name="fk_rule_version_approver",
        ),
        nullable=True,
    )

    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    scheme: Mapped[SchemeMaster] = relationship(
        back_populates="rule_versions",
        foreign_keys=[scheme_id],
    )
    candidate: Mapped[SchemeRuleCandidate | None] = relationship(
        foreign_keys=[candidate_id],
    )
    published_by: Mapped[UserAccount | None] = relationship(
        foreign_keys=[published_by_user_id],
    )
    approved_by: Mapped[UserAccount | None] = relationship(
        foreign_keys=[approved_by_user_id],
    )

    def __repr__(self) -> str:
        return f"<SchemeRuleVersion {self.version_id} scheme={self.scheme_id} v{self.version_number} ({self.status})>"
