"""Standalone script to print a data-quality and geocoding readiness report."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from django.db.models import Count, Max, Min

from routing.models import FuelImportQuarantine, FuelStation


def generate_report() -> dict:
    total_stations = FuelStation.objects.count()
    active_stations = FuelStation.objects.filter(is_active=True).count()
    geo_counts = dict(
        FuelStation.objects.values_list("geocoding_status").annotate(count=Count("id"))
    )
    precision_counts = dict(
        FuelStation.objects.values_list("geocoding_precision").annotate(count=Count("id"))
    )
    price_stats = FuelStation.objects.aggregate(
        min_price=Min("retail_price"),
        max_price=Max("retail_price"),
    )
    quarantine_counts = dict(
        FuelImportQuarantine.objects.values_list("reason_code").annotate(count=Count("id"))
    )

    return {
        "stations": {
            "total": total_stations,
            "active": active_stations,
            "geocoding_status": geo_counts,
            "geocoding_precision": precision_counts,
            "min_price": str(price_stats["min_price"]) if price_stats["min_price"] else None,
            "max_price": str(price_stats["max_price"]) if price_stats["max_price"] else None,
        },
        "quarantine": {
            "total_quarantined": sum(quarantine_counts.values()),
            "by_reason": quarantine_counts,
        },
    }


if __name__ == "__main__":
    print(json.dumps(generate_report(), indent=2))
