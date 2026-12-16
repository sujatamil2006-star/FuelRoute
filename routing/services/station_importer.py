"""CSV ingestion, normalization, deduplication, and data-quality reporting."""

from __future__ import annotations

import csv
import json
import uuid
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction

from routing.models import FuelImportQuarantine, FuelStation
from routing.services.us_constants import CANADIAN_PROVINCE_CODES, US_STATE_CODES

REQUIRED_COLUMNS = (
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Rack ID",
    "Retail Price",
)


def normalize_text(value: str | None) -> str:
    """Trim whitespace and collapse repeated internal spaces."""
    if value is None:
        return ""
    return " ".join(value.strip().split())


def classify_address_format(address: str) -> str:
    """Categorize address string format for geocoding readiness reporting."""
    upper = address.upper()
    if "EXIT" in upper:
        return "highway_exit"
    if upper and upper[0].isdigit():
        return "numbered_street_or_marker"
    return "highway_or_intersection"


@dataclass
class ParsedStationRow:
    row_number: int
    opis_id: str
    name: str
    address: str
    city: str
    state: str
    rack_id: str
    retail_price: Decimal
    raw_payload: dict[str, Any]


@dataclass
class ImportSummary:
    import_batch_id: str
    source_file: str
    total_rows_read: int
    valid_us_rows: int
    unique_us_stations: int
    created_count: int
    updated_count: int
    quarantined_count: int
    quarantine_breakdown: dict[str, int]
    state_breakdown: dict[str, int]
    address_format_breakdown: dict[str, int]
    price_min: str | None
    price_max: str | None
    report_path: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_price(raw_price: str) -> Decimal | None:
    """Parse a positive retail fuel price into Decimal, returning None if invalid."""
    cleaned = normalize_text(raw_price).replace("$", "")
    if not cleaned:
        return None
    try:
        price = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not price.is_finite() or price <= Decimal("0") or price > Decimal("25"):
        return None
    return price.quantize(Decimal("0.00000001"))


def _build_quarantine_record(
    batch_id: str,
    row_number: int,
    raw_row: dict[str, Any],
    reason_code: str,
    reason_detail: str,
) -> FuelImportQuarantine:
    return FuelImportQuarantine(
        import_batch_id=batch_id,
        row_number=row_number,
        opis_id=normalize_text(raw_row.get("OPIS Truckstop ID")),
        station_name=normalize_text(raw_row.get("Truckstop Name")),
        raw_state=normalize_text(raw_row.get("State")).upper(),
        raw_price=normalize_text(raw_row.get("Retail Price")),
        reason_code=reason_code,
        reason_detail=reason_detail,
        raw_payload=dict(raw_row),
    )


