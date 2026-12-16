"""Caching utilities for normalized geocoding and route keys."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from django.core.cache import cache


def normalize_location_query(raw_query: str) -> str:
    """Normalize a user location string for deterministic cache keys."""
    return " ".join(raw_query.strip().lower().split())


def build_cache_key(prefix: str, payload: dict[str, Any]) -> str:
    """Build a collision-resistant cache key from structured parameters."""
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:32]
    return f"fuelroute:{prefix}:{digest}"


def get_cached_value(key: str) -> Any:
    """Fetch a value from Django's configured cache backend."""
    return cache.get(key)


def set_cached_value(key: str, value: Any, ttl_seconds: int) -> None:
    """Store a value in Django's configured cache backend."""
    cache.set(key, value, timeout=ttl_seconds)
