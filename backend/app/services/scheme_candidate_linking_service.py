"""
Scheme Candidate Linking and Unified Review Service (Batch 4A).

Safely associates extracted scheme metadata candidates, required-document
candidates, and eligibility AST candidates across one or more source documents
under a single logical scheme workspace (`SchemeCandidateBundle`) prior to human
review and eventual publication.

Core guarantees:
  - Never silently merges conflicting scheme identities or cross-links schemes.
  - Detects duplicate candidates across re-extractions and multiple documents.
  - Preserves historical candidate versions, source-document/content provenance,
    page evidence, and immutable admin audit trails.
  - Strictly isolates parent bundle review state from child candidate approvals
    (approving a parent bundle never silently approves child candidates).
  - Never marks an INVALID eligibility candidate as approved or publishable.
  - Never publishes or mutates live `SchemeMaster` / `SchemeRuleVersion` tables.
"""

from __future__ import annotations

import copy
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.admin_audit import AdminAuditLog
from app.models.auth import UserAccount
from app.models.scheme import SchemeMaster
from app.models.scheme_candidate_bundle import (
    UNIFIED_REVIEW_STATUSES,
    SchemeCandidateBundle,
)
from app.models.scheme_metadata_candidate import (
    SchemeDocumentCandidate,
    SchemeMetadataCandidate,
)
from app.models.scheme_rule_candidate import CANDIDATE_STATUSES, SchemeRuleCandidate
from app.models.scheme_source import SchemeSourceContent, SchemeSourceDocument
from app.schemas.scheme_metadata_candidate import DocumentCandidateOut
from app.schemas.scheme_review_bundle import (
    BundleAuditEntryOut,
    BundleDocumentCandidateOut,
    BundleEligibilityCandidateOut,
    BundleMetadataCandidateOut,
    BundleSourceDocumentOut,
    SchemeCandidateLinkRequest,
    SchemeCandidateLinkResponse,
    SchemeCandidateUnlinkRequest,
    SchemeReviewBundleDetailOut,
    SchemeReviewBundleSummaryOut,
    SourceContentProvenanceOut,
)
from app.services.admin_audit_service import AdminAuditService
from app.services.rule_extraction_service import RuleExtractionService
from app.utils.query_helpers import ilike_pattern
from app.utils.rule_hash import hash_rule_tree

_GENERIC_NAME_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "of",
        "for",
        "and",
        "in",
        "on",
        "to",
        "with",
        "under",
        "by",
        "scheme",
        "yojana",
        "yojna",
        "programme",
        "program",
        "project",
        "mission",
        "abhiyan",
        "nidhi",
        "guidelines",
        "guideline",
        "notification",
        "resolution",
        "addendum",
        "corrigendum",
        "circular",
        "revised",
        "amended",
        "update",
        "updated",
        "draft",
        "final",
        "govt",
        "government",
        "state",
        "central",
        "department",
        "ministry",
    }
)


class SchemeCandidateLinkingError(Exception):
    """Domain error raised for invalid linking or conflicting scheme identities."""

    def __init__(self, detail: str, status_code: int = 400) -> None:
        self.detail = detail
        self.status_code = status_code
        super().__init__(detail)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def normalize_scheme_identifier(ident: str | None) -> str | None:
    if not ident:
        return None
    cleaned = re.sub(r"[^A-Z0-9]+", "", ident.strip().upper())
    return cleaned or None


def normalize_scheme_name_key(name: str | None) -> str:
    if not name:
        return ""
    tokens = re.findall(r"[a-z0-9]+", name.lower())
    return " ".join(tokens)


def _distinctive_name_tokens(name: str | None) -> set[str]:
    if not name:
        return set()
    raw_tokens = re.findall(r"[a-z0-9]+", name.lower())
    return {
        tok
        for tok in raw_tokens
        if len(tok) >= 2
        and tok not in _GENERIC_NAME_STOPWORDS
        and not re.fullmatch(r"(19|20)\d{2}", tok)
    }


def _names_are_compatible(
    name_a: str | None,
    name_b: str | None,
    ident_a: str | None = None,
    ident_b: str | None = None,
) -> tuple[bool, str | None]:
    """
    Check whether two scheme identities refer to the same logical scheme.
    Returns ``(is_compatible, conflict_reason)``.
    """
    norm_id_a = normalize_scheme_identifier(ident_a)
    norm_id_b = normalize_scheme_identifier(ident_b)
    if norm_id_a and norm_id_b:
        if norm_id_a != norm_id_b:
            return (
                False,
                f"Conflicting official scheme identifiers: '{ident_a}' vs '{ident_b}'.",
            )
        return True, None

    key_a = normalize_scheme_name_key(name_a)
    key_b = normalize_scheme_name_key(name_b)
    if not key_a or not key_b:
        return True, None
    if key_a == key_b:
        return True, None

    toks_a = _distinctive_name_tokens(name_a)
    toks_b = _distinctive_name_tokens(name_b)
    if not toks_a or not toks_b:
        return (
            False,
            f"Generic scheme names do not match exactly: '{name_a}' vs '{name_b}'.",
        )

    overlap = toks_a & toks_b
    if not overlap:
        return (
            False,
            f"Conflicting scheme identities: '{name_a}' vs '{name_b}'.",
        )

    union = toks_a | toks_b
    jaccard = len(overlap) / len(union)
    subset_match = (toks_a <= toks_b and len(toks_a) >= 2) or (
        toks_b <= toks_a and len(toks_b) >= 2
    )
    if subset_match or jaccard >= 0.5:
        return True, None

    return (
        False,
        f"Conflicting scheme identities detected: '{name_a}' vs '{name_b}'.",
    )


def _canonical_ast_fingerprint(tree: dict[str, Any] | None) -> str | None:
    """Hash nested AST structure ignoring volatile random node_ids and notes."""
    if not isinstance(tree, dict):
        return None

    def _strip(node: Any) -> Any:
        if isinstance(node, dict):
            node_type = node.get("type")
            if node_type == "group":
                return {
                    "type": "group",
                    "operator": node.get("operator"),
                    "requirement_type": node.get("requirement_type", "ELIGIBILITY"),
                    "children": [_strip(ch) for ch in (node.get("children") or [])],
                }
            if node_type == "condition":
                return {
                    "type": "condition",
                    "parameter_name": node.get("parameter_name"),
                    "operator": node.get("operator"),
                    "required_value": str(node.get("required_value") or ""),
                    "unit": node.get("unit"),
                }
            return {
                k: _strip(v)
                for k, v in node.items()
                if k not in ("node_id", "confidence", "validation_warnings")
            }
        if isinstance(node, list):
            return [_strip(item) for item in node]
        return node

    stripped = _strip(copy.deepcopy(tree))
    return hash_rule_tree(stripped)


def _normalize_doc_key(doc: SchemeDocumentCandidate) -> str:
    if doc.canonical_document_type:
        return doc.canonical_document_type.strip().upper()
    return normalize_scheme_name_key(doc.document_name)