def import_stations_from_csv(
    csv_path: str | Path,
    *,
    report_path: str | Path | None = None,
    keep_quarantine_history: bool = False,
) -> ImportSummary:
    """Import and normalize US fuel stations from CSV, quarantining invalid/duplicate rows."""
    source_path = Path(csv_path)
    if not source_path.exists():
        raise FileNotFoundError(f"CSV file not found: {source_path}")

    batch_id = uuid.uuid4().hex[:12]
    quarantine_records: list[FuelImportQuarantine] = []
    quarantine_counts: Counter[str] = Counter()
    state_counts: Counter[str] = Counter()
    address_format_counts: Counter[str] = Counter()
    valid_by_opis: dict[str, list[ParsedStationRow]] = defaultdict(list)

    total_rows_read = 0
    seen_exact_rows: set[tuple[str, ...]] = set()

    with source_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("CSV file has no header row.")
        missing_cols = [col for col in REQUIRED_COLUMNS if col not in reader.fieldnames]
        if missing_cols:
            raise ValueError(f"CSV is missing required columns: {missing_cols}")

        for idx, raw_row in enumerate(reader, start=1):
            total_rows_read += 1
            opis_id = normalize_text(raw_row.get("OPIS Truckstop ID"))
            name = normalize_text(raw_row.get("Truckstop Name"))
            address = normalize_text(raw_row.get("Address"))
            city = normalize_text(raw_row.get("City"))
            state = normalize_text(raw_row.get("State")).upper()
            rack_id = normalize_text(raw_row.get("Rack ID"))
            raw_price = normalize_text(raw_row.get("Retail Price"))

            if not all([opis_id, name, address, city, state, raw_price]):
                reason = "MISSING_REQUIRED_FIELD"
                quarantine_counts[reason] += 1
                quarantine_records.append(
                    _build_quarantine_record(
                        batch_id,
                        idx,
                        raw_row,
                        reason,
                        "One or more required fields (OPIS ID, Name, Address, City, State, Retail Price) are empty.",
                    )
                )
                continue

            if state not in US_STATE_CODES:
                reason = (
                    "NON_US_CANADIAN_PROVINCE"
                    if state in CANADIAN_PROVINCE_CODES
                    else "NON_US_LOCATION"
                )
                quarantine_counts[reason] += 1
                quarantine_records.append(
                    _build_quarantine_record(
                        batch_id,
                        idx,
                        raw_row,
                        reason,
                        f"Excluded non-US state/province code '{state}'.",
                    )
                )
                continue

            parsed_price = parse_price(raw_price)
            if parsed_price is None:
                reason = "INVALID_OR_NON_POSITIVE_PRICE"
                quarantine_counts[reason] += 1
                quarantine_records.append(
                    _build_quarantine_record(
                        batch_id,
                        idx,
                        raw_row,
                        reason,
                        f"Invalid or out-of-range retail price '{raw_price}'.",
                    )
                )
                continue

            exact_sig = (opis_id, name, address, city, state, rack_id, str(parsed_price))
            if exact_sig in seen_exact_rows:
                reason = "EXACT_DUPLICATE_ROW"
                quarantine_counts[reason] += 1
                quarantine_records.append(
                    _build_quarantine_record(
                        batch_id,
                        idx,
                        raw_row,
                        reason,
                        f"Exact duplicate CSV row for OPIS ID {opis_id}.",
                    )
                )
                continue
            seen_exact_rows.add(exact_sig)

            valid_by_opis[opis_id].append(
                ParsedStationRow(
                    row_number=idx,
                    opis_id=opis_id,
                    name=name,
                    address=address,
                    city=city,
                    state=state,
                    rack_id=rack_id,
                    retail_price=parsed_price,
                    raw_payload=dict(raw_row),
                )
            )

    # Deduplicate multiple rows sharing the same OPIS Truckstop ID:
    # Keep the lowest valid retail price (tie-break: more descriptive name, earlier row).
    selected_rows: list[ParsedStationRow] = []
    for opis_id, group in valid_by_opis.items():
        group_sorted = sorted(
            group,
            key=lambda item: (item.retail_price, -len(item.name), item.row_number),
        )
        winner = group_sorted[0]
        selected_rows.append(winner)
        state_counts[winner.state] += 1
        address_format_counts[classify_address_format(winner.address)] += 1

        for extra in group_sorted[1:]:
            if extra.retail_price != winner.retail_price:
                reason = "DUPLICATE_OPIS_HIGHER_PRICE_CONSOLIDATED"
                detail = (
                    f"Consolidated duplicate OPIS ID {opis_id}: kept lowest price "
                    f"${winner.retail_price} (row {winner.row_number}); excluded ${extra.retail_price}."
                )
            else:
                reason = "DUPLICATE_OPIS_NAME_VARIANT_CONSOLIDATED"
                detail = (
                    f"Consolidated duplicate OPIS ID {opis_id} at same price ${winner.retail_price}: "
                    f"kept '{winner.name}' (row {winner.row_number}); excluded '{extra.name}'."
                )
            quarantine_counts[reason] += 1
            quarantine_records.append(
                _build_quarantine_record(
                    batch_id,
                    extra.row_number,
                    extra.raw_payload,
                    reason,
                    detail,
                )
            )

    valid_us_rows_count = sum(len(g) for g in valid_by_opis.values())
    prices = [row.retail_price for row in selected_rows]
    price_min = f"{min(prices):.4f}" if prices else None
    price_max = f"{max(prices):.4f}" if prices else None

    with transaction.atomic():
        if not keep_quarantine_history:
            FuelImportQuarantine.objects.all().delete()
        if quarantine_records:
            FuelImportQuarantine.objects.bulk_create(quarantine_records, batch_size=1000)

        existing_map = {
            station.opis_id: station
            for station in FuelStation.objects.filter(
                opis_id__in=[row.opis_id for row in selected_rows]
            )
        }

        to_create: list[FuelStation] = []
        to_update: list[FuelStation] = []
        for row in selected_rows:
            existing = existing_map.get(row.opis_id)
            if existing is None:
                to_create.append(
                    FuelStation(
                        opis_id=row.opis_id,
                        name=row.name,
                        address=row.address,
                        city=row.city,
                        state=row.state,
                        rack_id=row.rack_id,
                        retail_price=row.retail_price,
                        is_active=True,
                    )
                )
            else:
                location_changed = (
                    existing.address != row.address
                    or existing.city != row.city
                    or existing.state != row.state
                )
                existing.name = row.name
                existing.address = row.address
                existing.city = row.city
                existing.state = row.state
                existing.rack_id = row.rack_id
                existing.retail_price = row.retail_price
                existing.is_active = True
                if location_changed:
                    existing.latitude = None
                    existing.longitude = None
                    existing.geocoding_status = FuelStation.GeocodingStatus.PENDING
                    existing.geocoding_source = ""
                    existing.geocoding_precision = FuelStation.GeocodingPrecision.UNMATCHED
                    existing.geocoding_notes = "Reset after address change on CSV re-import."
                to_update.append(existing)

        if to_create:
            FuelStation.objects.bulk_create(to_create, batch_size=1000)
        if to_update:
            FuelStation.objects.bulk_update(
                to_update,
                fields=[
                    "name",
                    "address",
                    "city",
                    "state",
                    "rack_id",
                    "retail_price",
                    "is_active",
                    "latitude",
                    "longitude",
                    "geocoding_status",
                    "geocoding_source",
                    "geocoding_precision",
                    "geocoding_notes",
                ],
                batch_size=1000,
            )

    if report_path is None:
        output_path = Path(settings.BASE_DIR) / "data" / "processed" / "data_quality_report.json"
    else:
        output_path = Path(report_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    summary = ImportSummary(
        import_batch_id=batch_id,
        source_file=str(source_path),
        total_rows_read=total_rows_read,
        valid_us_rows=valid_us_rows_count,
        unique_us_stations=len(selected_rows),
        created_count=len(to_create),
        updated_count=len(to_update),
        quarantined_count=len(quarantine_records),
        quarantine_breakdown=dict(sorted(quarantine_counts.items())),
        state_breakdown=dict(sorted(state_counts.items())),
        address_format_breakdown=dict(sorted(address_format_counts.items())),
        price_min=price_min,
        price_max=price_max,
        report_path=str(output_path),
    )
    output_path.write_text(json.dumps(summary.to_dict(), indent=2), encoding="utf-8")
    return summary
