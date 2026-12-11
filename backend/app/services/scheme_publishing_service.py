"""
Controlled Scheme Publishing & Version Management Service (Batch 4B).

Coordinates explicit, atomic, auditable publication and rollback across:
  - Approved scheme metadata candidates  -> tbl_scheme_master
  - Approved document candidates         -> tbl_scheme_document_master
  - Approved & valid AST rule candidates -> RulePublishingService / SchemeRuleVersion
  - Immutable coordinated snapshots      -> tbl_scheme_publication_version

Safety & Concurrency Guarantees:
  - Preview is strictly read-only (zero writes / zero flushes).
  - Never publishes unapproved, INVALID, or unresolved NEEDS_REVIEW candidates.
  - Never silently deletes existing required documents or overwrites populated
    metadata fields when candidates omit them.
  - Serializes concurrent publishes per bundle and scheme via SELECT ... FOR UPDATE.
  - Wraps coordinated writes in a transaction savepoint (begin_nested) so any
    partial failure rolls back the complete operation cleanly.
  - Delegates eligibility rule versioning & rollback directly to RulePublishingService
    without modifying EligibilityEngine or AstEvaluator.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount
from app.models.scheme import SchemeDocumentMaster, SchemeMaster
from app.models.scheme_candidate_bundle import SchemeCandidateBundle
from app.models.scheme_metadata_candidate import (
    SchemeDocumentCandidate,
    SchemeMetadataCandidate,
)
from app.models.scheme_publication_version import SchemePublicationVersion
from app.models.scheme_rule_candidate import SchemeRuleCandidate
from app.models.scheme_rule_version import SchemeRuleVersion
from app.models.scheme_source import SchemeSource, SchemeSourceContent, SchemeSourceDocument
from app.schemas.scheme_publication import (
    BundlePublishPreviewRequest,
    BundlePublishRequest,
    BundlePublishSelectionRequest,
    PreviewDocumentAction,
    PreviewFieldChange,
    SchemePublicationHistoryItemOut,
    SchemePublicationPreviewOut,
    SchemePublicationRollbackRequest,
    SchemePublicationVersionOut,
)
from app.services.admin_audit_service import AdminAuditService
from app.services.document_admin_service import (
    REQUIRED_DOCUMENT_TYPES,
    DocumentAdminError,
    DocumentAdminService,
)
from app.services.eligibility_ast_extraction_service import validate_and_ground_ast
from app.services.rule_extraction_service import ExtractionError, RuleExtractionService
from app.services.rule_publishing_service import RulePublishingError, RulePublishingService
from app.services.scheme_admin_service import (
    APPLICATION_WINDOW_TYPES,
    SCHEME_CATEGORIES,
    SCHEME_PERSONAS,
    SCHEME_SOURCE_TYPES,
    SchemeAdminError,
    SchemeAdminService,
)
from app.services.scheme_candidate_linking_service import (
    _analyze_bundle_conflicts_and_duplicates,
    normalize_scheme_identifier,
)
from app.services.scheme_metadata_extraction_service import _map_canonical_document_type
from app.utils.rule_hash import canonicalize_tree, hash_rule_tree

_METADATA_PUBLISH_FIELDS = (
    "scheme_name",
    "official_scheme_identifier",
    "department_name",
    "scheme_category",
    "target_persona",
    "description",
    "benefit_description",
    "objectives",
    "plain_language_explanation",
    "application_procedure",
    "benefits_json",
    "application_url",
    "official_source_url",
    "application_window_type",
    "start_date",
    "end_date",
)


class SchemePublishingError(Exception):
    """Raised when scheme publication preview, publish, or rollback fails."""

    def __init__(self, detail: str, status_code: int = 400) -> None:
        self.detail = detail
        self.status_code = status_code
        super().__init__(detail)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _serialize_val(val: Any) -> Any:
    if isinstance(val, (date, datetime)):
        return val.isoformat()
    if isinstance(val, uuid.UUID):
        return str(val)
    return val


def _snapshot_scheme_metadata(scheme: SchemeMaster | None) -> dict[str, Any]:
    if scheme is None:
        return {}
    return {
        "scheme_name": scheme.scheme_name,
        "official_scheme_identifier": scheme.official_scheme_identifier,
        "department_name": scheme.department_name,
        "scheme_category": scheme.scheme_category,
        "target_persona": scheme.target_persona,
        "description": scheme.description,
        "benefit_description": scheme.benefit_description,
        "objectives": scheme.objectives,
        "plain_language_explanation": scheme.plain_language_explanation,
        "application_procedure": scheme.application_procedure,
        "benefits_json": scheme.benefits_json,
        "application_url": scheme.application_url,
        "official_source_url": scheme.official_source_url,
        "application_window_type": scheme.application_window_type,
        "start_date": _serialize_val(scheme.start_date),
        "end_date": _serialize_val(scheme.end_date),
        "status": scheme.status,
        "group_combining_operator": scheme.group_combining_operator,
        "source_type": scheme.source_type,
        "source_name": scheme.source_name,
        "source_url": scheme.source_url,
        "scheme_version": int(scheme.scheme_version or 1),
        "active_rule_version_id": (
            str(scheme.active_rule_version_id)
            if scheme.active_rule_version_id
            else None
        ),
    }


def _snapshot_scheme_documents(
    docs: list[SchemeDocumentMaster],
) -> list[dict[str, Any]]:
    items = [
        {
            "document_type": d.document_type,
            "mandatory_flag": bool(d.mandatory_flag),
            "description": d.description,
        }
        for d in docs
    ]
    return sorted(items, key=lambda item: item["document_type"])


def _determine_publish_mode(req: BundlePublishSelectionRequest) -> str:
    flags = (req.publish_metadata, req.publish_documents, req.publish_rules)
    if flags == (True, True, True):
        return "COORDINATED"
    if flags == (True, False, False):
        return "METADATA_ONLY"
    if flags == (False, True, False):
        return "DOCUMENTS_ONLY"
    if flags == (False, False, True):
        return "RULES_ONLY"
    return "SELECTED_COMPONENTS"


@dataclass
class _ResolvedDocumentOp:
    doc_cand_id: uuid.UUID | None
    document_type: str
    document_name: str | None
    mandatory_flag: bool | None
    description: str | None
    action: str  # ADD | UPDATE | PRESERVE_EXISTING | RETIRE | CONFLICT | BLOCKED
    existing_doc_id: uuid.UUID | None = None
    reason: str | None = None


@dataclass
class _PublicationPlan:
    bundle: SchemeCandidateBundle
    target_scheme: SchemeMaster | None
    existing_docs: list[SchemeDocumentMaster]
    active_pub: SchemePublicationVersion | None
    publish_mode: str
    will_create_scheme: bool
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error_status_code: int = 400
    selected_meta: SchemeMetadataCandidate | None = None
    metadata_changes: list[PreviewFieldChange] = field(default_factory=list)
    metadata_values: dict[str, Any] = field(default_factory=dict)
    selected_docs: list[SchemeDocumentCandidate] = field(default_factory=list)
    doc_ops: list[_ResolvedDocumentOp] = field(default_factory=list)
    selected_rule: SchemeRuleCandidate | None = None
    rule_summary: dict[str, Any] | None = None
    source_signature_hash: str = ""
    is_duplicate_of_active: bool = False


class SchemePublishingService:
    """Controlled, transactional publishing and rollback over candidate bundles."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.scheme_admin = SchemeAdminService(db)
        self.doc_admin = DocumentAdminService(db)
        self.rule_publisher = RulePublishingService(db)
        self.rule_extractor = RuleExtractionService(db)
        self.audit_service = AdminAuditService(db)

    async def _load_bundle(
        self, bundle_id: uuid.UUID, *, for_update: bool = False
    ) -> SchemeCandidateBundle:
        stmt = (
            select(SchemeCandidateBundle)
            .execution_options(populate_existing=True)
            .options(
                selectinload(SchemeCandidateBundle.metadata_candidates),
                selectinload(SchemeCandidateBundle.document_candidates),
                selectinload(SchemeCandidateBundle.eligibility_candidates),
            )
            .where(SchemeCandidateBundle.bundle_id == bundle_id)
        )
        if for_update:
            stmt = stmt.with_for_update(of=SchemeCandidateBundle)
        bundle = (await self.db.execute(stmt)).scalar_one_or_none()
        if bundle is None:
            raise SchemePublishingError("Scheme review bundle not found", status_code=404)
        return bundle

    async def _load_scheme_and_docs(
        self, scheme_id: uuid.UUID, *, for_update: bool = False
    ) -> tuple[SchemeMaster, list[SchemeDocumentMaster], SchemePublicationVersion | None]:
        stmt = (
            select(SchemeMaster)
            .execution_options(populate_existing=True)
            .where(SchemeMaster.scheme_id == scheme_id)
        )
        if for_update:
            stmt = stmt.with_for_update()
        scheme = (await self.db.execute(stmt)).scalar_one_or_none()
        if scheme is None:
            raise SchemePublishingError("Target scheme not found", status_code=404)

        docs = list(
            (
                await self.db.execute(
                    select(SchemeDocumentMaster)
                    .where(SchemeDocumentMaster.scheme_id == scheme_id)
                    .order_by(SchemeDocumentMaster.document_type)
                )
            )
            .scalars()
            .all()
        )
        active_pub = (
            await self.db.execute(
                select(SchemePublicationVersion).where(
                    SchemePublicationVersion.scheme_id == scheme_id,
                    SchemePublicationVersion.status == "ACTIVE",
                )
            )
        ).scalar_one_or_none()
        return scheme, docs, active_pub

    async def _validate_candidate_ast_before_publish(
        self, cand: SchemeRuleCandidate
    ) -> tuple[bool, str | None, dict[str, Any] | None, str | None]:
        """Revalidate candidate AST immediately before publication."""
        val_status = cand.validation_status or "VALID"
        if val_status == "INVALID":
            return False, "Eligibility candidate is INVALID and cannot be published.", None, None
        if val_status == "NEEDS_REVIEW":
            return (
                False,
                "Unresolved NEEDS_REVIEW eligibility candidate cannot be published.",
                None,
                None,
            )

        try:
            tree_obj = self.rule_extractor.build_candidate_tree(cand)
        except ExtractionError as exc:
            return False, f"Invalid rule AST structure: {exc.message}", None, None
        if not tree_obj or not tree_obj.children:
            return False, "Candidate rule tree is empty.", None, None
        try:
            validated_tree = self.rule_extractor.validate_rule_tree(tree_obj)
        except ExtractionError as exc:
            return False, f"Candidate rule tree validation failed: {exc.message}", None, None

        # Run semantic contradiction & non-modified evidence traceability check against NORMALIZED text
        doc = await self.db.get(SchemeSourceDocument, cand.source_document_id)
        norm_row: SchemeSourceContent | None = (
            await self.db.get(SchemeSourceContent, cand.normalized_content_id)
            if cand.normalized_content_id
            else None
        )
        if norm_row is None and doc is not None:
            norm_row = (
                await self.db.execute(
                    select(SchemeSourceContent).where(
                        SchemeSourceContent.source_document_id == doc.source_document_id,
                        SchemeSourceContent.content_type == "NORMALIZED",
                        SchemeSourceContent.language == "en",
                    )
                )
            ).scalar_one_or_none()
        ext_row = (
            await self.db.get(SchemeSourceContent, cand.extracted_content_id)
            if cand.extracted_content_id
            else None
        )

        if doc is not None and norm_row is not None and (norm_row.raw_content or "").strip():
            raw_tree = (
                cand.raw_extraction_payload
                if isinstance(cand.raw_extraction_payload, dict)
                else tree_obj.model_dump()
            )
            _, _, fresh_warnings, fresh_status, _ = validate_and_ground_ast(
                raw_tree,
                normalized_text=norm_row.raw_content or "",
                doc=doc,
                norm_row=norm_row,
                ext_row=ext_row,
                extraction_method=cand.extraction_method,
                require_grounded_evidence=False,
                fail_on_ungrounded=False,
            )
            if fresh_status == "INVALID":
                crit = "; ".join(
                    w.get("detail") or w.get("code", "INVALID")
                    for w in fresh_warnings
                    if w.get("severity") == "CRITICAL"
                )
                return (
                    False,
                    f"Pre-publish AST revalidation failed (INVALID): {crit or 'validation error'}",
                    None,
                    None,
                )
            if fresh_status == "NEEDS_REVIEW":
                return (
                    False,
                    "Pre-publish AST revalidation flagged unresolved NEEDS_REVIEW warnings.",
                    None,
                    None,
                )

        tree_dict = canonicalize_tree(validated_tree)
        tree_hash = hash_rule_tree(tree_dict)
        return True, None, tree_dict, tree_hash

    async def _plan_publication(
        self,
        bundle_id: uuid.UUID,
        req: BundlePublishSelectionRequest,
        *,
        for_update: bool = False,
    ) -> _PublicationPlan:
        if not (req.publish_metadata or req.publish_documents or req.publish_rules):
            raise SchemePublishingError(
                "At least one component (publish_metadata, publish_documents, or publish_rules) must be selected.",
                status_code=400,
            )

        bundle = await self._load_bundle(bundle_id, for_update=for_update)
        publish_mode = _determine_publish_mode(req)

        target_scheme: SchemeMaster | None = None
        existing_docs: list[SchemeDocumentMaster] = []
        active_pub: SchemePublicationVersion | None = None

        if bundle.scheme_id is not None:
            target_scheme, existing_docs, active_pub = await self._load_scheme_and_docs(
                bundle.scheme_id, for_update=for_update
            )

        plan = _PublicationPlan(
            bundle=bundle,
            target_scheme=target_scheme,
            existing_docs=existing_docs,
            active_pub=active_pub,
            publish_mode=publish_mode,
            will_create_scheme=(target_scheme is None),
        )

        def _add_blocker(msg: str, code: int = 400) -> None:
            plan.blockers.append(msg)
            # Preserve 409 conflict status when any blocker is a concurrency/duplicate/identity conflict
            if code == 409 or plan.error_status_code != 409:
                plan.error_status_code = code

        # 1. Concurrency / state guards on bundle & existing scheme
        if (
            req.expected_scheme_version is not None
            and (target_scheme is None or target_scheme.scheme_version != req.expected_scheme_version)
        ):
            _add_blocker(
                "Scheme version has changed since preview; refresh before publishing.",
                409,
            )
        if (
            req.expected_active_rule_version_id is not None
            and (
                target_scheme is None
                or target_scheme.active_rule_version_id != req.expected_active_rule_version_id
            )
        ):
            _add_blocker(
                "Scheme active_rule_version_id has changed since preview; refresh before publishing.",
                409,
            )
        if req.expected_active_publication_id is not None and (
            active_pub is None or active_pub.publication_id != req.expected_active_publication_id
        ):
            _add_blocker(
                "Scheme active_publication_id has changed since preview; refresh before publishing.",
                409,
            )

        if bundle.status == "REJECTED":
            _add_blocker("Rejected review bundle cannot be published.", 400)

        # Check bundle-level critical identity/cross-doc conflicts
        _, conf_w = _analyze_bundle_conflicts_and_duplicates(
            bundle,
            list(bundle.metadata_candidates),
            list(bundle.document_candidates),
            list(bundle.eligibility_candidates),
        )
        for cw in conf_w:
            if cw.get("code") in ("CONFLICTING_SCHEME_IDENTITY", "SCHEME_LINKAGE_CONFLICT"):
                _add_blocker(cw.get("detail") or "Critical scheme identity conflict.", 409)
            elif cw.get("severity") == "HIGH":
                plan.warnings.append(cw.get("detail") or str(cw.get("code")))

        # Check target scheme prerequisite if metadata isn't being published
        if target_scheme is None and not req.publish_metadata:
            _add_blocker(
                "Target SchemeMaster does not exist yet; include publish_metadata=True or link bundle to an existing scheme_id first.",
                400,
            )

        # 2. Metadata planning
        selected_meta: SchemeMetadataCandidate | None = None
        if req.publish_metadata:
            if req.metadata_candidate_id is not None:
                cand = await self.db.get(SchemeMetadataCandidate, req.metadata_candidate_id)
                if cand is None or cand.bundle_id != bundle.bundle_id:
                    raise SchemePublishingError(
                        "Selected metadata candidate not found in this bundle.",
                        status_code=404,
                    )
                selected_meta = cand
            else:
                approved_metas = [
                    m for m in bundle.metadata_candidates if m.status == "APPROVED"
                ]
                if not approved_metas:
                    _add_blocker(
                        "No APPROVED metadata candidate available for publication.", 400
                    )
                elif len(approved_metas) > 1:
                    hashes = {m.source_content_hash for m in approved_metas}
                    if len(hashes) > 1:
                        _add_blocker(
                            "Multiple distinct APPROVED metadata candidates exist; specify metadata_candidate_id explicitly.",
                            400,
                        )
                    else:
                        selected_meta = approved_metas[-1]
                else:
                    selected_meta = approved_metas[0]

            if selected_meta is not None:
                if selected_meta.status != "APPROVED":
                    _add_blocker(
                        f"Metadata candidate {selected_meta.candidate_id} is '{selected_meta.status}', not APPROVED.",
                        400,
                    )
                if selected_meta.conflicts_json:
                    for item in selected_meta.conflicts_json:
                        plan.warnings.append(
                            f"Metadata candidate conflict note: {item.get('reason') or item}"
                        )

                # Identity compatibility with existing SchemeMaster or duplicate catalogue name/identifier
                cand_ident_norm = normalize_scheme_identifier(
                    selected_meta.official_scheme_identifier
                )
                if target_scheme is not None:
                    scheme_ident_norm = normalize_scheme_identifier(
                        target_scheme.official_scheme_identifier
                    )
                    if (
                        cand_ident_norm
                        and scheme_ident_norm
                        and cand_ident_norm != scheme_ident_norm
                    ):
                        _add_blocker(
                            f"Conflicting official_scheme_identifier: target scheme has '{target_scheme.official_scheme_identifier}', candidate has '{selected_meta.official_scheme_identifier}'.",
                            409,
                        )
                else:
                    # Validate new SchemeMaster name/identifier doesn't duplicate existing catalogue row
                    proposed_name = (
                        selected_meta.scheme_name or bundle.canonical_scheme_name or ""
                    ).strip()
                    if not proposed_name:
                        _add_blocker("scheme_name is required to publish a new scheme.", 400)
                    else:
                        existing_same_name = (
                            await self.db.execute(
                                select(SchemeMaster.scheme_id).where(
                                    func.lower(func.trim(SchemeMaster.scheme_name))
                                    == func.lower(proposed_name)
                                )
                            )
                        ).scalars().first()
                        if existing_same_name is not None:
                            _add_blocker(
                                f"A scheme named '{proposed_name}' already exists ({existing_same_name}); link bundle to that scheme before publishing.",
                                409,
                            )
                    if cand_ident_norm:
                        all_with_id = list(
                            (
                                await self.db.execute(
                                    select(SchemeMaster).where(
                                        SchemeMaster.official_scheme_identifier.is_not(None)
                                    )
                                )
                            )
                            .scalars()
                            .all()
                        )
                        for sm in all_with_id:
                            if (
                                normalize_scheme_identifier(sm.official_scheme_identifier)
                                == cand_ident_norm
                            ):
                                _add_blocker(
                                    f"An existing scheme ({sm.scheme_id}) already uses official_scheme_identifier '{sm.official_scheme_identifier}'.",
                                    409,
                                )
                                break

                # Validate candidate vocabularies, URLs, and dates cleanly
                plan.selected_meta = selected_meta
                resolved_vals: dict[str, Any] = {}
                for fname in _METADATA_PUBLISH_FIELDS:
                    c_val = getattr(selected_meta, fname)
                    old_val = getattr(target_scheme, fname) if target_scheme is not None else None
                    if fname == "scheme_name" and c_val is None and target_scheme is None:
                        c_val = bundle.canonical_scheme_name

                    if c_val is not None:
                        if isinstance(c_val, str):
                            c_val = c_val.strip() or None
                    if c_val is None:
                        action = "PRESERVE"
                        final_v = old_val
                    elif target_scheme is None:
                        action = "CREATE"
                        final_v = c_val
                    else:
                        action = "PRESERVE" if c_val == old_val else "UPDATE"
                        final_v = c_val

                    resolved_vals[fname] = final_v
                    plan.metadata_changes.append(
                        PreviewFieldChange(
                            field=fname,
                            previous_value=_serialize_val(old_val),
                            new_value=_serialize_val(final_v),
                            action=action,  # type: ignore[arg-type]
                        )
                    )

                # Validate field constraints matching SchemeAdminService
                eff_start = resolved_vals.get("start_date")
                eff_end = resolved_vals.get("end_date")
                if eff_start and eff_end and eff_end < eff_start:
                    _add_blocker("end_date must not be before start_date.", 400)

                for cat_field, allowed in (
                    ("scheme_category", SCHEME_CATEGORIES),
                    ("target_persona", SCHEME_PERSONAS),
                    ("application_window_type", APPLICATION_WINDOW_TYPES),
                ):
                    val = resolved_vals.get(cat_field)
                    if val is not None and val not in allowed:
                        _add_blocker(
                            f"{cat_field} value '{val}' must be one of: {', '.join(allowed)}.",
                            400,
                        )
                for url_field in ("application_url", "official_source_url"):
                    uval = resolved_vals.get(url_field)
                    if uval is not None and not str(uval).lower().startswith(("http://", "https://")):
                        _add_blocker(f"{url_field} must be an http(s) URL.", 400)

                plan.metadata_values = resolved_vals

        # 3. Required-Document planning
        if req.publish_documents:
            selected_docs: list[SchemeDocumentCandidate] = []
            if req.document_candidate_ids is not None:
                seen_ids = set()
                for did in req.document_candidate_ids:
                    if did in seen_ids:
                        continue
                    seen_ids.add(did)
                    dc = await self.db.get(SchemeDocumentCandidate, did)
                    if dc is None or dc.bundle_id != bundle.bundle_id:
                        raise SchemePublishingError(
                            f"Document candidate {did} not found in this bundle.",
                            status_code=404,
                        )
                    selected_docs.append(dc)
            else:
                selected_docs = [
                    d for d in bundle.document_candidates if d.status == "APPROVED"
                ]
                unapproved_docs = [
                    d
                    for d in bundle.document_candidates
                    if d.status not in ("APPROVED", "REJECTED")
                ]
                if not selected_docs and unapproved_docs and not req.retire_document_types:
                    _add_blocker(
                        f"{len(unapproved_docs)} document candidate(s) in bundle are unapproved; approve them, select approved document_candidate_ids, or set publish_documents=False.",
                        400,
                    )

            if (
                publish_mode == "DOCUMENTS_ONLY"
                and not selected_docs
                and not req.retire_document_types
            ):
                _add_blocker(
                    "No APPROVED document candidates or retire_document_types provided for DOCUMENTS_ONLY publish.",
                    400,
                )

            existing_by_type = {d.document_type: d for d in existing_docs}
            seen_types_in_batch: dict[str, SchemeDocumentCandidate] = {}

            for dc in selected_docs:
                if dc.status != "APPROVED":
                    _add_blocker(
                        f"Document candidate '{dc.document_name}' ({dc.doc_candidate_id}) is '{dc.status}', not APPROVED.",
                        400,
                    )
                doc_type = dc.canonical_document_type or _map_canonical_document_type(
                    dc.document_name
                )
                if not doc_type or doc_type not in REQUIRED_DOCUMENT_TYPES:
                    _add_blocker(
                        f"Document candidate '{dc.document_name}' has invalid/unmapped document_type '{doc_type}'. Must map to REQUIRED_DOCUMENT_TYPES.",
                        400,
                    )
                    plan.doc_ops.append(
                        _ResolvedDocumentOp(
                            doc_cand_id=dc.doc_candidate_id,
                            document_type=doc_type or "UNMAPPED",
                            document_name=dc.document_name,
                            mandatory_flag=dc.mandatory_flag,
                            description=dc.description,
                            action="BLOCKED",
                            reason="Invalid or unmapped canonical_document_type",
                        )
                    )
                    continue

                if dc.mandatory_flag is not None:
                    eff_mandatory = bool(dc.mandatory_flag)
                elif dc.requirement_level == "MANDATORY":
                    eff_mandatory = True
                elif dc.requirement_level == "OPTIONAL":
                    eff_mandatory = False
                else:
                    _add_blocker(
                        f"Document candidate '{dc.document_name}' ({doc_type}) has ambiguous requirement_level '{dc.requirement_level}'; confirm mandatory_flag before publishing.",
                        400,
                    )
                    plan.doc_ops.append(
                        _ResolvedDocumentOp(
                            doc_cand_id=dc.doc_candidate_id,
                            document_type=doc_type,
                            document_name=dc.document_name,
                            mandatory_flag=None,
                            description=dc.description,
                            action="BLOCKED",
                            reason="Uncertain mandatory_flag",
                        )
                    )
                    continue

                if doc_type in seen_types_in_batch:
                    _add_blocker(
                        f"Duplicate approved document candidates map to '{doc_type}'. Reject/unlink duplicate before publishing.",
                        409,
                    )
                    plan.doc_ops.append(
                        _ResolvedDocumentOp(
                            doc_cand_id=dc.doc_candidate_id,
                            document_type=doc_type,
                            document_name=dc.document_name,
                            mandatory_flag=eff_mandatory,
                            description=dc.description,
                            action="CONFLICT",
                            reason=f"Duplicate candidate for {doc_type}",
                        )
                    )
                    continue
                seen_types_in_batch[doc_type] = dc

                ex_doc = existing_by_type.get(doc_type)
                clean_desc = (dc.description or "").strip() or None
                if ex_doc is None:
                    plan.doc_ops.append(
                        _ResolvedDocumentOp(
                            doc_cand_id=dc.doc_candidate_id,
                            document_type=doc_type,
                            document_name=dc.document_name,
                            mandatory_flag=eff_mandatory,
                            description=clean_desc,
                            action="ADD",
                        )
                    )
                else:
                    differs = (
                        bool(ex_doc.mandatory_flag) != eff_mandatory
                        or (ex_doc.description or None) != clean_desc
                    )
                    if differs and req.document_merge_mode == "UPDATE_EXISTING":
                        plan.doc_ops.append(
                            _ResolvedDocumentOp(
                                doc_cand_id=dc.doc_candidate_id,
                                document_type=doc_type,
                                document_name=dc.document_name,
                                mandatory_flag=eff_mandatory,
                                description=clean_desc,
                                action="UPDATE",
                                existing_doc_id=ex_doc.document_id,
                                reason="Explicitly requested UPDATE_EXISTING",
                            )
                        )
                    else:
                        plan.doc_ops.append(
                            _ResolvedDocumentOp(
                                doc_cand_id=dc.doc_candidate_id,
                                document_type=doc_type,
                                document_name=dc.document_name,
                                mandatory_flag=bool(ex_doc.mandatory_flag),
                                description=ex_doc.description,
                                action="PRESERVE_EXISTING",
                                existing_doc_id=ex_doc.document_id,
                                reason=(
                                    "Existing requirement preserved (PRESERVE_EXISTING)"
                                    if differs
                                    else "Matches existing requirement"
                                ),
                            )
                        )

            for rtype in req.retire_document_types:
                up = (rtype or "").strip().upper()
                if up not in REQUIRED_DOCUMENT_TYPES:
                    _add_blocker(f"Invalid retire_document_type '{rtype}'.", 400)
                elif up in seen_types_in_batch:
                    _add_blocker(
                        f"Cannot both publish and retire document_type '{up}' in one request.",
                        400,
                    )
                elif up in existing_by_type:
                    plan.doc_ops.append(
                        _ResolvedDocumentOp(
                            doc_cand_id=None,
                            document_type=up,
                            document_name=up,
                            mandatory_flag=None,
                            description=None,
                            action="RETIRE",
                            existing_doc_id=existing_by_type[up].document_id,
                            reason="Explicitly retired by admin",
                        )
                    )

            plan.selected_docs = selected_docs

        # 4. Eligibility Rule planning
        rule_tree_hash: str | None = None
        if req.publish_rules:
            selected_rule: SchemeRuleCandidate | None = None
            if req.eligibility_candidate_id is not None:
                rc = await self.db.get(SchemeRuleCandidate, req.eligibility_candidate_id)
                if rc is None or rc.bundle_id != bundle.bundle_id:
                    raise SchemePublishingError(
                        "Selected eligibility candidate not found in this bundle.",
                        status_code=404,
                    )
                selected_rule = rc
            else:
                approved_rules = [
                    r for r in bundle.eligibility_candidates if r.status == "APPROVED"
                ]
                if not approved_rules:
                    _add_blocker(
                        "No APPROVED eligibility candidate available for publication.",
                        400,
                    )
                elif len(approved_rules) > 1:
                    _add_blocker(
                        "Multiple APPROVED eligibility candidates exist; specify eligibility_candidate_id explicitly.",
                        400,
                    )
                else:
                    selected_rule = approved_rules[0]

            if selected_rule is not None:
                plan.selected_rule = selected_rule
                if selected_rule.status != "APPROVED":
                    _add_blocker(
                        f"Eligibility candidate {selected_rule.candidate_id} is '{selected_rule.status}', not APPROVED.",
                        400,
                    )
                ok_ast, ast_err, tree_dict, tree_hash = (
                    await self._validate_candidate_ast_before_publish(selected_rule)
                )
                if not ok_ast:
                    _add_blocker(ast_err or "Eligibility AST validation failed.", 400)
                else:
                    rule_tree_hash = tree_hash
                    # Check duplicate candidate / active rule version
                    already_ver = (
                        await self.db.execute(
                            select(SchemeRuleVersion).where(
                                SchemeRuleVersion.candidate_id == selected_rule.candidate_id
                            )
                        )
                    ).scalar_one_or_none()
                    if already_ver is not None:
                        _add_blocker(
                            f"Eligibility candidate {selected_rule.candidate_id} has already been published as rule version v{already_ver.version_number}.",
                            409,
                        )
                    elif target_scheme and target_scheme.active_rule_version_id:
                        act_rv = await self.db.get(
                            SchemeRuleVersion, target_scheme.active_rule_version_id
                        )
                        if act_rv and act_rv.tree_hash == tree_hash:
                            _add_blocker(
                                f"Eligibility rule tree is identical to active version v{act_rv.version_number} (no-op publication).",
                                409,
                            )

                    plan.rule_summary = {
                        "candidate_id": str(selected_rule.candidate_id),
                        "validation_status": selected_rule.validation_status,
                        "tree_hash": tree_hash,
                        "explanation": self.rule_extractor.generate_tree_explanation(
                            tree_dict or {}
                        ),
                        "current_active_rule_version_id": (
                            str(target_scheme.active_rule_version_id)
                            if target_scheme and target_scheme.active_rule_version_id
                            else None
                        ),
                    }

        # 5. Deterministic source signature hash & duplicate publication detection
        sig_payload = {
            "publish_metadata": req.publish_metadata,
            "publish_documents": req.publish_documents,
            "publish_rules": req.publish_rules,
            "meta": (
                {
                    "id": str(plan.selected_meta.candidate_id),
                    "updated": plan.selected_meta.updated_at.isoformat()
                    if plan.selected_meta.updated_at
                    else None,
                    "vals": {k: _serialize_val(v) for k, v in plan.metadata_values.items()},
                }
                if plan.selected_meta
                else None
            ),
            "docs": [
                {
                    "id": str(op.doc_cand_id) if op.doc_cand_id else None,
                    "type": op.document_type,
                    "mandatory": op.mandatory_flag,
                    "desc": op.description,
                    "action": op.action,
                }
                for op in sorted(plan.doc_ops, key=lambda o: o.document_type)
            ],
            "rule": (
                {
                    "id": str(plan.selected_rule.candidate_id),
                    "tree_hash": rule_tree_hash,
                    "version": plan.selected_rule.candidate_version,
                }
                if plan.selected_rule
                else None
            ),
        }
        sig_hash = hashlib.sha256(
            json.dumps(sig_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        plan.source_signature_hash = sig_hash

        if active_pub is not None and active_pub.source_signature_hash == sig_hash:
            plan.is_duplicate_of_active = True
            _add_blocker(
                f"Duplicate publication rejected: active publication p{active_pub.publication_number} already matches these exact candidate versions.",
                409,
            )

        return plan

    async def preview_publish(
        self,
        bundle_id: uuid.UUID,
        req: BundlePublishPreviewRequest,
    ) -> SchemePublicationPreviewOut:
        """Strictly read-only preview of proposed scheme publication changes."""
        plan = await self._plan_publication(bundle_id, req, for_update=False)
        return SchemePublicationPreviewOut(
            bundle_id=plan.bundle.bundle_id,
            scheme_id=plan.target_scheme.scheme_id if plan.target_scheme else None,
            will_create_scheme=plan.will_create_scheme,
            publish_mode=plan.publish_mode,
            can_publish=(len(plan.blockers) == 0),
            blockers=plan.blockers,
            warnings=plan.warnings,
            selected_metadata_candidate_id=(
                plan.selected_meta.candidate_id if plan.selected_meta else None
            ),
            selected_document_candidate_ids=[
                d.doc_candidate_id for d in plan.selected_docs
            ],
            selected_eligibility_candidate_id=(
                plan.selected_rule.candidate_id if plan.selected_rule else None
            ),
            metadata_changes=plan.metadata_changes,
            document_changes=[
                PreviewDocumentAction(
                    doc_candidate_id=op.doc_cand_id,
                    document_type=op.document_type,
                    document_name=op.document_name,
                    mandatory_flag=op.mandatory_flag,
                    description=op.description,
                    action=op.action,  # type: ignore[arg-type]
                    reason=op.reason,
                )
                for op in plan.doc_ops
            ],
            rule_summary=plan.rule_summary,
            source_signature_hash=plan.source_signature_hash,
            is_duplicate_of_active=plan.is_duplicate_of_active,
        )

    async def publish_bundle(
        self,
        bundle_id: uuid.UUID,
        req: BundlePublishRequest,
        *,
        publisher: UserAccount,
    ) -> SchemePublicationVersion:
        """
        Atomically publish selected approved components from a review bundle into
        SchemeMaster, SchemeDocumentMaster, SchemeRuleVersion, and an immutable
        SchemePublicationVersion snapshot inside a single transaction/savepoint.
        """
        try:
            plan = await self._plan_publication(bundle_id, req, for_update=True)
            if plan.blockers:
                raise SchemePublishingError(
                    "; ".join(plan.blockers), status_code=plan.error_status_code
                )

            now = _utcnow()
            bundle = plan.bundle
            target_scheme = plan.target_scheme
            prev_meta_snap = _snapshot_scheme_metadata(target_scheme)
            prev_docs_snap = _snapshot_scheme_documents(plan.existing_docs)
            prev_rule_ver_id = (
                target_scheme.active_rule_version_id if target_scheme else None
            )
            prev_pub_id = (
                plan.active_pub.publication_id if plan.active_pub else None
            )

            # Step 1: Publish Metadata -> SchemeMaster
            if req.publish_metadata and plan.selected_meta is not None:
                vals = plan.metadata_values
                if target_scheme is None:
                    # Trace honest source metadata from candidate's SchemeSourceDocument
                    src_doc = await self.db.get(
                        SchemeSourceDocument, plan.selected_meta.source_document_id
                    )
                    src_obj = (
                        await self.db.get(SchemeSource, src_doc.source_id)
                        if src_doc
                        else None
                    )
                    resolved_src_type = (
                        src_obj.source_type
                        if src_obj and src_obj.source_type in SCHEME_SOURCE_TYPES
                        else "MANUAL_SEED"
                    )
                    resolved_src_name = (
                        src_obj.source_name if src_obj else None
                    )
                    resolved_src_url = (
                        src_doc.document_url
                        if src_doc
                        and src_doc.document_url.lower().startswith(("http://", "https://"))
                        else None
                    )
                    target_scheme = SchemeMaster(
                        scheme_name=vals["scheme_name"],
                        official_scheme_identifier=vals.get("official_scheme_identifier"),
                        department_name=vals.get("department_name"),
                        scheme_category=vals.get("scheme_category"),
                        target_persona=vals.get("target_persona"),
                        description=vals.get("description"),
                        benefit_description=vals.get("benefit_description"),
                        objectives=vals.get("objectives"),
                        plain_language_explanation=vals.get("plain_language_explanation"),
                        application_procedure=vals.get("application_procedure"),
                        official_eligibility_text=vals.get("official_eligibility_text"),
                        target_beneficiaries=vals.get("target_beneficiaries"),
                        alternate_names_json=vals.get("alternate_names_json"),
                        benefits_json=vals.get("benefits_json"),
                        application_url=vals.get("application_url"),
                        official_source_url=vals.get("official_source_url"),
                        application_window_type=vals.get("application_window_type"),
                        start_date=vals.get("start_date"),
                        end_date=vals.get("end_date"),
                        status="ACTIVE",
                        group_combining_operator="AND",
                        source_type=resolved_src_type,
                        source_name=resolved_src_name,
                        source_url=resolved_src_url,
                        scheme_version=1,
                        last_updated_at=now,
                    )
                    self.db.add(target_scheme)
                    await self.db.flush()

                    # Link bundle + its candidates to newly published SchemeMaster
                    bundle.scheme_id = target_scheme.scheme_id
                    for mc in bundle.metadata_candidates:
                        if mc.scheme_id is None:
                            mc.scheme_id = target_scheme.scheme_id
                    for dc in bundle.document_candidates:
                        if dc.scheme_id is None:
                            dc.scheme_id = target_scheme.scheme_id
                    for rc in bundle.eligibility_candidates:
                        if rc.scheme_id is None:
                            rc.scheme_id = target_scheme.scheme_id
                    await self.db.flush()
                else:
                    for fname in _METADATA_PUBLISH_FIELDS:
                        if vals.get(fname) is not None:
                            setattr(target_scheme, fname, vals[fname])
                    target_scheme.scheme_version = int(target_scheme.scheme_version or 1) + 1
                    target_scheme.last_updated_at = now
                    await self.db.flush()

            assert target_scheme is not None

            # Step 2: Publish Approved Required Documents -> SchemeDocumentMaster
            docs_added = 0
            docs_updated = 0
            docs_retired = 0
            if req.publish_documents:
                for op in plan.doc_ops:
                    if op.action == "ADD":
                        try:
                            await self.doc_admin.create_document(
                                target_scheme.scheme_id,
                                document_type=op.document_type,
                                mandatory_flag=bool(op.mandatory_flag),
                                description=op.description,
                            )
                            docs_added += 1
                        except DocumentAdminError as exc:
                            raise SchemePublishingError(
                                exc.detail, status_code=exc.status_code
                            ) from exc
                    elif op.action == "UPDATE" and op.existing_doc_id is not None:
                        try:
                            await self.doc_admin.update_document(
                                target_scheme.scheme_id,
                                op.existing_doc_id,
                                mandatory_flag=op.mandatory_flag,
                                description=op.description,
                            )
                            docs_updated += 1
                        except DocumentAdminError as exc:
                            raise SchemePublishingError(
                                exc.detail, status_code=exc.status_code
                            ) from exc
                    elif op.action == "RETIRE" and op.existing_doc_id is not None:
                        try:
                            await self.doc_admin.delete_document(
                                target_scheme.scheme_id, op.existing_doc_id
                            )
                            docs_retired += 1
                        except DocumentAdminError as exc:
                            raise SchemePublishingError(
                                exc.detail, status_code=exc.status_code
                            ) from exc
                if not req.publish_metadata and (docs_added + docs_updated + docs_retired) > 0:
                    target_scheme.scheme_version = int(target_scheme.scheme_version or 1) + 1
                    target_scheme.last_updated_at = now
                await self.db.flush()

            # Step 3: Publish Eligibility AST via existing RulePublishingService
            published_rule_ver: SchemeRuleVersion | None = None
            if req.publish_rules and plan.selected_rule is not None:
                if plan.selected_rule.scheme_id is None:
                    plan.selected_rule.scheme_id = target_scheme.scheme_id
                    await self.db.flush()
                try:
                    published_rule_ver = await self.rule_publisher.publish_candidate(
                        candidate_id=plan.selected_rule.candidate_id,
                        publisher=publisher,
                        change_summary=req.change_summary,
                        expected_active_version_id=req.expected_active_rule_version_id,
                    )
                except RulePublishingError as exc:
                    raise SchemePublishingError(
                        exc.message, status_code=exc.status_code
                    ) from exc
                await self.db.refresh(target_scheme)

            # Step 4: Supersede previous ACTIVE publication and record immutable snapshot
            if plan.active_pub is not None:
                await self.db.execute(
                    update(SchemePublicationVersion)
                    .where(
                        SchemePublicationVersion.scheme_id == target_scheme.scheme_id,
                        SchemePublicationVersion.status == "ACTIVE",
                    )
                    .values(status="SUPERSEDED")
                )
                await self.db.flush()

            max_pub = (
                await self.db.execute(
                    select(
                        func.coalesce(
                            func.max(SchemePublicationVersion.publication_number), 0
                        )
                    ).where(SchemePublicationVersion.scheme_id == target_scheme.scheme_id)
                )
            ).scalar_one()

            current_docs = await self.doc_admin.list_documents(target_scheme.scheme_id)
            new_meta_snap = _snapshot_scheme_metadata(target_scheme)
            new_docs_snap = _snapshot_scheme_documents(current_docs)
            published_source_document_ids: set[str] = set(
                (plan.active_pub.published_components_json or {}).get("source_document_ids", [])
                if plan.active_pub else []
            )
            if req.publish_metadata and plan.selected_meta:
                published_source_document_ids.add(str(plan.selected_meta.source_document_id))
            if req.publish_documents:
                published_source_document_ids.update(str(item.source_document_id) for item in plan.selected_docs if item.source_document_id)
            if req.publish_rules and plan.selected_rule:
                published_source_document_ids.add(str(plan.selected_rule.source_document_id))

            pub = SchemePublicationVersion(
                scheme_id=target_scheme.scheme_id,
                bundle_id=bundle.bundle_id,
                publication_number=max_pub + 1,
                status="ACTIVE",
                publish_mode=plan.publish_mode,
                published_components_json={
                    "metadata": req.publish_metadata,
                    "documents": req.publish_documents,
                    "rules": req.publish_rules,
                    "metadata_candidate_id": (
                        str(plan.selected_meta.candidate_id)
                        if plan.selected_meta
                        else None
                    ),
                    "document_candidate_ids": [
                        str(d.doc_candidate_id) for d in plan.selected_docs
                    ],
                    "documents_added": docs_added,
                    "documents_updated": docs_updated,
                    "documents_retired": docs_retired,
                    "eligibility_candidate_id": (
                        str(plan.selected_rule.candidate_id)
                        if plan.selected_rule
                        else None
                    ),
                    "rule_version_id": (
                        str(published_rule_ver.version_id)
                        if published_rule_ver
                        else None
                    ),
                    "source_document_ids": sorted(published_source_document_ids),
                    "approved_by_user_id": str(bundle.reviewed_by_user_id) if bundle.reviewed_by_user_id else None,
                    "approved_at": bundle.reviewed_at.isoformat() if bundle.reviewed_at else None,
                },
                metadata_snapshot_json=new_meta_snap,
                previous_metadata_snapshot_json=prev_meta_snap or None,
                documents_snapshot_json=new_docs_snap,
                previous_documents_snapshot_json=prev_docs_snap,
                rule_version_id=target_scheme.active_rule_version_id,
                previous_rule_version_id=prev_rule_ver_id,
                source_signature_hash=plan.source_signature_hash,
                change_summary=req.change_summary,
                published_by_user_id=publisher.user_id,
                published_at=now,
                created_at=now,
            )
            self.db.add(pub)
            await self.db.flush()

            # Step 5: Audit log inside same transaction
            await self.audit_service.record(
                actor=publisher,
                action="SCHEME_BUNDLE_PUBLISHED",
                entity_type="SCHEME_PUBLICATION_VERSION",
                entity_id=pub.publication_id,
                before={
                    "publication_id": str(prev_pub_id) if prev_pub_id else None,
                    "metadata": prev_meta_snap or None,
                    "documents": prev_docs_snap,
                    "active_rule_version_id": (
                        str(prev_rule_ver_id) if prev_rule_ver_id else None
                    ),
                },
                after={
                    "publication_id": str(pub.publication_id),
                    "publication_number": pub.publication_number,
                    "publish_mode": pub.publish_mode,
                    "metadata": new_meta_snap,
                    "documents": new_docs_snap,
                    "active_rule_version_id": (
                        str(target_scheme.active_rule_version_id)
                        if target_scheme.active_rule_version_id
                        else None
                    ),
                },
                context={
                    "scheme_id": str(target_scheme.scheme_id),
                    "bundle_id": str(bundle.bundle_id),
                    "components": pub.published_components_json,
                    "change_summary": req.change_summary,
                    "result": "SUCCESS",
                },
            )
            await self.db.flush()
            return pub
        except IntegrityError as exc:
            raise SchemePublishingError(
                "Concurrent publication or duplicate state conflict; refresh and retry.",
                status_code=409,
            ) from exc

    async def rollback_publication(
        self,
        scheme_id: uuid.UUID,
        target_publication_id: uuid.UUID,
        req: SchemePublicationRollbackRequest,
        *,
        actor: UserAccount,
    ) -> SchemePublicationVersion:
        """
        Safely roll back a scheme's metadata, required documents, and active
        eligibility rule version to a previous immutable SchemePublicationVersion.
        Preserves all historical snapshots, SchemeRuleVersions, and audit logs.
        """
        try:
            scheme, current_docs, active_pub = await self._load_scheme_and_docs(
                scheme_id, for_update=True
            )

            target_pub = (
                await self.db.execute(
                    select(SchemePublicationVersion).where(
                        SchemePublicationVersion.scheme_id == scheme_id,
                        SchemePublicationVersion.publication_id == target_publication_id,
                    )
                )
            ).scalar_one_or_none()
            if target_pub is None:
                raise SchemePublishingError(
                    "Target publication version not found for this scheme.",
                    status_code=404,
                )

            if (
                req.expected_active_publication_id is not None
                and (
                    active_pub is None
                    or active_pub.publication_id != req.expected_active_publication_id
                )
            ):
                raise SchemePublishingError(
                    "Active publication has changed since preview; refresh before rolling back.",
                    status_code=409,
                )
            if (
                req.expected_scheme_version is not None
                and scheme.scheme_version != req.expected_scheme_version
            ):
                raise SchemePublishingError(
                    "Scheme version has changed since preview; refresh before rolling back.",
                    status_code=409,
                )
            if (
                req.expected_active_rule_version_id is not None
                and scheme.active_rule_version_id != req.expected_active_rule_version_id
            ):
                raise SchemePublishingError(
                    "Active rule version has changed since preview; refresh before rolling back.",
                    status_code=409,
                )

            if target_pub.status == "ACTIVE" or (
                active_pub is not None
                and active_pub.publication_id == target_pub.publication_id
            ):
                raise SchemePublishingError(
                    f"Publication p{target_pub.publication_number} is already ACTIVE.",
                    status_code=409,
                )

            now = _utcnow()
            prev_meta_snap = _snapshot_scheme_metadata(scheme)
            prev_docs_snap = _snapshot_scheme_documents(current_docs)
            prev_rule_ver_id = scheme.active_rule_version_id

            # 1. Restore SchemeMaster metadata from immutable snapshot
            snap_meta = dict(target_pub.metadata_snapshot_json or {})
            for fname in _METADATA_PUBLISH_FIELDS:
                if fname not in snap_meta:
                    continue
                raw_v = snap_meta[fname]
                if fname in ("start_date", "end_date") and isinstance(raw_v, str):
                    raw_v = date.fromisoformat(raw_v)
                setattr(scheme, fname, raw_v)
            scheme.scheme_version = int(scheme.scheme_version or 1) + 1
            scheme.last_updated_at = now
            await self.db.flush()

            # 2. Restore SchemeDocumentMaster checklist to match target snapshot
            target_docs_list = list(target_pub.documents_snapshot_json or [])
            target_by_type = {item["document_type"]: item for item in target_docs_list}
            current_by_type = {d.document_type: d for d in current_docs}

            for dtype, cur_doc in current_by_type.items():
                if dtype not in target_by_type:
                    await self.doc_admin.delete_document(
                        scheme.scheme_id, cur_doc.document_id
                    )
                else:
                    t_item = target_by_type[dtype]
                    if (
                        bool(cur_doc.mandatory_flag) != bool(t_item["mandatory_flag"])
                        or (cur_doc.description or None) != t_item.get("description")
                    ):
                        await self.doc_admin.update_document(
                            scheme.scheme_id,
                            cur_doc.document_id,
                            mandatory_flag=bool(t_item["mandatory_flag"]),
                            description=t_item.get("description"),
                        )
            for dtype, t_item in target_by_type.items():
                if dtype not in current_by_type:
                    await self.doc_admin.create_document(
                        scheme.scheme_id,
                        document_type=dtype,
                        mandatory_flag=bool(t_item["mandatory_flag"]),
                        description=t_item.get("description"),
                    )
            await self.db.flush()

            # 3. Restore eligibility rule version via RulePublishingService (never deletes versions)
            if target_pub.rule_version_id is not None:
                if scheme.active_rule_version_id != target_pub.rule_version_id:
                    try:
                        await self.rule_publisher.rollback_to_version(
                            scheme_id=scheme.scheme_id,
                            target_version_id=target_pub.rule_version_id,
                            actor=actor,
                            reason=f"Publication rollback to p{target_pub.publication_number}: {req.reason.strip()}",
                            expected_active_version_id=scheme.active_rule_version_id,
                        )
                    except RulePublishingError as exc:
                        raise SchemePublishingError(
                            exc.message, status_code=exc.status_code
                        ) from exc
                    await self.db.refresh(scheme)
            elif scheme.active_rule_version_id is not None:
                await self.db.execute(
                    update(SchemeRuleVersion)
                    .where(
                        SchemeRuleVersion.scheme_id == scheme.scheme_id,
                        SchemeRuleVersion.status == "ACTIVE",
                    )
                    .values(status="ROLLED_BACK")
                )
                scheme.active_rule_version_id = None
                await self.db.flush()

            # 4. Mark outgoing active publication as ROLLED_BACK & append new ACTIVE rollback publication
            if active_pub is not None:
                await self.db.execute(
                    update(SchemePublicationVersion)
                    .where(
                        SchemePublicationVersion.scheme_id == scheme.scheme_id,
                        SchemePublicationVersion.status == "ACTIVE",
                    )
                    .values(status="ROLLED_BACK")
                )
                await self.db.flush()

            max_pub = (
                await self.db.execute(
                    select(
                        func.coalesce(
                            func.max(SchemePublicationVersion.publication_number), 0
                        )
                    ).where(SchemePublicationVersion.scheme_id == scheme.scheme_id)
                )
            ).scalar_one()

            restored_docs = await self.doc_admin.list_documents(scheme.scheme_id)
            restored_meta_snap = _snapshot_scheme_metadata(scheme)
            restored_docs_snap = _snapshot_scheme_documents(restored_docs)

            rb_sig = hashlib.sha256(
                f"rollback:{target_pub.publication_id}:{now.isoformat()}".encode("utf-8")
            ).hexdigest()

            rollback_pub = SchemePublicationVersion(
                scheme_id=scheme.scheme_id,
                bundle_id=target_pub.bundle_id,
                publication_number=max_pub + 1,
                status="ACTIVE",
                publish_mode="ROLLBACK",
                published_components_json={
                    "metadata": True,
                    "documents": True,
                    "rules": target_pub.rule_version_id is not None
                    or prev_rule_ver_id is not None,
                    "rolled_back_to_publication_number": target_pub.publication_number,
                    "source_document_ids": list((target_pub.published_components_json or {}).get("source_document_ids", [])),
                    "approved_by_user_id": str(actor.user_id),
                    "approved_at": now.isoformat(),
                },
                metadata_snapshot_json=restored_meta_snap,
                previous_metadata_snapshot_json=prev_meta_snap,
                documents_snapshot_json=restored_docs_snap,
                previous_documents_snapshot_json=prev_docs_snap,
                rule_version_id=scheme.active_rule_version_id,
                previous_rule_version_id=prev_rule_ver_id,
                source_signature_hash=rb_sig,
                rolled_back_from_publication_id=target_pub.publication_id,
                change_summary=(
                    f"Rollback to p{target_pub.publication_number}: {req.reason.strip()}"
                ),
                published_by_user_id=actor.user_id,
                published_at=now,
                created_at=now,
            )
            self.db.add(rollback_pub)
            await self.db.flush()

            await self.audit_service.record(
                actor=actor,
                action="SCHEME_PUBLICATION_ROLLED_BACK",
                entity_type="SCHEME_PUBLICATION_VERSION",
                entity_id=rollback_pub.publication_id,
                before={
                    "publication_id": (
                        str(active_pub.publication_id) if active_pub else None
                    ),
                    "publication_number": (
                        active_pub.publication_number if active_pub else None
                    ),
                    "metadata": prev_meta_snap,
                    "documents": prev_docs_snap,
                    "active_rule_version_id": (
                        str(prev_rule_ver_id) if prev_rule_ver_id else None
                    ),
                },
                after={
                    "publication_id": str(rollback_pub.publication_id),
                    "publication_number": rollback_pub.publication_number,
                    "restored_from_publication_id": str(target_pub.publication_id),
                    "restored_from_publication_number": target_pub.publication_number,
                    "metadata": restored_meta_snap,
                    "documents": restored_docs_snap,
                    "active_rule_version_id": (
                        str(scheme.active_rule_version_id)
                        if scheme.active_rule_version_id
                        else None
                    ),
                },
                context={
                    "scheme_id": str(scheme.scheme_id),
                    "reason": req.reason.strip(),
                    "result": "ROLLED_BACK",
                },
            )
            await self.db.flush()
            return rollback_pub
        except IntegrityError as exc:
            raise SchemePublishingError(
                "Concurrent rollback or publication conflict; refresh and retry.",
                status_code=409,
            ) from exc

    async def serialize_publication(
        self, pub: SchemePublicationVersion
    ) -> SchemePublicationVersionOut:
        publisher = (
            await self.db.get(UserAccount, pub.published_by_user_id)
            if pub.published_by_user_id
            else None
        )
        scheme = await self.db.get(SchemeMaster, pub.scheme_id)
        return SchemePublicationVersionOut(
            publication_id=pub.publication_id,
            scheme_id=pub.scheme_id,
            bundle_id=pub.bundle_id,
            publication_number=pub.publication_number,
            status=pub.status,
            publish_mode=pub.publish_mode,
            published_components_json=dict(pub.published_components_json or {}),
            metadata_snapshot_json=dict(pub.metadata_snapshot_json or {}),
            previous_metadata_snapshot_json=(
                dict(pub.previous_metadata_snapshot_json)
                if pub.previous_metadata_snapshot_json is not None
                else None
            ),
            documents_snapshot_json=list(pub.documents_snapshot_json or []),
            previous_documents_snapshot_json=(
                list(pub.previous_documents_snapshot_json)
                if pub.previous_documents_snapshot_json is not None
                else None
            ),
            rule_version_id=pub.rule_version_id,
            previous_rule_version_id=pub.previous_rule_version_id,
            source_signature_hash=pub.source_signature_hash,
            rolled_back_from_publication_id=pub.rolled_back_from_publication_id,
            change_summary=pub.change_summary,
            published_by_user_id=pub.published_by_user_id,
            publisher_email=publisher.email if publisher else None,
            scheme_name=scheme.scheme_name if scheme else None,
            published_at=pub.published_at,
            created_at=pub.created_at,
        )

    async def list_scheme_publications(
        self, scheme_id: uuid.UUID, *, page: int = 1, page_size: int = 25
    ) -> tuple[list[SchemePublicationHistoryItemOut], int]:
        if await self.db.get(SchemeMaster, scheme_id) is None:
            raise SchemePublishingError("Scheme not found", status_code=404)
        total = (
            await self.db.execute(
                select(func.count())
                .select_from(SchemePublicationVersion)
                .where(SchemePublicationVersion.scheme_id == scheme_id)
            )
        ).scalar_one()
        pubs = list(
            (
                await self.db.execute(
                    select(SchemePublicationVersion)
                    .where(SchemePublicationVersion.scheme_id == scheme_id)
                    .order_by(SchemePublicationVersion.publication_number.desc())
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            )
            .scalars()
            .all()
        )
        return await self._attach_audit_events(pubs), total

    async def list_bundle_publications(
        self, bundle_id: uuid.UUID, *, page: int = 1, page_size: int = 25
    ) -> tuple[list[SchemePublicationHistoryItemOut], int]:
        bundle = await self.db.get(SchemeCandidateBundle, bundle_id)
        if bundle is None:
            raise SchemePublishingError("Scheme review bundle not found", status_code=404)
        total = (
            await self.db.execute(
                select(func.count())
                .select_from(SchemePublicationVersion)
                .where(SchemePublicationVersion.bundle_id == bundle_id)
            )
        ).scalar_one()
        pubs = list(
            (
                await self.db.execute(
                    select(SchemePublicationVersion)
                    .where(SchemePublicationVersion.bundle_id == bundle_id)
                    .order_by(SchemePublicationVersion.publication_number.desc())
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            )
            .scalars()
            .all()
        )
        return await self._attach_audit_events(pubs), total

    async def get_publication(
        self, scheme_id: uuid.UUID, publication_id: uuid.UUID
    ) -> SchemePublicationVersionOut:
        pub = (
            await self.db.execute(
                select(SchemePublicationVersion).where(
                    SchemePublicationVersion.scheme_id == scheme_id,
                    SchemePublicationVersion.publication_id == publication_id,
                )
            )
        ).scalar_one_or_none()
        if pub is None:
            raise SchemePublishingError("Publication version not found", status_code=404)
        return await self.serialize_publication(pub)

    async def _attach_audit_events(
        self, pubs: list[SchemePublicationVersion]
    ) -> list[SchemePublicationHistoryItemOut]:
        if not pubs:
            return []
        pub_ids = [p.publication_id for p in pubs]
        audits = list(
            (
                await self.db.execute(
                    select(AdminAuditLog)
                    .where(
                        AdminAuditLog.entity_type == "SCHEME_PUBLICATION_VERSION",
                        AdminAuditLog.entity_id.in_(pub_ids),
                    )
                    .order_by(AdminAuditLog.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        audits_by_pub: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for a in audits:
            if a.entity_id:
                audits_by_pub.setdefault(a.entity_id, []).append(
                    {
                        "audit_id": str(a.audit_id),
                        "action": a.action,
                        "actor_email": a.actor_email,
                        "outcome": a.outcome,
                        "context": a.context,
                        "created_at": a.created_at.isoformat(),
                    }
                )

        items: list[SchemePublicationHistoryItemOut] = []
        for p in pubs:
            serialized = await self.serialize_publication(p)
            items.append(
                SchemePublicationHistoryItemOut(
                    publication=serialized,
                    audit_events=audits_by_pub.get(p.publication_id, []),
                )
            )
        return items


__all__ = [
    "SchemePublishingError",
    "SchemePublishingService",
]
