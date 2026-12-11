"""Pure deterministic checks for scheme intelligence candidates."""

from __future__ import annotations
from typing import Any


def detect_field_conflicts(field_values: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    conflicts = []
    for field, entries in field_values.items():
        unique = {str(entry["value"]).strip().casefold() for entry in entries}
        if len(unique) > 1:
            conflicts.append({"type": "CROSS_DOCUMENT_CONFLICT", "field": field,
                              "values": entries, "requires_review": True})
    return conflicts


def calculate_completeness(required_fields: set[str], present_fields: set[str]) -> int:
    return round(100 * len(required_fields & present_fields) / len(required_fields)) if required_fields else 100
