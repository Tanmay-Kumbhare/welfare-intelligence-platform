"""
Canonical JSON serialization and SHA-256 hashing for scheme rule AST trees.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonicalize_tree(tree: dict[str, Any] | Any) -> dict[str, Any]:
    """Convert a CandidateGroup or dict into a standard Python dict for serialization."""
    if hasattr(tree, "model_dump"):
        return tree.model_dump(mode="json")
    if hasattr(tree, "dict"):
        return tree.dict()
    if isinstance(tree, dict):
        return tree
    return dict(tree)


def hash_rule_tree(tree: dict[str, Any] | Any) -> str:
    """Deterministic SHA-256 hash of JSON-serialized canonical rule tree.

    Uses sort_keys=True and compact separators to ensure deterministic byte representation.
    Preserves child element ordering (child order in AND/OR groups is maintained as reviewed).
    """
    data = canonicalize_tree(tree)
    canonical_json = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
