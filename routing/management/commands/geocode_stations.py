"""Resumable management command to geocode imported US fuel stations."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from routing.services.geocoding import geocode_stations_batch


class Command(BaseCommand):
    help = "Geocode imported US fuel stations using Census Batch, Census Gazetteer, and Nominatim."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--retry-unmatched",
            action="store_true",
            help="Retry stations previously marked unmatched.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Re-geocode all active stations.",
        )
        parser.add_argument(
            "--skip-nominatim",
            action="store_true",
            help="Skip Tier-3 Nominatim fallback for cities not in the Census Gazetteer.",
        )
        parser.add_argument(
            "--nominatim-limit",
            type=int,
            default=None,
            help="Optional cap on live Nominatim queries during this run (for resumable batching).",
        )

    def handle(self, *args, **options) -> None:
        report = geocode_stations_batch(
            retry_unmatched=options["retry_unmatched"],
            force=options["force"],
            use_nominatim=not options["skip_nominatim"],
            nominatim_limit=options["nominatim_limit"],
        )
        self.stdout.write(self.style.SUCCESS("Station geocoding run finished."))
        self.stdout.write(json.dumps(report.to_dict(), indent=2))
