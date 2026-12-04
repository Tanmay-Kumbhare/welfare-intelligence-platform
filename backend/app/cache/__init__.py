"""
Cache package - exports the unified Redis cache service and key helpers.
Replaces the previous in-process in-memory dict cache with Redis.
"""

from app.services.cache_service import (
    RECOMMENDATIONS_CACHE_TTL_SECONDS,
    RECOMMENDATIONS_CACHE_VERSION,
    RedisCacheService,
    cache_service,
    cache_service as cache,
    citizen_facts_key,
    citizen_key,
    clear_post_commit_cache_invalidations,
    defer_all_recommendations_invalidation,
    defer_recommendations_invalidation,
    eligibility_result_key,
    flush_post_commit_cache_invalidations,
    form_active_key,
    forms_list_key,
    invalidate_all_recommendations,
    invalidate_citizen,
    invalidate_citizen_facts,
    invalidate_form,
    invalidate_recommendations_for_citizen,
    invalidate_schemes,
    recommendations_key,
    scheme_detail_key,
    scheme_rules_key,
    schemes_all_key,
    schemes_filter_key,
)

# Backward-compatibility alias
TTLCache = RedisCacheService

__all__ = [
    "RECOMMENDATIONS_CACHE_TTL_SECONDS",
    "RECOMMENDATIONS_CACHE_VERSION",
    "RedisCacheService",
    "cache_service",
    "cache",
    "citizen_facts_key",
    "citizen_key",
    "clear_post_commit_cache_invalidations",
    "defer_all_recommendations_invalidation",
    "defer_recommendations_invalidation",
    "eligibility_result_key",
    "flush_post_commit_cache_invalidations",
    "form_active_key",
    "forms_list_key",
    "invalidate_all_recommendations",
    "invalidate_citizen",
    "invalidate_citizen_facts",
    "invalidate_form",
    "invalidate_recommendations_for_citizen",
    "invalidate_schemes",
    "recommendations_key",
    "scheme_detail_key",
    "scheme_rules_key",
    "schemes_all_key",
    "schemes_filter_key",
]
