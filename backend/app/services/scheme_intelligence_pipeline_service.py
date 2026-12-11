"""Run existing snapshot extraction services as one review-only workflow."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth import UserAccount
from app.models.scheme_discovery_candidate import SchemeDiscoveryCandidate, SchemeDiscoveryDocument
from app.models.scheme_intelligence_run import SchemeIntelligenceRun
from app.models.scheme_metadata_candidate import SchemeDocumentCandidate, SchemeMetadataCandidate
from app.models.scheme_source import SchemeSourceDocument
from app.services.document_extraction_service import extract_snapshot_document
from app.services.eligibility_ast_extraction_service import EligibilityAstExtractionService
from app.services.scheme_metadata_extraction_service import SchemeMetadataExtractionService
from app.services.scheme_intelligence_validation import calculate_completeness, detect_field_conflicts

ProgressCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


async def run_scheme_intelligence(
    db: AsyncSession,
    *,
    run_id: uuid.UUID,
    progress: ProgressCallback,
) -> dict[str, Any]:
    run = await db.get(SchemeIntelligenceRun, run_id)
    if run is None:
        raise ValueError("Scheme intelligence run not found")
    candidate = await db.get(SchemeDiscoveryCandidate, run.discovery_candidate_id)
    if candidate is None:
        raise ValueError("Discovery candidate no longer exists")
    docs = (await db.execute(select(SchemeDiscoveryDocument).where(
        SchemeDiscoveryDocument.candidate_id == candidate.candidate_id,
        SchemeDiscoveryDocument.status == "DOWNLOADED",
        SchemeDiscoveryDocument.source_document_id.is_not(None),
    ).order_by(SchemeDiscoveryDocument.discovered_at))).scalars().all()
    unique_docs: dict[uuid.UUID, SchemeDiscoveryDocument] = {}
    for item in docs:
        if item.source_document_id is not None:
            unique_docs.setdefault(item.source_document_id, item)
    docs = list(unique_docs.values())
    if not docs:
        raise ValueError("No downloaded source snapshots are available for extraction")

    requested_by = await db.get(UserAccount, run.requested_by_user_id) if run.requested_by_user_id else None
    metadata_ids: list[str] = []
    rule_ids: list[str] = []
    snapshot_details: list[dict[str, Any]] = []
    provider_names: set[str] = set()
    missing: set[str] = set()
    conflicts: list[dict[str, Any]] = []
    field_values: dict[str, list[dict[str, Any]]] = {}
    total = len(docs)

    for index, discovery_doc in enumerate(docs, start=1):
        source_doc_id = discovery_doc.source_document_id
        source_snapshot = await db.get(SchemeSourceDocument, source_doc_id)
        if source_snapshot is None:
            conflicts.append({"type": "SNAPSHOT_MISSING", "source_document_id": str(source_doc_id), "requires_review": True})
            continue
        snapshot_details.append({"discovery_document_id": str(discovery_doc.discovery_document_id),
            "source_document_id": str(source_doc_id), "url": discovery_doc.document_url,
            "retrieved_at": source_snapshot.retrieved_at.isoformat() if source_snapshot.retrieved_at else None,
            "content_hash": source_snapshot.content_hash, "version": source_snapshot.version})
        await progress("EXTRACTING", {"stage": "extracting", "documents_done": index - 1, "documents_total": total})
        await extract_snapshot_document(db, source_doc_id, force=False, commit_state_transitions=False)
        metadata, _ = await SchemeMetadataExtractionService(db).extract_metadata_from_snapshot(
            source_doc_id, force_strategy="auto", preferred_provider=run.provider_preference,
            auto_normalize=True, admin_user=requested_by,
        )
        metadata_ids.append(str(metadata.candidate_id))
        if metadata.model_provider:
            provider_names.add(metadata.model_provider)
        missing.update(metadata.missing_fields_json or [])
        conflicts.extend(metadata.conflicts_json or [])
        evidence = metadata.field_evidence_json or {}
        for key in ("scheme_name", "department_name", "objectives", "description", "plain_language_explanation", "benefit_description", "application_procedure", "application_url"):
            value = getattr(metadata, key, None)
            if value:
                field_values.setdefault(key, []).append({"value": value, "candidate_id": str(metadata.candidate_id), "source_document_id": str(source_doc_id), "source_url": discovery_doc.document_url})

        await progress("EXTRACTING", {"stage": "extracting", "documents_done": index, "documents_total": total,
                                      "metadata_candidates": len(metadata_ids)})
        try:
            rule_candidate, _ = await EligibilityAstExtractionService(db).extract_ast_from_snapshot(
                source_doc_id, metadata_candidate_id=metadata.candidate_id,
                force_strategy="auto", preferred_provider=run.provider_preference,
                auto_normalize=True, admin_user=requested_by,
            )
            rule_ids.append(str(rule_candidate.candidate_id))
            if rule_candidate.model_provider:
                provider_names.add(rule_candidate.model_provider)
        except Exception as exc:
            # Metadata/document candidates remain reviewable; rule gaps are explicit.
            conflicts.append({"type": "ELIGIBILITY_EXTRACTION", "source_document_id": str(source_doc_id),
                              "detail": f"Rule extraction failed ({type(exc).__name__}); administrator review required.",
                              "requires_review": True})

    conflicts.extend(detect_field_conflicts(field_values))

    await progress("VALIDATING", {"stage": "validating", "documents_done": total, "documents_total": total})
    required = {"scheme_name", "department_name", "objectives", "description", "eligibility",
                "benefit_description", "required_documents", "application_procedure"}
    metadata_rows = (await db.execute(select(SchemeMetadataCandidate).where(
        SchemeMetadataCandidate.candidate_id.in_([uuid.UUID(cid) for cid in metadata_ids])
    ))).scalars().all()
    extraction_methods = sorted({row.extraction_method for row in metadata_rows})
    present = {field for field in required if field == "eligibility" and rule_ids}
    for row in metadata_rows:
        present.update(field for field in required if field not in {"eligibility", "required_documents"} and getattr(row, field, None))
        if row.benefits_json or row.benefit_description:
            present.add("benefit_description")
    doc_count = (await db.execute(select(SchemeDocumentCandidate.doc_candidate_id).where(
        SchemeDocumentCandidate.metadata_candidate_id.in_([row.candidate_id for row in metadata_rows])
    ))).scalars().first()
    if doc_count:
        present.add("required_documents")
    all_missing = sorted(missing | (required - present))
    completeness = calculate_completeness(required, present)
    result = {
        "schema_version": run.schema_version,
        "discovery_candidate_id": str(candidate.candidate_id),
        "source_documents": snapshot_details,
        "metadata_candidate_ids": metadata_ids,
        "eligibility_candidate_ids": rule_ids,
        "provider": sorted(provider_names) or ["DETERMINISTIC_NLP"],
        "extraction_methods": extraction_methods,
        "llm_status": "LLM extraction recorded" if any(method in {"LLM", "HYBRID"} for method in extraction_methods) else "No LLM result recorded; deterministic candidate output requires administrator review.",
        "completeness_percent": completeness,
        "missing_fields": all_missing,
        "conflicts": conflicts,
        "review_status": "REVIEW_REQUIRED",
        "published": False,
    }
    run.status = "REVIEW_REQUIRED"
    run.result_json = result
    run.progress_json = {"stage": "review_required", "documents_done": total, "documents_total": total}
    run.completed_at = datetime.now(timezone.utc)
    await db.commit()
    return result
