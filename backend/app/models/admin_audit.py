"""
Append-only admin audit trail.

Table:
  - tbl_admin_audit_log     One immutable record per administrative action.

Design notes
------------
* Append-only from the application's perspective: this model exposes no
  update lifecycle hooks and the API layer intentionally provides NO write,
  update, or delete route for it. Rows are only ever INSERTed.
* ``actor_email`` is a denormalized snapshot because user accounts can be
  deleted; ``actor_user_id`` is ON DELETE SET NULL so the audit row survives.
* ``before_state`` / ``after_state`` hold only the safe, business-relevant
  fields selected by ``app/services/admin_audit_service.py``. Passwords,
  tokens, hashes, and session material are never captured.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


class AdminAuditLog(Base):
    __tablename__ = "tbl_admin_audit_log"

    audit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Nullable so deleting an administrator never destroys their audit trail.
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tbl_user_account.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    actor_email: Mapped[str | None] = mapped_column(String(255), nullable=True)

    action: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )

    before_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # Why/what extra context: denial reason, run status, requested roles, ...
    context: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    # SUCCESS | FAILED | DENIED — failure information for security events.
    outcome: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="SUCCESS"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        Index("ix_audit_actor", "actor_user_id"),
        Index("ix_audit_action", "action"),
        Index("ix_audit_entity", "entity_type", "entity_id"),
        Index("ix_audit_created", "created_at"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<AdminAuditLog {self.action} {self.entity_type} {self.entity_id}>"
