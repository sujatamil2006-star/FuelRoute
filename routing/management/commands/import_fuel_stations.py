"""Management command to import fuel stations from the OPIS CSV dataset."""

from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from routing.services.station_importer import import_stations_from_csv


class Command(BaseCommand):
    help = "Import and normalize US fuel stations from a CSV file and generate a data-quality report."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "csv_path",
            nargs="?",
            default=str(Path(settings.BASE_DIR) / "data" / "fuel-prices-for-be-assessment.csv"),
            help="Path to the fuel prices CSV file.",
        )
        parser.add_argument(
            "--report-path",
            default=None,
            help="Optional custom path for the JSON data-quality report.",
        )
        parser.add_argument(
            "--keep-quarantine-history",
            action="store_true",
            help="Append quarantine rows instead of replacing prior quarantine audit entries.",
        )

    def handle(self, *args, **options) -> None:
        csv_path = options["csv_path"]
        try:
            summary = import_stations_from_csv(
                csv_path,
                report_path=options["report_path"],
                keep_quarantine_history=options["keep_quarantine_history"],
            )
        except (FileNotFoundError, ValueError) as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(self.style.SUCCESS("Fuel station CSV import complete."))
        self.stdout.write(json.dumps(summary.to_dict(), indent=2))
