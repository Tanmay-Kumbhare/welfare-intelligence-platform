"""
Admin audit trail service — the single place that writes tbl_admin_audit_log.

Every admin mutation route creates an ``AdminAuditService`` and calls
``record(...)`` in the SAME database session/transaction as the mutation.
``record`` only flushes; ``get_db`` owns the commit. That means a failed audit
INSERT aborts the whole request, so a successful mutation can never exist
without its audit row.

Denied security-sensitive attempts (self-demotion, last-admin revocation) are
the one exception: there is no mutation to protect, so the route records the
denial and commits explicitly before raising its 4xx response.

Safety rules:
  * snapshots contain only the business fields selected below — never
    password hashes, tokens, token hashes, sessions, or credentials;
  * datetimes/dates/UUIDs are converted to JSON-safe primitives;
  * long free-text fields are clipped so a single block dump cannot bloat
    the trail.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Iterable

from sqlalchemy.ext.asyncio import AsyncSession

from app.cache import defer_admin_stats_invalidation
from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount
from app.models.form import FormQuestion
from app.models.scheme import (
    SchemeDocumentMaster,
    SchemeEligibilityRule,
    SchemeMaster,
    SchemeRuleGroup,
)
from app.models.scheme_source import (
    SchemeRuleProvenance,
    SchemeSource,
    SchemeSourceDocument,
    SchemeSourceResource,
)

# Outcome vocabulary for the trail.
OUTCOME_SUCCESS = "SUCCESS"
OUTCOME_FAILED = "FAILED"
OUTCOME_DENIED = "DENIED"

_TEXT_LIMIT = 2000


# ----------------------------------------------------------------------
# JSON-safe value helpers
# ----------------------------------------------------------------------


def _iso(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _uuid_str(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def _clip(value: Any, limit: int = _TEXT_LIMIT) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "…[clipped]"
    return value


def _row(**fields: Any) -> dict[str, Any]:
    """Drop None keys so before/after states stay compact and readable."""
    return {key: value for key, value in fields.items() if value is not None}


# ----------------------------------------------------------------------
# Per-entity snapshots (safe fields only)
# ----------------------------------------------------------------------


def scheme_state(scheme: SchemeMaster | None) -> dict[str, Any] | None:
    if scheme is None:
        return None
    return _row(
        scheme_id=_uuid_str(scheme.scheme_id),
        scheme_name=scheme.scheme_name,
        department_name=scheme.department_name,
        scheme_category=scheme.scheme_category,
        target_persona=scheme.target_persona,
        status=scheme.status,
        description=_clip(scheme.description),
        benefit_description=_clip(scheme.benefit_description),
        start_date=_iso(scheme.start_date),
        end_date=_iso(scheme.end_date),
        official_source_url=scheme.official_source_url,
        application_url=scheme.application_url,
        official_scheme_identifier=scheme.official_scheme_identifier,
        source_type=scheme.source_type,
        source_name=scheme.source_name,
        source_url=scheme.source_url,
        application_window_type=scheme.application_window_type,
        group_combining_operator=scheme.group_combining_operator,
        scheme_version=scheme.scheme_version,
        last_verified_at=_iso(scheme.last_verified_at),
        last_verified_at_ts=_iso(scheme.last_verified_at_ts),
        last_updated_at=_iso(scheme.last_updated_at),
    )


def rule_group_state(group: SchemeRuleGroup | None) -> dict[str, Any] | None:
    if group is None:
        return None
    return _row(
        group_id=_uuid_str(group.group_id),
        scheme_id=_uuid_str(group.scheme_id),
        group_name=group.group_name,
        intra_group_operator=group.intra_group_operator,
        group_priority=group.group_priority,
    )


def rule_state(rule: SchemeEligibilityRule | None) -> dict[str, Any] | None:
    if rule is None:
        return None
    return _row(
        rule_id=_uuid_str(rule.rule_id),
        scheme_id=_uuid_str(rule.scheme_id),
        group_id=_uuid_str(rule.group_id),
        parameter_name=rule.parameter_name,
        operator=rule.operator,
        required_value=rule.required_value,
        rule_description=_clip(rule.rule_description),
        rule_priority=rule.rule_priority,
        failure_stage_code=rule.failure_stage_code,
        remedy_template=_clip(rule.remedy_template),
    )


def document_state(document: SchemeDocumentMaster | None) -> dict[str, Any] | None:
    if document is None:
        return None
    return _row(
        document_id=_uuid_str(document.document_id),
        scheme_id=_uuid_str(document.scheme_id),
        document_type=document.document_type,
        mandatory_flag=document.mandatory_flag,
        description=_clip(document.description),
    )


def source_state(source: SchemeSource | None) -> dict[str, Any] | None:
    if source is None:
        return None
    return _row(
        source_id=_uuid_str(source.source_id),
        source_name=source.source_name,
        source_type=source.source_type,
        base_url=source.base_url,
        authority_name=source.authority_name,
        source_kind=source.source_kind,
        seed_scheme_name=source.seed_scheme_name,
        allowed_domains=source.allowed_domains,
        monitor_interval_hours=source.monitor_interval_hours,
        crawl_max_depth=source.crawl_max_depth,
        crawl_page_limit=source.crawl_page_limit,
        status=source.status,
    )


def source_document_state(
    document: SchemeSourceDocument | None,
) -> dict[str, Any] | None:
    if document is None:
        return None
    return _row(
        source_document_id=_uuid_str(document.source_document_id),
        source_id=_uuid_str(document.source_id),
        scheme_id=_uuid_str(document.scheme_id),
        document_name=document.document_name,
        document_url=document.document_url,
        language=document.language,
        detected_language=document.detected_language,
        language_detection_method=document.language_detection_method,
        language_confidence=document.language_confidence,
        language_overridden=document.language_overridden,
        translation_status=document.translation_status,
        version=document.version,
        content_hash=document.content_hash,
        processing_status=document.processing_status,
    )


def provenance_state(
    provenance: SchemeRuleProvenance | None,
) -> dict[str, Any] | None:
    if provenance is None:
        return None
    return _row(
        rule_provenance_id=_uuid_str(provenance.rule_provenance_id),
        rule_id=_uuid_str(provenance.rule_id),
        source_document_id=_uuid_str(provenance.source_document_id),
        source_text=_clip(provenance.source_text),
        source_section=provenance.source_section,
        source_reference=provenance.source_reference,
        extraction_method=provenance.extraction_method,
        verification_status=provenance.verification_status,
        verified_at=_iso(provenance.verified_at),
    )


def roles_state(user: UserAccount | None, roles: Iterable[str]) -> dict[str, Any]:
    return _row(
        user_id=_uuid_str(getattr(user, "user_id", None)),
        email=getattr(user, "email", None),
        roles=sorted(roles),
    )


def resource_state(resource: SchemeSourceResource | None) -> dict[str, Any] | None:
    if resource is None:
        return None
    return _row(
        resource_id=_uuid_str(resource.resource_id),
        source_id=_uuid_str(resource.source_id),
        resource_name=resource.resource_name,
        resource_url=resource.resource_url,
        resource_type=resource.resource_type,
        language=resource.language,
        status=resource.status,
        is_application_portal=resource.is_application_portal,
        notes=_clip(resource.notes),
    )


def citizen_verification_state(citizen: Any) -> dict[str, Any] | None:
    if citizen is None:
        return None
    return _row(
        citizen_id=_uuid_str(citizen.citizen_id),
        verification_status=citizen.verification_status,
    )


def _safe_fact_attr(fact: Any, name: str) -> Any:
    """Read an attribute without triggering lazy/expired IO on an AsyncSession."""
    try:
        from sqlalchemy import inspect as sa_inspect

        state = sa_inspect(fact)
        if name in state.unloaded:
            return None
    except Exception:
        pass
    return getattr(fact, name, None)


def profile_fact_state(fact: Any) -> dict[str, Any] | None:
    if fact is None:
        return None
    return _row(
        fact_id=_uuid_str(_safe_fact_attr(fact, "fact_id")),
        citizen_id=_uuid_str(_safe_fact_attr(fact, "citizen_id")),
        fact_code=_safe_fact_attr(fact, "fact_code"),
        fact_value=_clip(_safe_fact_attr(fact, "fact_value")),
        data_type=_safe_fact_attr(fact, "data_type"),
        source=_safe_fact_attr(fact, "source"),
        verified=_safe_fact_attr(fact, "verified"),
        verification_status=_safe_fact_attr(fact, "verification_status"),
        updated_at=_iso(_safe_fact_attr(fact, "updated_at")),
    )


def form_question_state(question: FormQuestion | None) -> dict[str, Any] | None:
    if question is None:
        return None
    return _row(
        question_id=_uuid_str(question.question_id),
        question_code=question.question_code,
        question_text=_clip(question.question_text),
        placeholder=_clip(question.placeholder),
        help_text=_clip(question.help_text),
        required=question.required,
    )


# ----------------------------------------------------------------------
# Service
# ----------------------------------------------------------------------


class AdminAuditService:
    """Writes append-only audit rows inside the caller's transaction."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def record(
        self,
        *,
        actor: UserAccount | None,
        action: str,
        entity_type: str,
        entity_id: uuid.UUID | None = None,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        outcome: str = OUTCOME_SUCCESS,
    ) -> AdminAuditLog:
        entry = AdminAuditLog(
            actor_user_id=getattr(actor, "user_id", None),
            actor_email=getattr(actor, "email", None),
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before_state=before,
            after_state=after,
            context=context,
            outcome=outcome,
        )
        self.db.add(entry)
        # Flush only: the request transaction owns the commit. A failure here
        # rolls back the mutation too, which is the intended coupling.
        await self.db.flush()
        defer_admin_stats_invalidation(self.db)
        return entry