def _analyze_bundle_conflicts_and_duplicates(
    bundle: SchemeCandidateBundle,
    meta_cands: list[SchemeMetadataCandidate],
    doc_cands: list[SchemeDocumentCandidate],
    rule_cands: list[SchemeRuleCandidate],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Detect duplicate candidates and cross-document / cross-candidate conflicts
    across all candidates linked to ``bundle`` without overwriting any candidate.
    """
    duplicate_warnings: list[dict[str, Any]] = []
    conflict_warnings: list[dict[str, Any]] = []

    active_meta = [m for m in meta_cands if m.status != "REJECTED"]
    active_docs = [d for d in doc_cands if d.status != "REJECTED"]
    active_rules = [r for r in rule_cands if r.status != "REJECTED"]

    # 1. Duplicate metadata candidates (by source_content_hash or identical normalized signature)
    seen_meta_hashes: dict[str, list[SchemeMetadataCandidate]] = {}
    seen_meta_sigs: dict[tuple[Any, ...], list[SchemeMetadataCandidate]] = {}
    for m in active_meta:
        if m.source_content_hash:
            seen_meta_hashes.setdefault(m.source_content_hash, []).append(m)
        sig = (
            normalize_scheme_name_key(m.scheme_name),
            normalize_scheme_identifier(m.official_scheme_identifier),
            normalize_scheme_name_key(m.department_name),
            (m.scheme_category or "").upper(),
            (m.application_url or "").strip().lower(),
            m.start_date.isoformat() if m.start_date else None,
            m.end_date.isoformat() if m.end_date else None,
        )
        seen_meta_sigs.setdefault(sig, []).append(m)

    reported_meta_dup_sets: set[tuple[str, ...]] = set()
    for h, grp in seen_meta_hashes.items():
        if len(grp) > 1:
            ids = tuple(sorted(str(x.candidate_id) for x in grp))
            reported_meta_dup_sets.add(ids)
            duplicate_warnings.append(
                {
                    "code": "DUPLICATE_METADATA_CANDIDATE",
                    "severity": "MEDIUM",
                    "candidate_ids": list(ids),
                    "source_document_ids": sorted({str(x.source_document_id) for x in grp}),
                    "detail": (
                        f"{len(grp)} active metadata candidates share identical source extraction "
                        f"signature ({h[:12]})."
                    ),
                }
            )
    for sig, grp in seen_meta_sigs.items():
        if len(grp) > 1:
            ids = tuple(sorted(str(x.candidate_id) for x in grp))
            if ids not in reported_meta_dup_sets:
                duplicate_warnings.append(
                    {
                        "code": "DUPLICATE_METADATA_ACROSS_DOCUMENTS",
                        "severity": "MEDIUM",
                        "candidate_ids": list(ids),
                        "source_document_ids": sorted({str(x.source_document_id) for x in grp}),
                        "detail": (
                            f"{len(grp)} metadata candidates across documents carry identical "
                            "normalized scheme metadata."
                        ),
                    }
                )

    # 2. Identity compatibility against bundle anchor (even for 1 active metadata)
    base_name = bundle.canonical_scheme_name
    base_ident = bundle.official_scheme_identifier
    for m in active_meta:
        compat, reason = _names_are_compatible(
            m.scheme_name or base_name,
            base_name,
            m.official_scheme_identifier or base_ident,
            base_ident,
        )
        if not compat:
            conflict_warnings.append(
                {
                    "code": "CONFLICTING_SCHEME_IDENTITY",
                    "severity": "CRITICAL",
                    "candidate_id": str(m.candidate_id),
                    "source_document_id": str(m.source_document_id),
                    "detail": reason or "Conflicting scheme identity on linked candidate.",
                }
            )

    # Cross-document metadata field conflicts
    if len(active_meta) > 1:
        comparable_fields = (
            "official_scheme_identifier",
            "department_name",
            "scheme_category",
            "application_mode",
            "application_url",
            "start_date",
            "end_date",
            "benefit_description",
        )
        for field in comparable_fields:
            values_by_cand: dict[str, list[str]] = {}
            for m in active_meta:
                raw_val = getattr(m, field)
                if raw_val is None:
                    continue
                val_str = raw_val.isoformat() if hasattr(raw_val, "isoformat") else str(raw_val).strip()
                if not val_str:
                    continue
                norm_val = (
                    normalize_scheme_identifier(val_str) or val_str
                    if field == "official_scheme_identifier"
                    else normalize_scheme_name_key(val_str) or val_str.lower()
                )
                values_by_cand.setdefault(norm_val, []).append(
                    f"{val_str} (doc={str(m.source_document_id)[:8]})"
                )
            if len(values_by_cand) > 1:
                conflict_warnings.append(
                    {
                        "code": "CROSS_DOCUMENT_METADATA_CONFLICT",
                        "severity": "CRITICAL"
                        if field == "official_scheme_identifier"
                        else "HIGH",
                        "field": field,
                        "distinct_values": list(values_by_cand.values()),
                        "detail": (
                            f"Field '{field}' has conflicting values across linked documents: "
                            + " vs ".join(vals[0] for vals in values_by_cand.values())
                        ),
                    }
                )

    # Propagate per-candidate metadata conflicts
    for m in active_meta:
        for item in (m.conflicts_json or []):
            conflict_warnings.append(
                {
                    "code": "SOURCE_METADATA_CONFLICT",
                    "severity": "HIGH",
                    "candidate_id": str(m.candidate_id),
                    "source_document_id": str(m.source_document_id),
                    "field": item.get("field_name") if isinstance(item, dict) else None,
                    "detail": (
                        item.get("reason")
                        or item.get("detail")
                        or str(item)
                        if isinstance(item, dict)
                        else str(item)
                    ),
                }
            )
        if bundle.scheme_id and m.scheme_id and bundle.scheme_id != m.scheme_id:
            conflict_warnings.append(
                {
                    "code": "SCHEME_LINKAGE_CONFLICT",
                    "severity": "CRITICAL",
                    "candidate_id": str(m.candidate_id),
                    "detail": f"Metadata candidate scheme_id {m.scheme_id} != bundle scheme_id {bundle.scheme_id}.",
                }
            )

    # 3. Document candidate duplicates and mandatory/optional conflicts
    docs_by_key: dict[str, list[SchemeDocumentCandidate]] = {}
    for d in active_docs:
        docs_by_key.setdefault(_normalize_doc_key(d), []).append(d)
        if d.conflict_flag:
            conflict_warnings.append(
                {
                    "code": "DOCUMENT_REQUIREMENT_CONFLICT",
                    "severity": "HIGH",
                    "doc_candidate_id": str(d.doc_candidate_id),
                    "source_document_id": str(d.source_document_id),
                    "document_name": d.document_name,
                    "detail": d.conflict_detail or f"Document '{d.document_name}' flagged for conflict.",
                }
            )

    for doc_key, grp in docs_by_key.items():
        if len(grp) > 1:
            duplicate_warnings.append(
                {
                    "code": "DUPLICATE_DOCUMENT_CANDIDATE",
                    "severity": "MEDIUM",
                    "document_key": doc_key,
                    "doc_candidate_ids": [str(x.doc_candidate_id) for x in grp],
                    "source_document_ids": sorted({str(x.source_document_id) for x in grp}),
                    "detail": (
                        f"Required document '{grp[0].document_name}' appears {len(grp)} times "
                        "across linked candidates."
                    ),
                }
            )
            req_levels = {
                x.requirement_level
                for x in grp
                if x.requirement_level and x.requirement_level != "UNSPECIFIED"
            }
            if len(req_levels) > 1:
                conflict_warnings.append(
                    {
                        "code": "CONFLICTING_DOCUMENT_REQUIREMENT",
                        "severity": "HIGH",
                        "document_key": doc_key,
                        "requirement_levels": sorted(req_levels),
                        "doc_candidate_ids": [str(x.doc_candidate_id) for x in grp],
                        "detail": (
                            f"Conflicting requirement levels for '{grp[0].document_name}': "
                            + ", ".join(sorted(req_levels))
                        ),
                    }
                )

    # 4. Eligibility AST candidate duplicates, validation blockers, and linkage checks
    rules_by_fp: dict[str, list[SchemeRuleCandidate]] = {}
    for r in active_rules:
        fp = _canonical_ast_fingerprint(
            r.raw_extraction_payload
            if isinstance(r.raw_extraction_payload, dict)
            else None
        )
        key = fp or r.source_content_hash
        if key:
            rules_by_fp.setdefault(key, []).append(r)
        if bundle.scheme_id and r.scheme_id and bundle.scheme_id != r.scheme_id:
            conflict_warnings.append(
                {
                    "code": "SCHEME_LINKAGE_CONFLICT",
                    "severity": "CRITICAL",
                    "candidate_id": str(r.candidate_id),
                    "detail": f"Eligibility candidate scheme_id {r.scheme_id} != bundle scheme_id {bundle.scheme_id}.",
                }
            )
        if (r.validation_status or "VALID") == "INVALID":
            conflict_warnings.append(
                {
                    "code": "INVALID_ELIGIBILITY_CANDIDATE",
                    "severity": "CRITICAL",
                    "candidate_id": str(r.candidate_id),
                    "source_document_id": str(r.source_document_id),
                    "detail": (
                        f"Eligibility candidate {str(r.candidate_id)[:8]} has validation_status=INVALID "
                        "and blocks approval/publishing."
                    ),
                }
            )

    for fp, grp in rules_by_fp.items():
        if len(grp) > 1:
            duplicate_warnings.append(
                {
                    "code": "DUPLICATE_ELIGIBILITY_CANDIDATE",
                    "severity": "MEDIUM",
                    "candidate_ids": [str(x.candidate_id) for x in grp],
                    "source_document_ids": sorted({str(x.source_document_id) for x in grp}),
                    "detail": (
                        f"{len(grp)} active eligibility AST candidates share identical rule logic "
                        f"({fp[:12]})."
                    ),
                }
            )
    if len(rules_by_fp) > 1:
        conflict_warnings.append(
            {
                "code": "MULTIPLE_ELIGIBILITY_CANDIDATES",
                "severity": "MEDIUM",
                "candidate_ids": [str(x.candidate_id) for x in active_rules],
                "source_document_ids": sorted({str(x.source_document_id) for x in active_rules}),
                "detail": (
                    f"{len(active_rules)} active eligibility AST candidates with {len(rules_by_fp)} "
                    "distinct rule trees are linked; review and reject superseded variants."
                ),
            }
        )

    return duplicate_warnings, conflict_warnings


def _compute_bundle_review_state(
    bundle: SchemeCandidateBundle,
    meta_cands: list[SchemeMetadataCandidate],
    doc_cands: list[SchemeDocumentCandidate],
    rule_cands: list[SchemeRuleCandidate],
    duplicate_warnings: list[dict[str, Any]],
    conflict_warnings: list[dict[str, Any]],
) -> tuple[str, str, bool, list[str], dict[str, Any]]:
    """
    Compute unified review status, aggregate validation status, publish readiness,
    review blockers, and counts without ever mutating child statuses.
    """
    active_meta = [m for m in meta_cands if m.status != "REJECTED"]
    active_docs = [d for d in doc_cands if d.status != "REJECTED"]
    active_rules = [r for r in rule_cands if r.status != "REJECTED"]

    invalid_rules = [
        r for r in rule_cands if (r.validation_status or "VALID") == "INVALID" and r.status != "REJECTED"
    ]
    needs_review_rules = [
        r for r in active_rules if (r.validation_status or "VALID") == "NEEDS_REVIEW"
    ]
    critical_conflicts = [w for w in conflict_warnings if w.get("severity") == "CRITICAL"]
    review_conflicts = [
        w for w in conflict_warnings if w.get("severity") in ("HIGH", "MEDIUM")
    ]

    all_children_statuses = (
        [m.status for m in meta_cands]
        + [d.status for d in doc_cands]
        + [r.status for r in rule_cands]
    )
    active_children_statuses = (
        [m.status for m in active_meta]
        + [d.status for d in active_docs]
        + [r.status for r in active_rules]
    )

    unapproved_child_count = sum(1 for st in active_children_statuses if st != "APPROVED")

    # Unreplaced rejections: a candidate type had REJECTED item(s) and zero APPROVED replacement
    has_rejected_meta_unreplaced = any(m.status == "REJECTED" for m in meta_cands) and not any(
        m.status == "APPROVED" for m in active_meta
    )
    has_rejected_doc_unreplaced = any(d.status == "REJECTED" for d in doc_cands) and not any(
        d.status == "APPROVED" for d in active_docs
    )
    has_rejected_rule_unreplaced = any(r.status == "REJECTED" for r in rule_cands) and not any(
        r.status == "APPROVED" for r in active_rules
    )
    has_unreplaced_rejection = bool(
        has_rejected_meta_unreplaced
        or has_rejected_doc_unreplaced
        or has_rejected_rule_unreplaced
    )

    blockers: list[str] = []
    if invalid_rules:
        blockers.append(
            f"{len(invalid_rules)} eligibility candidate(s) marked INVALID."
        )
    if critical_conflicts:
        blockers.append(
            f"{len(critical_conflicts)} critical scheme/candidate conflict(s) detected."
        )
    if bundle.status == "REJECTED":
        blockers.append("Parent review bundle is marked REJECTED.")
    if unapproved_child_count > 0:
        blockers.append(
            f"{unapproved_child_count} linked child candidate(s) not yet approved."
        )
    if not (active_meta or active_docs or active_rules):
        blockers.append("No active (non-rejected) candidates remain in bundle.")
    elif not active_meta:
        blockers.append("Bundle lacks an active metadata candidate.")
    elif not active_rules:
        blockers.append("Bundle lacks an active eligibility candidate.")
    if has_unreplaced_rejection:
        blockers.append(
            "Bundle contains rejected child candidate(s) requiring human resolution or replacement."
        )

    # Aggregate validation status across eligibility & conflict checks
    if invalid_rules or critical_conflicts:
        overall_validation_status = "INVALID"
    elif needs_review_rules or review_conflicts or duplicate_warnings:
        overall_validation_status = "NEEDS_REVIEW"
    else:
        overall_validation_status = "VALID"

    # Compute unified_review_status respecting all Section 5 invariants
    total_count = len(meta_cands) + len(doc_cands) + len(rule_cands)
    rejected_count = sum(1 for st in all_children_statuses if st == "REJECTED")

    if invalid_rules or critical_conflicts:
        unified_status = "INVALID_OR_BLOCKED"
    elif bundle.status == "REJECTED" or (total_count > 0 and rejected_count == total_count):
        unified_status = "REJECTED"
    elif (
        needs_review_rules
        or review_conflicts
        or duplicate_warnings
        or bundle.status == "CHANGES_REQUESTED"
        or any(st == "CHANGES_REQUESTED" for st in active_children_statuses)
        or has_unreplaced_rejection
        or (rejected_count > 0 and unapproved_child_count > 0)
        or (
            any(st == "APPROVED" for st in active_children_statuses)
            and any(st != "APPROVED" for st in active_children_statuses)
        )
        or (bundle.status == "APPROVED" and (unapproved_child_count > 0 or not active_meta or not active_rules))
    ):
        unified_status = "REQUIRES_HUMAN_REVIEW"
    elif (
        active_meta
        and active_rules
        and active_children_statuses
        and all(st == "APPROVED" for st in active_children_statuses)
        and all((r.validation_status or "VALID") == "VALID" for r in active_rules)
    ):
        unified_status = "APPROVED"
    elif (
        active_children_statuses
        and (not active_meta or not active_rules)
        and any(st == "APPROVED" for st in active_children_statuses)
    ):
        unified_status = "REQUIRES_HUMAN_REVIEW"
    else:
        unified_status = "AWAITING_REVIEW"

    is_ready_to_publish = bool(unified_status == "APPROVED" and not blockers)

    confs: list[float] = []
    for m in active_meta:
        if m.confidence is not None:
            confs.append(float(m.confidence))
    for d in active_docs:
        if d.confidence is not None:
            confs.append(float(d.confidence))
    for r in active_rules:
        if r.confidence is not None:
            confs.append(float(r.confidence))
    avg_confidence = round(sum(confs) / len(confs), 3) if confs else None

    counts = {
        "invalid_eligibility_count": len(invalid_rules),
        "unapproved_child_count": unapproved_child_count,
        "avg_confidence": avg_confidence,
    }
    return (
        unified_status,
        overall_validation_status,
        is_ready_to_publish,
        blockers,
        counts,
    )


class SchemeCandidateLinkingService:
    """Service coordinating candidate bundle linking and unified review views."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def _load_bundle_ORM(self, bundle_id: uuid.UUID) -> SchemeCandidateBundle:
        bundle = (
            await self.db.execute(
                select(SchemeCandidateBundle)
                .execution_options(populate_existing=True)
                .options(
                    selectinload(SchemeCandidateBundle.scheme),
                    selectinload(SchemeCandidateBundle.metadata_candidates).selectinload(
                        SchemeMetadataCandidate.documents
                    ),
                    selectinload(SchemeCandidateBundle.document_candidates),
                    selectinload(SchemeCandidateBundle.eligibility_candidates),
                )
                .where(SchemeCandidateBundle.bundle_id == bundle_id)
            )
        ).scalar_one_or_none()
        if bundle is None:
            raise SchemeCandidateLinkingError("Scheme review bundle not found", status_code=404)
        return bundle

    async def link_candidates(
        self,
        request: SchemeCandidateLinkRequest,
        *,
        admin_user: UserAccount,
    ) -> SchemeCandidateLinkResponse:
        """
        Atomically validate identity compatibility and link metadata, document,
        and eligibility candidates under a single logical scheme bundle.
        """
        meta_ids = list(dict.fromkeys(request.metadata_candidate_ids))
        doc_ids = list(dict.fromkeys(request.document_candidate_ids))
        rule_ids = list(dict.fromkeys(request.eligibility_candidate_ids))

        if not (
            meta_ids
            or doc_ids
            or rule_ids
            or request.bundle_id
            or request.scheme_id
            or (request.canonical_scheme_name or "").strip()
        ):
            raise SchemeCandidateLinkingError(
                "Provide at least one candidate ID, bundle_id, scheme_id, or canonical_scheme_name.",
                status_code=400,
            )

        # 1. Load requested candidates and validate existence
        meta_cands: list[SchemeMetadataCandidate] = []
        if meta_ids:
            rows = list(
                (
                    await self.db.execute(
                        select(SchemeMetadataCandidate)
                        .options(selectinload(SchemeMetadataCandidate.documents))
                        .where(SchemeMetadataCandidate.candidate_id.in_(meta_ids))
                    )
                )
                .scalars()
                .all()
            )
            by_id = {m.candidate_id: m for m in rows}
            missing = [str(mid) for mid in meta_ids if mid not in by_id]
            if missing:
                raise SchemeCandidateLinkingError(
                    f"Metadata candidate(s) not found: {', '.join(missing)}",
                    status_code=404,
                )
            meta_cands = [by_id[mid] for mid in meta_ids]

        doc_cands_map: dict[uuid.UUID, SchemeDocumentCandidate] = {}
        if doc_ids:
            rows = list(
                (
                    await self.db.execute(
                        select(SchemeDocumentCandidate).where(
                            SchemeDocumentCandidate.doc_candidate_id.in_(doc_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            by_id = {d.doc_candidate_id: d for d in rows}
            missing = [str(did) for did in doc_ids if did not in by_id]
            if missing:
                raise SchemeCandidateLinkingError(
                    f"Document candidate(s) not found: {', '.join(missing)}",
                    status_code=404,
                )
            for did in doc_ids:
                doc_cands_map[did] = by_id[did]

        if request.include_linked_children:
            for m in meta_cands:
                for child_doc in m.documents:
                    doc_cands_map.setdefault(child_doc.doc_candidate_id, child_doc)
        doc_cands = list(doc_cands_map.values())

        rule_cands: list[SchemeRuleCandidate] = []
        if rule_ids:
            rows = list(
                (
                    await self.db.execute(
                        select(SchemeRuleCandidate).where(
                            SchemeRuleCandidate.candidate_id.in_(rule_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            by_id = {r.candidate_id: r for r in rows}
            missing = [str(rid) for rid in rule_ids if rid not in by_id]
            if missing:
                raise SchemeCandidateLinkingError(
                    f"Eligibility candidate(s) not found: {', '.join(missing)}",
                    status_code=404,
                )
            rule_cands = [by_id[rid] for rid in rule_ids]

        # 2. Load source documents for provenance / cross-scheme guard
        all_source_doc_ids = {
            *[m.source_document_id for m in meta_cands],
            *[d.source_document_id for d in doc_cands],
            *[r.source_document_id for r in rule_cands],
        }
        source_docs_map: dict[uuid.UUID, SchemeSourceDocument] = {}
        if all_source_doc_ids:
            sdocs = list(
                (
                    await self.db.execute(
                        select(SchemeSourceDocument).where(
                            SchemeSourceDocument.source_document_id.in_(all_source_doc_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            source_docs_map = {sd.source_document_id: sd for sd in sdocs}

        # 3. Validate explicit target scheme_id if provided
        target_scheme_obj: SchemeMaster | None = None
        if request.scheme_id is not None:
            target_scheme_obj = await self.db.get(SchemeMaster, request.scheme_id)
            if target_scheme_obj is None:
                raise SchemeCandidateLinkingError("Target scheme not found", status_code=404)

        # 4. Collect distinct existing scheme_ids and bundle_ids across candidates
        observed_scheme_ids: set[uuid.UUID] = set()
        if request.scheme_id is not None:
            observed_scheme_ids.add(request.scheme_id)
        for m in meta_cands:
            if m.scheme_id is not None:
                observed_scheme_ids.add(m.scheme_id)
        for d in doc_cands:
            if d.scheme_id is not None:
                observed_scheme_ids.add(d.scheme_id)
        for r in rule_cands:
            if r.scheme_id is not None:
                observed_scheme_ids.add(r.scheme_id)
        for sd in source_docs_map.values():
            if sd.scheme_id is not None:
                observed_scheme_ids.add(sd.scheme_id)

        if len(observed_scheme_ids) > 1:
            raise SchemeCandidateLinkingError(
                "Cross-scheme linking forbidden: candidates or source documents belong to distinct scheme_id values: "
                + ", ".join(str(x) for x in sorted(observed_scheme_ids)),
                status_code=409,
            )

        observed_bundle_ids: set[uuid.UUID] = {
            *[m.bundle_id for m in meta_cands if m.bundle_id is not None],
            *[d.bundle_id for d in doc_cands if d.bundle_id is not None],
            *[r.bundle_id for r in rule_cands if r.bundle_id is not None],
        }
        if len(observed_bundle_ids) > 1:
            raise SchemeCandidateLinkingError(
                "Conflicting bundle links: candidates are already linked to multiple distinct bundles.",
                status_code=409,
            )

        # 5. Resolve target bundle (explicit -> already-linked -> scheme_id -> identifier -> exact name)
        target_bundle: SchemeCandidateBundle | None = None
        if request.bundle_id is not None:
            target_bundle = await self._load_bundle_ORM(request.bundle_id)
            if observed_bundle_ids and observed_bundle_ids != {target_bundle.bundle_id}:
                other_id = next(iter(observed_bundle_ids))
                raise SchemeCandidateLinkingError(
                    f"Candidate is already linked to another scheme bundle ({other_id}); unlink before re-linking.",
                    status_code=409,
                )
        elif observed_bundle_ids:
            target_bundle = await self._load_bundle_ORM(next(iter(observed_bundle_ids)))
            req_name_key = normalize_scheme_name_key(request.canonical_scheme_name)
            req_ident_key = normalize_scheme_identifier(request.official_scheme_identifier)
            if (
                req_name_key
                and req_name_key != target_bundle.normalized_name_key
            ) or (
                req_ident_key
                and target_bundle.normalized_identifier_key
                and req_ident_key != target_bundle.normalized_identifier_key
            ):
                raise SchemeCandidateLinkingError(
                    f"Candidate is already linked to bundle {target_bundle.bundle_id} "
                    f"('{target_bundle.canonical_scheme_name}'); unlink before linking to another bundle.",
                    status_code=409,
                )

        inferred_scheme_id: uuid.UUID | None = (
            next(iter(observed_scheme_ids)) if observed_scheme_ids else None
        )
        if target_bundle is not None and target_bundle.scheme_id is not None:
            if inferred_scheme_id is not None and target_bundle.scheme_id != inferred_scheme_id:
                raise SchemeCandidateLinkingError(
                    f"Cross-scheme linking forbidden: bundle belongs to scheme {target_bundle.scheme_id}, not {inferred_scheme_id}.",
                    status_code=409,
                )
            inferred_scheme_id = target_bundle.scheme_id

        # Derive reference scheme identity (name + official identifier) from inputs/candidates
        inferred_name = (
            (request.canonical_scheme_name or "").strip()
            or (meta_cands[0].scheme_name if meta_cands and meta_cands[0].scheme_name else None)
            or (target_scheme_obj.scheme_name if target_scheme_obj else None)
        )
        inferred_ident = (
            (request.official_scheme_identifier or "").strip()
            or next(
                (
                    m.official_scheme_identifier.strip()
                    for m in meta_cands
                    if (m.official_scheme_identifier or "").strip()
                ),
                None,
            )
            or (
                target_scheme_obj.official_scheme_identifier
                if target_scheme_obj and target_scheme_obj.official_scheme_identifier
                else None
            )
        )

        # If no bundle_id yet, look up existing bundle deterministically (idempotent resolution)
        if target_bundle is None and inferred_scheme_id is not None:
            cand_bundle = (
                await self.db.execute(
                    select(SchemeCandidateBundle)
                    .where(SchemeCandidateBundle.scheme_id == inferred_scheme_id)
                    .order_by(SchemeCandidateBundle.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if cand_bundle is not None:
                target_bundle = await self._load_bundle_ORM(cand_bundle.bundle_id)

        norm_ident_key = normalize_scheme_identifier(inferred_ident)
        if target_bundle is None and norm_ident_key is not None:
            cand_bundle = (
                await self.db.execute(
                    select(SchemeCandidateBundle)
                    .where(SchemeCandidateBundle.normalized_identifier_key == norm_ident_key)
                    .order_by(SchemeCandidateBundle.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if cand_bundle is not None:
                compat, reason = _names_are_compatible(
                    inferred_name,
                    cand_bundle.canonical_scheme_name,
                    inferred_ident,
                    cand_bundle.official_scheme_identifier,
                )
                if not compat:
                    raise SchemeCandidateLinkingError(
                        reason or "Official scheme identifier matches a different scheme name.",
                        status_code=409,
                    )
                target_bundle = await self._load_bundle_ORM(cand_bundle.bundle_id)

        norm_name_key = normalize_scheme_name_key(inferred_name)
        if target_bundle is None and norm_name_key:
            same_name_bundles = list(
                (
                    await self.db.execute(
                        select(SchemeCandidateBundle).where(
                            SchemeCandidateBundle.normalized_name_key == norm_name_key
                        )
                    )
                )
                .scalars()
                .all()
            )
            for existing_b in same_name_bundles:
                if (
                    existing_b.normalized_identifier_key
                    and norm_ident_key
                    and existing_b.normalized_identifier_key != norm_ident_key
                ):
                    raise SchemeCandidateLinkingError(
                        f"Conflicting scheme identifiers for '{inferred_name}': "
                        f"'{existing_b.official_scheme_identifier}' vs '{inferred_ident}'.",
                        status_code=409,
                    )
                if (
                    inferred_scheme_id is not None
                    and existing_b.scheme_id is not None
                    and existing_b.scheme_id != inferred_scheme_id
                ):
                    continue
                target_bundle = await self._load_bundle_ORM(existing_b.bundle_id)
                break

        # 6. Validate parent/sibling consistency & identity compatibility across ALL candidates
        anchor_name = (
            target_bundle.canonical_scheme_name if target_bundle else inferred_name
        )
        anchor_ident = (
            target_bundle.official_scheme_identifier if target_bundle else inferred_ident
        )

        # Check explicitly provided SchemeMaster anchor if any
        if inferred_scheme_id is not None and target_scheme_obj is None:
            target_scheme_obj = await self.db.get(SchemeMaster, inferred_scheme_id)
        if target_scheme_obj is not None and anchor_name:
            compat, reason = _names_are_compatible(
                anchor_name,
                target_scheme_obj.scheme_name,
                anchor_ident,
                target_scheme_obj.official_scheme_identifier,
            )
            if not compat:
                raise SchemeCandidateLinkingError(
                    reason
                    or f"Candidate identity conflicts with SchemeMaster '{target_scheme_obj.scheme_name}'.",
                    status_code=409,
                )

        # Check identity compatibility for every metadata candidate (against anchor and pairwise)
        anchor_meta_pool: list[SchemeMetadataCandidate] = list(
            target_bundle.metadata_candidates if target_bundle else []
        )
        for m in meta_cands:
            if anchor_name or anchor_ident:
                compat, reason = _names_are_compatible(
                    m.scheme_name,
                    anchor_name,
                    m.official_scheme_identifier,
                    anchor_ident,
                )
                if not compat:
                    raise SchemeCandidateLinkingError(
                        reason
                        or f"Metadata candidate '{m.scheme_name}' does not match target scheme '{anchor_name}'.",
                        status_code=409,
                    )
            for prev_m in anchor_meta_pool:
                compat, reason = _names_are_compatible(
                    m.scheme_name,
                    prev_m.scheme_name,
                    m.official_scheme_identifier,
                    prev_m.official_scheme_identifier,
                )
                if not compat:
                    raise SchemeCandidateLinkingError(
                        reason
                        or f"Conflicting scheme identities between candidates: '{m.scheme_name}' vs '{prev_m.scheme_name}'.",
                        status_code=409,
                    )
            anchor_meta_pool.append(m)

        # Check parent metadata consistency for DocumentCandidates
        requested_meta_set = {m.candidate_id for m in meta_cands}
        parent_meta_ids = {
            *{d.metadata_candidate_id for d in doc_cands},
            *{r.metadata_candidate_id for r in rule_cands if r.metadata_candidate_id},
        }
        parent_metas_map: dict[uuid.UUID, SchemeMetadataCandidate] = {
            m.candidate_id: m for m in meta_cands
        }
        missing_parent_ids = parent_meta_ids - set(parent_metas_map.keys())
        if missing_parent_ids:
            pm_rows = list(
                (
                    await self.db.execute(
                        select(SchemeMetadataCandidate).where(
                            SchemeMetadataCandidate.candidate_id.in_(missing_parent_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            for pm in pm_rows:
                parent_metas_map[pm.candidate_id] = pm

        for d in doc_cands:
            pm = parent_metas_map.get(d.metadata_candidate_id)
            if pm is not None:
                if (
                    pm.bundle_id is not None
                    and target_bundle is not None
                    and pm.bundle_id != target_bundle.bundle_id
                    and pm.candidate_id not in requested_meta_set
                ):
                    raise SchemeCandidateLinkingError(
                        f"Document candidate {d.doc_candidate_id} belongs to metadata candidate in bundle {pm.bundle_id}.",
                        status_code=409,
                    )
                if anchor_name or anchor_ident:
                    compat, reason = _names_are_compatible(
                        pm.scheme_name,
                        anchor_name,
                        pm.official_scheme_identifier,
                        anchor_ident,
                    )
                    if not compat:
                        raise SchemeCandidateLinkingError(
                            reason
                            or f"Document candidate belongs to conflicting scheme '{pm.scheme_name}'.",
                            status_code=409,
                        )

        # Check parent / sibling metadata consistency for Eligibility AST candidates
        rule_source_doc_ids = [r.source_document_id for r in rule_cands]
        doc_sibling_metas: dict[uuid.UUID, list[SchemeMetadataCandidate]] = {}
        if rule_source_doc_ids:
            sib_rows = list(
                (
                    await self.db.execute(
                        select(SchemeMetadataCandidate).where(
                            SchemeMetadataCandidate.source_document_id.in_(rule_source_doc_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            for sm in sib_rows:
                doc_sibling_metas.setdefault(sm.source_document_id, []).append(sm)

        for r in rule_cands:
            if r.metadata_candidate_id is not None:
                pm = parent_metas_map.get(r.metadata_candidate_id)
                if pm is not None:
                    if (
                        pm.bundle_id is not None
                        and target_bundle is not None
                        and pm.bundle_id != target_bundle.bundle_id
                    ):
                        raise SchemeCandidateLinkingError(
                            f"Eligibility candidate {r.candidate_id} references metadata candidate in bundle {pm.bundle_id}.",
                            status_code=409,
                        )
                    if anchor_name or anchor_ident:
                        compat, reason = _names_are_compatible(
                            pm.scheme_name,
                            anchor_name,
                            pm.official_scheme_identifier,
                            anchor_ident,
                        )
                        if not compat:
                            raise SchemeCandidateLinkingError(
                                reason
                                or f"Eligibility candidate belongs to conflicting scheme '{pm.scheme_name}'.",
                                status_code=409,
                            )
            else:
                for sm in doc_sibling_metas.get(r.source_document_id, []):
                    if (
                        sm.bundle_id is not None
                        and target_bundle is not None
                        and sm.bundle_id != target_bundle.bundle_id
                    ):
                        raise SchemeCandidateLinkingError(
                            f"Eligibility candidate {r.candidate_id} originates from source_document "
                            f"linked to another bundle ({sm.bundle_id}).",
                            status_code=409,
                        )
                    if anchor_name or anchor_ident:
                        compat, reason = _names_are_compatible(
                            sm.scheme_name,
                            anchor_name,
                            sm.official_scheme_identifier,
                            anchor_ident,
                        )
                        if not compat:
                            raise SchemeCandidateLinkingError(
                                reason
                                or f"Eligibility candidate source document belongs to conflicting scheme '{sm.scheme_name}'.",
                                status_code=409,
                            )

        # 7. Check idempotency when bundle already exists
        if target_bundle is not None:
            new_meta = [m for m in meta_cands if m.bundle_id != target_bundle.bundle_id]
            new_docs = [d for d in doc_cands if d.bundle_id != target_bundle.bundle_id]
            new_rules = [r for r in rule_cands if r.bundle_id != target_bundle.bundle_id]
            if not new_meta and not new_docs and not new_rules:
                detail = await self.get_bundle_detail(target_bundle.bundle_id)
                return SchemeCandidateLinkResponse(
                    bundle=detail,
                    reused=True,
                    newly_linked={"metadata": 0, "document": 0, "eligibility": 0},
                    already_linked={
                        "metadata": len(meta_cands),
                        "document": len(doc_cands),
                        "eligibility": len(rule_cands),
                    },
                )
        else:
            # Creating a brand-new logical scheme bundle
            final_name = (
                inferred_name
                or (
                    target_scheme_obj.scheme_name
                    if target_scheme_obj
                    else None
                )
                or next(
                    (
                        pm.scheme_name
                        for pm in parent_metas_map.values()
                        if pm.scheme_name
                    ),
                    None,
                )
            )
            if not final_name or not final_name.strip():
                raise SchemeCandidateLinkingError(
                    "Cannot create a scheme review bundle without a scheme name. "
                    "Provide canonical_scheme_name or link a metadata candidate with scheme_name.",
                    status_code=400,
                )
            final_name = final_name.strip()[:255]
            final_ident = inferred_ident[:100] if inferred_ident else None
            final_dept = (
                (request.department_name or "").strip()[:255]
                or next(
                    (
                        m.department_name.strip()[:255]
                        for m in meta_cands
                        if (m.department_name or "").strip()
                    ),
                    None,
                )
                or (target_scheme_obj.department_name if target_scheme_obj else None)
            )
            final_cat = (
                (request.scheme_category or "").strip()[:50]
                or next(
                    (
                        m.scheme_category.strip()[:50]
                        for m in meta_cands
                        if (m.scheme_category or "").strip()
                    ),
                    None,
                )
                or (target_scheme_obj.scheme_category if target_scheme_obj else None)
            )
            target_bundle = SchemeCandidateBundle(
                scheme_id=inferred_scheme_id,
                canonical_scheme_name=final_name,
                normalized_name_key=normalize_scheme_name_key(final_name),
                official_scheme_identifier=final_ident,
                normalized_identifier_key=normalize_scheme_identifier(final_ident),
                department_name=final_dept,
                scheme_category=final_cat,
                status="EXTRACTED",
                conflicts_json=[],
                link_history_json=[],
            )
            self.db.add(target_bundle)
            await self.db.flush()

        # 8. Persist links atomically without mutating live SchemeMaster
        newly_meta = 0
        newly_doc = 0
        newly_rule = 0
        for m in meta_cands:
            if m.bundle_id != target_bundle.bundle_id:
                m.bundle_id = target_bundle.bundle_id
                newly_meta += 1
            if target_bundle.scheme_id and m.scheme_id is None:
                m.scheme_id = target_bundle.scheme_id
        for d in doc_cands:
            if d.bundle_id != target_bundle.bundle_id:
                d.bundle_id = target_bundle.bundle_id
                newly_doc += 1
            if target_bundle.scheme_id and d.scheme_id is None:
                d.scheme_id = target_bundle.scheme_id
        for r in rule_cands:
            if r.bundle_id != target_bundle.bundle_id:
                r.bundle_id = target_bundle.bundle_id
                newly_rule += 1
            if target_bundle.scheme_id and r.scheme_id is None:
                r.scheme_id = target_bundle.scheme_id

        # Backfill missing descriptive bundle fields cleanly (never overwrite existing)
        if not target_bundle.official_scheme_identifier and inferred_ident:
            target_bundle.official_scheme_identifier = inferred_ident[:100]
            target_bundle.normalized_identifier_key = normalize_scheme_identifier(
                inferred_ident
            )
        if not target_bundle.department_name:
            dept = (request.department_name or "").strip() or next(
                (m.department_name for m in meta_cands if m.department_name), None
            )
            if dept:
                target_bundle.department_name = dept[:255]
        if not target_bundle.scheme_category:
            cat = (request.scheme_category or "").strip() or next(
                (m.scheme_category for m in meta_cands if m.scheme_category), None
            )
            if cat:
                target_bundle.scheme_category = cat[:50]

        now = _utcnow()
        history = list(target_bundle.link_history_json or [])
        history.append(
            {
                "event": "LINKED",
                "timestamp": now.isoformat(),
                "actor_user_id": str(admin_user.user_id),
                "metadata_linked": newly_meta,
                "document_linked": newly_doc,
                "eligibility_linked": newly_rule,
                "notes": request.link_notes,
            }
        )
        target_bundle.link_history_json = history
        target_bundle.updated_at = now
        await self.db.flush()

        # Re-load full bundle to compute persisted conflict/duplicate snapshot
        bundle = await self._load_bundle_ORM(target_bundle.bundle_id)
        dup_warnings, conf_warnings = _analyze_bundle_conflicts_and_duplicates(
            bundle,
            list(bundle.metadata_candidates),
            list(bundle.document_candidates),
            list(bundle.eligibility_candidates),
        )
        bundle.conflicts_json = dup_warnings + conf_warnings
        await self.db.flush()

        await AdminAuditService(self.db).record(
            actor=admin_user,
            action="SCHEME_CANDIDATES_LINKED",
            entity_type="SCHEME_CANDIDATE_BUNDLE",
            entity_id=bundle.bundle_id,
            after={
                "canonical_scheme_name": bundle.canonical_scheme_name,
                "scheme_id": str(bundle.scheme_id) if bundle.scheme_id else None,
                "newly_linked": {
                    "metadata": newly_meta,
                    "document": newly_doc,
                    "eligibility": newly_rule,
                },
                "duplicate_count": len(dup_warnings),
                "conflict_count": len(conf_warnings),
            },
            context={"link_notes": request.link_notes},
        )

        detail = await self.get_bundle_detail(bundle.bundle_id)
        return SchemeCandidateLinkResponse(
            bundle=detail,
            reused=False,
            newly_linked={
                "metadata": newly_meta,
                "document": newly_doc,
                "eligibility": newly_rule,
            },
            already_linked={
                "metadata": len(meta_cands) - newly_meta,
                "document": len(doc_cands) - newly_doc,
                "eligibility": len(rule_cands) - newly_rule,
            },
        )

    async def unlink_candidates(
        self,
        bundle_id: uuid.UUID,
        request: SchemeCandidateUnlinkRequest,
        *,
        admin_user: UserAccount,
    ) -> SchemeReviewBundleDetailOut:
        """Safely detach candidates from a bundle without deleting candidates or versions."""
        bundle = await self._load_bundle_ORM(bundle_id)

        unlinked_meta = 0
        unlinked_doc = 0
        unlinked_rule = 0
        meta_set = set(request.metadata_candidate_ids)
        doc_set = set(request.document_candidate_ids)
        rule_set = set(request.eligibility_candidate_ids)

        for m in bundle.metadata_candidates:
            if m.candidate_id in meta_set:
                m.bundle_id = None
                unlinked_meta += 1
        for d in bundle.document_candidates:
            if d.doc_candidate_id in doc_set:
                d.bundle_id = None
                unlinked_doc += 1
        for r in bundle.eligibility_candidates:
            if r.candidate_id in rule_set:
                r.bundle_id = None
                unlinked_rule += 1

        now = _utcnow()
        before_status = bundle.status
        if bundle.status == "APPROVED" and (unlinked_meta + unlinked_doc + unlinked_rule) > 0:
            bundle.status = "CHANGES_REQUESTED"

        history = list(bundle.link_history_json or [])
        history.append(
            {
                "event": "UNLINKED",
                "timestamp": now.isoformat(),
                "actor_user_id": str(admin_user.user_id),
                "metadata_unlinked": unlinked_meta,
                "document_unlinked": unlinked_doc,
                "eligibility_unlinked": unlinked_rule,
                "reason": request.reason,
            }
        )
        bundle.link_history_json = history
        bundle.updated_at = now
        await self.db.flush()

        reloaded = await self._load_bundle_ORM(bundle.bundle_id)
        dup_w, conf_w = _analyze_bundle_conflicts_and_duplicates(
            reloaded,
            list(reloaded.metadata_candidates),
            list(reloaded.document_candidates),
            list(reloaded.eligibility_candidates),
        )
        reloaded.conflicts_json = dup_w + conf_w
        await self.db.flush()

        await AdminAuditService(self.db).record(
            actor=admin_user,
            action="SCHEME_CANDIDATES_UNLINKED",
            entity_type="SCHEME_CANDIDATE_BUNDLE",
            entity_id=reloaded.bundle_id,
            before={"status": before_status},
            after={
                "status": reloaded.status,
                "unlinked": {
                    "metadata": unlinked_meta,
                    "document": unlinked_doc,
                    "eligibility": unlinked_rule,
                },
                "reason": request.reason,
            },
        )
        return await self.get_bundle_detail(reloaded.bundle_id)

    async def review_bundle(
        self,
        bundle_id: uuid.UUID,
        *,
        decision: str,
        admin_user: UserAccount,
        review_notes: str | None = None,
    ) -> SchemeReviewBundleDetailOut:
        """
        Submit a parent review decision on a logical scheme bundle.

        NEVER silently approves child candidates and NEVER publishes live schemes.
        Blocks parent approval when any linked eligibility candidate is INVALID
        or critical conflicts exist.
        """
        if decision not in ("IN_REVIEW", "APPROVED", "REJECTED", "CHANGES_REQUESTED"):
            raise SchemeCandidateLinkingError("Invalid review decision", status_code=400)

        bundle = await self._load_bundle_ORM(bundle_id)
        if bundle.status == "REJECTED" and decision == "APPROVED":
            raise SchemeCandidateLinkingError(
                "A REJECTED scheme review bundle cannot be approved directly. Reopen to IN_REVIEW or CHANGES_REQUESTED first.",
                status_code=400,
            )

        dup_w, conf_w = _analyze_bundle_conflicts_and_duplicates(
            bundle,
            list(bundle.metadata_candidates),
            list(bundle.document_candidates),
            list(bundle.eligibility_candidates),
        )
        unified_status, _, _, blockers, _ = _compute_bundle_review_state(
            bundle,
            list(bundle.metadata_candidates),
            list(bundle.document_candidates),
            list(bundle.eligibility_candidates),
            dup_w,
            conf_w,
        )

        if decision == "APPROVED":
            invalid_cands = [
                r
                for r in bundle.eligibility_candidates
                if r.status != "REJECTED"
                and (r.validation_status or "VALID") == "INVALID"
            ]
            crit_confs = [w for w in conf_w if w.get("severity") == "CRITICAL"]
            if invalid_cands or crit_confs or unified_status == "INVALID_OR_BLOCKED":
                raise SchemeCandidateLinkingError(
                    "Cannot approve a bundle with INVALID eligibility candidates or CRITICAL conflicts.",
                    status_code=400,
                )

        before_status = bundle.status
        now = _utcnow()
        bundle.status = decision
        bundle.reviewed_by_user_id = admin_user.user_id
        bundle.reviewed_at = now
        bundle.updated_at = now
        if review_notes is not None:
            bundle.review_notes = review_notes
        await self.db.flush()

        await AdminAuditService(self.db).record(
            actor=admin_user,
            action=f"SCHEME_REVIEW_BUNDLE_{decision}",
            entity_type="SCHEME_CANDIDATE_BUNDLE",
            entity_id=bundle.bundle_id,
            before={"status": before_status},
            after={
                "status": bundle.status,
                "review_notes": bundle.review_notes,
                "child_candidates_mutated": False,
            },
        )
        return await self.get_bundle_detail(bundle.bundle_id)

    async def _build_summary(
        self, bundle: SchemeCandidateBundle
    ) -> tuple[
        SchemeReviewBundleSummaryOut,
        list[dict[str, Any]],
        list[dict[str, Any]],
    ]:
        metas = list(bundle.metadata_candidates)
        docs = list(bundle.document_candidates)
        rules = list(bundle.eligibility_candidates)

        dup_w, conf_w = _analyze_bundle_conflicts_and_duplicates(
            bundle, metas, docs, rules
        )
        (
            unified_status,
            overall_val_status,
            is_ready_to_publish,
            blockers,
            counts,
        ) = _compute_bundle_review_state(
            bundle, metas, docs, rules, dup_w, conf_w
        )

        src_doc_ids = {
            *[m.source_document_id for m in metas],
            *[d.source_document_id for d in docs],
            *[r.source_document_id for r in rules],
        }

        summary = SchemeReviewBundleSummaryOut(
            bundle_id=bundle.bundle_id,
            scheme_id=bundle.scheme_id,
            scheme_name_linked=bundle.scheme.scheme_name if bundle.scheme else None,
            canonical_scheme_name=bundle.canonical_scheme_name,
            official_scheme_identifier=bundle.official_scheme_identifier,
            department_name=bundle.department_name,
            scheme_category=bundle.scheme_category,
            bundle_review_status=bundle.status,
            unified_review_status=unified_status,  # type: ignore[arg-type]
            overall_validation_status=overall_val_status,  # type: ignore[arg-type]
            is_ready_to_publish=is_ready_to_publish,
            review_blockers=blockers,
            metadata_count=len(metas),
            document_count=len(docs),
            eligibility_count=len(rules),
            source_document_count=len(src_doc_ids),
            duplicate_count=len(dup_w),
            conflict_count=len(conf_w),
            invalid_eligibility_count=counts["invalid_eligibility_count"],
            unapproved_child_count=counts["unapproved_child_count"],
            avg_confidence=counts["avg_confidence"],
            reviewed_by_user_id=bundle.reviewed_by_user_id,
            reviewed_at=bundle.reviewed_at,
            review_notes=bundle.review_notes,
            created_at=bundle.created_at,
            updated_at=bundle.updated_at,
        )
        return summary, dup_w, conf_w

    async def list_bundles(
        self,
        *,
        page: int = 1,
        page_size: int = 25,
        review_status: str | None = None,
        validation_status: str | None = None,
        scheme_id: uuid.UUID | None = None,
        search: str | None = None,
    ) -> tuple[list[SchemeReviewBundleSummaryOut], int]:
        """List unified scheme review bundles filtered by review & validation statuses."""
        clauses: list[Any] = []
        if scheme_id is not None:
            clauses.append(SchemeCandidateBundle.scheme_id == scheme_id)
        if search:
            pat = ilike_pattern(search)
            if pat:
                clauses.append(
                    or_(
                        SchemeCandidateBundle.canonical_scheme_name.ilike(pat, escape="\\"),
                        SchemeCandidateBundle.official_scheme_identifier.ilike(
                            pat, escape="\\"
                        ),
                        SchemeCandidateBundle.department_name.ilike(pat, escape="\\"),
                    )
                )

        if review_status and review_status.upper() != "ALL":
            req_rs = review_status.upper()
            if req_rs not in UNIFIED_REVIEW_STATUSES and req_rs not in CANDIDATE_STATUSES:
                raise SchemeCandidateLinkingError(
                    f"review_status must be one of: {', '.join(UNIFIED_REVIEW_STATUSES)}",
                    status_code=400,
                )

        if validation_status and validation_status.upper() != "ALL":
            if validation_status.upper() not in ("VALID", "NEEDS_REVIEW", "INVALID"):
                raise SchemeCandidateLinkingError(
                    "validation_status must be one of: VALID, NEEDS_REVIEW, INVALID",
                    status_code=400,
                )

        bundles = list(
            (
                await self.db.execute(
                    select(SchemeCandidateBundle)
                    .options(
                        selectinload(SchemeCandidateBundle.scheme),
                        selectinload(SchemeCandidateBundle.metadata_candidates).selectinload(
                            SchemeMetadataCandidate.documents
                        ),
                        selectinload(SchemeCandidateBundle.document_candidates),
                        selectinload(SchemeCandidateBundle.eligibility_candidates),
                    )
                    .where(*clauses)
                    .order_by(
                        SchemeCandidateBundle.updated_at.desc(),
                        SchemeCandidateBundle.bundle_id,
                    )
                )
            )
            .scalars()
            .all()
        )

        matched: list[SchemeReviewBundleSummaryOut] = []
        req_review_upper = review_status.upper() if review_status else None
        req_val_upper = validation_status.upper() if validation_status else None

        for b in bundles:
            summary, _, _ = await self._build_summary(b)
            if req_review_upper and req_review_upper != "ALL":
                if summary.unified_review_status != req_review_upper and summary.bundle_review_status != req_review_upper:
                    continue
            if req_val_upper and req_val_upper != "ALL":
                if summary.overall_validation_status != req_val_upper:
                    continue
            matched.append(summary)

        total = len(matched)
        start = (page - 1) * page_size
        end = start + page_size
        return matched[start:end], total

    async def get_bundle_detail(
        self,
        bundle_id: uuid.UUID,
        *,
        review_status: str | None = None,
        validation_status: str | None = None,
    ) -> SchemeReviewBundleDetailOut:
        """
        Build the complete unified scheme review record including source documents,
        content provenance, evidence citations, validation status, confidence,
        duplicate/conflict warnings, and audit history.
        """
        bundle = await self._load_bundle_ORM(bundle_id)
        summary, dup_w, conf_w = await self._build_summary(bundle)

        metas = list(bundle.metadata_candidates)
        docs = list(bundle.document_candidates)
        rules = list(bundle.eligibility_candidates)

        # Load deduplicated source documents + content provenance
        src_doc_ids = sorted(
            {
                *[m.source_document_id for m in metas],
                *[d.source_document_id for d in docs],
                *[r.source_document_id for r in rules],
            },
            key=str,
        )
        src_docs_out: list[BundleSourceDocumentOut] = []
        docs_lookup: dict[uuid.UUID, SchemeSourceDocument] = {}
        if src_doc_ids:
            sd_rows = list(
                (
                    await self.db.execute(
                        select(SchemeSourceDocument)
                        .options(selectinload(SchemeSourceDocument.contents))
                        .where(SchemeSourceDocument.source_document_id.in_(src_doc_ids))
                        .order_by(SchemeSourceDocument.created_at)
                    )
                )
                .scalars()
                .all()
            )
            for sd in sd_rows:
                docs_lookup[sd.source_document_id] = sd
                content_items = [
                    SourceContentProvenanceOut(
                        content_id=c.content_id,
                        content_type=c.content_type,
                        language=c.language,
                        processing_status=c.processing_status,
                        extraction_version=c.extraction_version,
                        ocr_engine=c.ocr_engine,
                        confidence=c.confidence,
                        source_content_id=c.source_content_id,
                        source_text_hash=c.source_text_hash,
                        translation_provider=c.translation_provider,
                        normalized_at=c.normalized_at,
                    )
                    for c in sorted(sd.contents, key=lambda x: x.created_at)
                ]
                src_docs_out.append(
                    BundleSourceDocumentOut(
                        source_document_id=sd.source_document_id,
                        source_id=sd.source_id,
                        scheme_id=sd.scheme_id,
                        document_name=sd.document_name,
                        document_url=sd.document_url,
                        document_type=sd.document_type,
                        language=sd.language,
                        detected_language=sd.detected_language,
                        translation_status=sd.translation_status,
                        processing_status=sd.processing_status,
                        ingestion_mode=sd.ingestion_mode,
                        version=sd.version,
                        content_hash=sd.content_hash,
                        contents=content_items,
                    )
                )

        # Optional child filter validation
        filter_rs = review_status.upper() if review_status and review_status.upper() != "ALL" else None
        filter_vs = validation_status.upper() if validation_status and validation_status.upper() != "ALL" else None
        if filter_rs and filter_rs not in CANDIDATE_STATUSES and filter_rs not in UNIFIED_REVIEW_STATUSES:
            raise SchemeCandidateLinkingError(
                f"review_status filter must be one of: {', '.join(CANDIDATE_STATUSES)}",
                status_code=400,
            )
        if filter_vs and filter_vs not in ("VALID", "NEEDS_REVIEW", "INVALID"):
            raise SchemeCandidateLinkingError(
                "validation_status filter must be one of: VALID, NEEDS_REVIEW, INVALID",
                status_code=400,
            )

        meta_out: list[BundleMetadataCandidateOut] = []
        for m in metas:
            if filter_rs:
                if filter_rs == "AWAITING_REVIEW" and m.status != "EXTRACTED":
                    continue
                elif filter_rs in CANDIDATE_STATUSES and m.status != filter_rs:
                    continue
            doc_obj = docs_lookup.get(m.source_document_id)
            child_docs = [DocumentCandidateOut.model_validate(cd) for cd in m.documents]
            meta_out.append(
                BundleMetadataCandidateOut(
                    candidate_id=m.candidate_id,
                    bundle_id=m.bundle_id,
                    source_document_id=m.source_document_id,
                    normalized_content_id=m.normalized_content_id,
                    extracted_content_id=m.extracted_content_id,
                    source_content_hash=m.source_content_hash,
                    scheme_id=m.scheme_id,
                    resource_id=m.resource_id,
                    scheme_name=m.scheme_name,
                    official_scheme_identifier=m.official_scheme_identifier,
                    department_name=m.department_name,
                    scheme_category=m.scheme_category,
                    target_persona=m.target_persona,
                    application_mode=m.application_mode,
                    application_url=m.application_url,
                    application_window_type=m.application_window_type,
                    start_date=m.start_date,
                    end_date=m.end_date,
                    extraction_method=m.extraction_method,
                    model_provider=m.model_provider,
                    model_version=m.model_version,
                    confidence=m.confidence,
                    status=m.status,
                    effective_approved=bool(m.status == "APPROVED"),
                    reviewed_by_user_id=m.reviewed_by_user_id,
                    reviewed_at=m.reviewed_at,
                    review_notes=m.review_notes,
                    extracted_at=m.extracted_at,
                    created_at=m.created_at,
                    updated_at=m.updated_at,
                    document_count=len(child_docs),
                    conflict_count=len(m.conflicts_json or []),
                    missing_fields_count=len(m.missing_fields_json or []),
                    document_name=doc_obj.document_name if doc_obj else None,
                    scheme_name_linked=bundle.scheme.scheme_name if bundle.scheme else None,
                    description=m.description,
                    benefit_description=m.benefit_description,
                    benefits_json=m.benefits_json,
                    official_source_url=m.official_source_url,
                    deadlines_json=m.deadlines_json,
                    contact_details_json=m.contact_details_json,
                    field_evidence_json=m.field_evidence_json,
                    conflicts_json=m.conflicts_json,
                    missing_fields_json=m.missing_fields_json,
                    documents=child_docs,
                )
            )

        doc_out: list[BundleDocumentCandidateOut] = []
        for d in docs:
            if filter_rs:
                if filter_rs == "AWAITING_REVIEW" and d.status != "EXTRACTED":
                    continue
                elif filter_rs in CANDIDATE_STATUSES and d.status != filter_rs:
                    continue
            doc_out.append(
                BundleDocumentCandidateOut(
                    doc_candidate_id=d.doc_candidate_id,
                    metadata_candidate_id=d.metadata_candidate_id,
                    source_document_id=d.source_document_id,
                    normalized_content_id=d.normalized_content_id,
                    extracted_content_id=d.extracted_content_id,
                    scheme_id=d.scheme_id,
                    bundle_id=d.bundle_id,
                    canonical_document_type=d.canonical_document_type,
                    document_name=d.document_name,
                    description=d.description,
                    mandatory_flag=d.mandatory_flag,
                    requirement_level=d.requirement_level,
                    source_page=d.source_page,
                    source_section=d.source_section,
                    evidence_text=d.evidence_text,
                    original_evidence_text=d.original_evidence_text,
                    confidence=d.confidence,
                    conflict_flag=d.conflict_flag,
                    conflict_detail=d.conflict_detail,
                    status=d.status,
                    effective_approved=bool(d.status == "APPROVED"),
                    reviewed_by_user_id=d.reviewed_by_user_id,
                    reviewed_at=d.reviewed_at,
                    review_notes=d.review_notes,
                    created_at=d.created_at,
                    updated_at=d.updated_at,
                )
            )

        rule_service = RuleExtractionService(self.db)
        elig_out: list[BundleEligibilityCandidateOut] = []
        for r in rules:
            val_st = r.validation_status or "VALID"
            if filter_vs and val_st != filter_vs:
                continue
            if filter_rs:
                if filter_rs == "INVALID_OR_BLOCKED" and val_st != "INVALID":
                    continue
                elif filter_rs == "REQUIRES_HUMAN_REVIEW" and (
                    val_st != "NEEDS_REVIEW" and r.status != "CHANGES_REQUESTED"
                ):
                    continue
                elif filter_rs == "AWAITING_REVIEW" and r.status != "EXTRACTED":
                    continue
                elif filter_rs in CANDIDATE_STATUSES and r.status != filter_rs:
                    continue

            rule_tree = (
                r.raw_extraction_payload
                if isinstance(r.raw_extraction_payload, dict)
                and r.raw_extraction_payload.get("type") == "group"
                else rule_service.build_candidate_tree(r).model_dump()
            )
            explanation = rule_service.generate_tree_explanation(rule_tree)
            readiness = (
                "BLOCKED_INVALID"
                if val_st == "INVALID"
                else (
                    "REQUIRES_HUMAN_REVIEW"
                    if val_st == "NEEDS_REVIEW"
                    else "READY_FOR_REVIEW"
                )
            )
            # INVARIANT: INVALID candidates are never effectively approved;
            # NEEDS_REVIEW and INVALID candidates are never publishable without resolution
            eff_approved = bool(r.status == "APPROVED" and val_st != "INVALID")
            publishable = bool(
                eff_approved
                and val_st == "VALID"
                and (r.scheme_id is not None or bundle.scheme_id is not None)
            )
            doc_obj = docs_lookup.get(r.source_document_id)
            elig_out.append(
                BundleEligibilityCandidateOut(
                    candidate_id=r.candidate_id,
                    bundle_id=r.bundle_id,
                    source_document_id=r.source_document_id,
                    normalized_content_id=r.normalized_content_id,
                    extracted_content_id=r.extracted_content_id,
                    metadata_candidate_id=r.metadata_candidate_id,
                    scheme_id=r.scheme_id,
                    resource_id=r.resource_id,
                    group_name=r.group_name,
                    group_operator=r.group_operator,
                    parameter_name=r.parameter_name,
                    operator=r.operator,
                    required_value=r.required_value,
                    rule_description=r.rule_description,
                    extraction_method=r.extraction_method,
                    extraction_version=r.extraction_version,
                    ast_schema_version=r.ast_schema_version,
                    model_provider=r.model_provider,
                    model_version=r.model_version,
                    confidence=float(r.confidence) if r.confidence is not None else None,
                    status=r.status,
                    effective_approved=eff_approved,
                    validation_status=val_st,
                    review_readiness=readiness,
                    is_publishable=publishable,
                    validation_warnings=list(r.validation_warnings or []),
                    condition_provenance_json=dict(r.condition_provenance_json or {}),
                    rule_tree=rule_tree,
                    human_explanation=explanation,
                    candidate_version=int(r.candidate_version or 1),
                    ast_history_json=list(r.ast_history_json or []),
                    source_text=r.source_text,
                    original_source_text=r.original_source_text,
                    source_page=r.source_page,
                    source_section=r.source_section,
                    reviewed_by_user_id=r.reviewed_by_user_id,
                    reviewed_at=r.reviewed_at,
                    review_notes=r.review_notes,
                    extracted_at=r.extracted_at,
                    created_at=r.created_at,
                    updated_at=r.updated_at,
                    document_name=doc_obj.document_name if doc_obj else None,
                    scheme_name=bundle.scheme.scheme_name if bundle.scheme else None,
                )
            )

        # Load scoped audit log entries cleanly
        tracked_entity_ids = [
            bundle.bundle_id,
            *[m.candidate_id for m in metas],
            *[d.doc_candidate_id for d in docs],
            *[r.candidate_id for r in rules],
        ]
        audit_clauses = [
            AdminAuditLog.entity_id.in_(tracked_entity_ids),
        ]
        if src_doc_ids:
            audit_clauses.append(
                and_(
                    AdminAuditLog.entity_id.in_(src_doc_ids),
                    AdminAuditLog.action.in_(
                        (
                            "METADATA_EXTRACTION_COMPLETED",
                            "AST_ELIGIBILITY_EXTRACTED",
                        )
                    ),
                )
            )

        audit_rows = list(
            (
                await self.db.execute(
                    select(AdminAuditLog)
                    .where(or_(*audit_clauses))
                    .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.audit_id)
                    .limit(100)
                )
            )
            .scalars()
            .all()
        )
        audit_out = [
            BundleAuditEntryOut(
                audit_id=a.audit_id,
                action=a.action,
                entity_type=a.entity_type,
                entity_id=a.entity_id,
                actor_email=a.actor_email,
                outcome=a.outcome,
                before_state=a.before_state,
                after_state=a.after_state,
                context=a.context,
                created_at=a.created_at,
            )
            for a in audit_rows
        ]

        return SchemeReviewBundleDetailOut(
            **summary.model_dump(),
            source_documents=src_docs_out,
            metadata_candidates=meta_out,
            document_candidates=doc_out,
            eligibility_candidates=elig_out,
            duplicate_warnings=dup_w,
            conflict_warnings=conf_w,
            link_history=list(bundle.link_history_json or []),
            audit_history=audit_out,
        )


__all__ = [
    "SchemeCandidateLinkingError",
    "SchemeCandidateLinkingService",
    "normalize_scheme_identifier",
    "normalize_scheme_name_key",
]
