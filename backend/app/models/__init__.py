"""ORM models package. Import all models here so Alembic autodiscovery works."""

from app.models.citizen import CitizenMaster, DemographicProfile, FinancialProfile, LocationProfile
from app.models.scheme import SchemeMaster, SchemeRuleGroup, SchemeEligibilityRule, SchemeDocumentMaster
from app.models.assessment import EligibilityAssessment
from app.models.document import CitizenDocument

# Phase 1: dynamic forms
from app.models.form import (
    FormCondition,
    FormDefinition,
    FormQuestion,
    FormQuestionOption,
    FormSection,
    QUESTION_TYPES,
)
# Phase 1: form submissions and typed answers
from app.models.submission import ANSWER_SOURCES, SUBMISSION_STATUSES, FormAnswer, FormSubmission
# Phase 1: profile facts
from app.models.profile_fact import (
    FACT_DATA_TYPES,
    FACT_SOURCES,
    ProfileFact,
    ProfileFactProvenance,
)
# Phase 1: normalized domain profiles
from app.models.domain_profile import (
    AgricultureProfile,
    AssetProfile,
    DisabilityProfile,
    EducationProfile,
    EmploymentProfile,
    FamilyMember,
)
from app.models.education_record import EducationRecord
# Phase 1: scheme sources and ingestion infrastructure
from app.models.scheme_source import (
    CONTENT_TYPES,
    INGESTION_ITEM_STATUSES,
    PROCESSING_STATUSES,
    RESOURCE_STATUSES,
    RESOURCE_TYPES,
    SCHEME_SOURCE_TYPES,
    SchemeIngestionItem,
    SchemeIngestionRun,
    SchemeRuleProvenance,
    SchemeSource,
    SchemeSourceContent,
    SchemeSourceDocument,
    SchemeSourceResource,
)

# Auth models (added after the existing domain models)
from app.models.auth import UserAccount, UserRole, UserSession

# Admin governance: append-only admin audit trail
from app.models.admin_audit import AdminAuditLog
from app.models.admin_access_request import AdminAccessRequest
from app.models.background_job import BackgroundJob, BackgroundJobAttempt
from app.models.scheme_discovery_candidate import SchemeDiscoveryCandidate, SchemeDiscoveryDocument

# Phase 3C: candidate rules and extraction
from app.models.scheme_rule_candidate import (
    CANDIDATE_STATUSES,
    EXTRACTION_METHODS,
    SchemeRuleCandidate,
)

# Phase 3D: immutable published scheme rule versions
from app.models.scheme_rule_version import (
    RULE_VERSION_STATUSES,
    SchemeRuleVersion,
)

# Batch 3A: metadata and required-document candidates
from app.models.scheme_metadata_candidate import (
    APPLICATION_MODES,
    DOCUMENT_REQUIREMENT_LEVELS,
    METADATA_EXTRACTION_METHODS,
    SchemeDocumentCandidate,
    SchemeMetadataCandidate,
)

# Batch 4A: scheme candidate linking and unified review bundles
from app.models.scheme_candidate_bundle import (
    UNIFIED_REVIEW_STATUSES,
    SchemeCandidateBundle,
)

# Batch 4B: coordinated scheme publication versions
from app.models.scheme_publication_version import (
    PUBLICATION_MODES,
    PUBLICATION_STATUSES,
    SchemePublicationVersion,
)

# RAG Chatbot chunks
from app.models.rag import RagDocumentChunk
from app.models.scheme_intelligence_run import SchemeIntelligenceRun
from app.models.scheme_source_monitoring import SchemeSourceChange, SchemeSourceMonitorState

__all__ = [
    "CitizenMaster",
    "DemographicProfile",
    "FinancialProfile",
    "LocationProfile",
    "SchemeMaster",
    "SchemeRuleGroup",
    "SchemeEligibilityRule",
    "SchemeDocumentMaster",
    "CitizenDocument",
    "EligibilityAssessment",
    # Phase 1: forms
    "FormDefinition",
    "FormSection",
    "FormQuestion",
    "FormQuestionOption",
    "FormCondition",
    "QUESTION_TYPES",
    # Phase 1: submissions
    "FormSubmission",
    "FormAnswer",
    "SUBMISSION_STATUSES",
    "ANSWER_SOURCES",
    # Phase 1: profile facts
    "ProfileFact",
    "ProfileFactProvenance",
    "FACT_DATA_TYPES",
    "FACT_SOURCES",
    # Phase 1: domain profiles
    "EducationProfile",
    "EducationRecord",
    "EmploymentProfile",
    "FamilyMember",
    "AgricultureProfile",
    "DisabilityProfile",
    "AssetProfile",
    # Phase 1: scheme sources
    "SchemeSource",
    "SchemeSourceDocument",
    "SchemeSourceContent",
    "SchemeRuleProvenance",
    "SchemeIngestionRun",
    # Phase 3B: resources and ingestion items
    "SchemeSourceResource",
    "SchemeIngestionItem",
    "RESOURCE_TYPES",
    "RESOURCE_STATUSES",
    "INGESTION_ITEM_STATUSES",
    "SCHEME_SOURCE_TYPES",
    "CONTENT_TYPES",
    "PROCESSING_STATUSES",
    # Auth
    "UserAccount",
    "UserRole",
    "UserSession",
    # Admin governance
    "AdminAuditLog",
    "AdminAccessRequest",
    "BackgroundJob",
    "BackgroundJobAttempt",
    "SchemeDiscoveryCandidate",
    "SchemeDiscoveryDocument",
    "SchemeIntelligenceRun",
    "SchemeSourceChange",
    "SchemeSourceMonitorState",
    # Phase 3C: candidate rules
    "SchemeRuleCandidate",
    "CANDIDATE_STATUSES",
    "EXTRACTION_METHODS",
    # Phase 3D: scheme rule versions
    "SchemeRuleVersion",
    "RULE_VERSION_STATUSES",
    # Batch 3A: metadata and required-document candidates
    "APPLICATION_MODES",
    "DOCUMENT_REQUIREMENT_LEVELS",
    "METADATA_EXTRACTION_METHODS",
    "SchemeDocumentCandidate",
    "SchemeMetadataCandidate",
    # Batch 4A: scheme candidate linking and unified review bundles
    "SchemeCandidateBundle",
    "UNIFIED_REVIEW_STATUSES",
    # Batch 4B: coordinated scheme publication versions
    "SchemePublicationVersion",
    "PUBLICATION_STATUSES",
    "PUBLICATION_MODES",
]
