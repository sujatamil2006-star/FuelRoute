"""Geocoding abstraction, station preparation pipeline, and US location validation."""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import time
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

import requests
from django.conf import settings

from routing.exceptions import GeocodingServiceError, LocationValidationError
from routing.models import FuelStation, GeocodeCache
from routing.services.cache_service import (
    build_cache_key,
    get_cached_value,
    normalize_location_query,
    set_cached_value,
)
from routing.services.us_constants import (
    CANADIAN_PROVINCE_CODES,
    US_STATE_CODES,
    US_STATE_NAME_TO_CODE,
    is_within_us_bounds,
    normalize_state_code,
)

logger = logging.getLogger(__name__)

CENSUS_GAZETTEER_URL = (
    "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
    "2024_Gazetteer/2024_Gaz_place_national.zip"
)

PLACE_SUFFIXES = (
    " city and borough",
    " metro government",
    " metropolitan government",
    " unified government",
    " consolidated government",
    " urban county",
    " municipality",
    " plantation",
    " community",
    " location",
    " township",
    " borough",
    " village",
    " town",
    " city",
    " cdp",
)

NON_US_COUNTRY_TOKENS = (
    "canada",
    "mexico",
    "united kingdom",
    "uk",
    "england",
    "france",
    "germany",
    "australia",
    "india",
    "china",
    "japan",
    "brazil",
    "ontario",
    "quebec",
    "alberta",
    "british columbia",
    "manitoba",
    "saskatchewan",
    "nova scotia",
    "new brunswick",
)


@dataclass
class GeocodeResult:
    """Normalized geocoding output."""

    query: str
    matched: bool
    latitude: float | None = None
    longitude: float | None = None
    source: str = ""
    precision: str = "unmatched"
    country_code: str = ""
    state_code: str = ""
    formatted_name: str = ""
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def normalize_city_name(raw_city: str, *, strip_suffix: bool = True) -> str:
    """Normalize a US city/place name for resilient Gazetteer matching."""
    text = " ".join(raw_city.strip().lower().split())
    text = text.replace(".", "")
    text = re.sub(r"[-/']", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    if strip_suffix:
        for suffix in PLACE_SUFFIXES:
            if text.endswith(suffix):
                text = text[: -len(suffix)].strip()
                break

    # Common US place abbreviations
    replacements = {
        r"\bst\b": "saint",
        r"\bste\b": "sainte",
        r"\bft\b": "fort",
        r"\bmt\b": "mount",
        r"\bjct\b": "junction",
        r"\bhts\b": "heights",
        r"\bspgs\b": "springs",
        r"\bctr\b": "center",
        r"\btwp\b": "township",
    }
    for pattern, repl in replacements.items():
        text = re.sub(pattern, repl, text)
    return " ".join(text.split())


def looks_like_street_address(address: str) -> bool:
    """Return True only when an address has a leading house/building number and isn't an exit/MM."""
    cleaned = " ".join(address.strip().split())
    upper = cleaned.upper()
    if not cleaned or not cleaned[0].isdigit():
        return False
    if "EXIT" in upper or "MILE" in upper or re.match(r"^1-\d+\b", upper):
        return False
    return True


def _validate_us_input_hint(raw_location: str) -> None:
    """Reject empty or obviously non-US location inputs before calling external APIs."""
    cleaned = " ".join(raw_location.strip().split())
    if not cleaned or len(cleaned) < 2:
        raise LocationValidationError(
            "Location must be a non-empty US city/state or street address.",
            details={"location": raw_location},
        )
    lower = cleaned.lower()
    for token in NON_US_COUNTRY_TOKENS:
        if re.search(rf"(^|,\s*|\s){re.escape(token)}$", lower):
            raise LocationValidationError(
                f"Location '{cleaned}' appears to be outside the United States.",
                details={"location": cleaned, "detected_non_us_token": token},
            )
    parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    if len(parts) >= 2:
        last_part = parts[-1].upper()
        if last_part in CANADIAN_PROVINCE_CODES:
            raise LocationValidationError(
                f"Location '{cleaned}' uses a Canadian province code ({last_part}); only US locations are supported.",
                details={"location": cleaned, "province_code": last_part},
            )


class BaseGeocoder:
    """Abstract geocoding provider interface."""

    provider_name = "base"

    def geocode(self, query: str) -> GeocodeResult:
        raise NotImplementedError


class CensusGeocoder(BaseGeocoder):
    """US Census Geocoder client for US street addresses (single and batch)."""

    provider_name = "us_census_api"

    def __init__(
        self,
        base_url: str | None = None,
        timeout: tuple[float, float] | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = (base_url or settings.US_CENSUS_GEOCODER_URL).rstrip("/")
        self.timeout = timeout or (
            float(settings.EXTERNAL_API_CONNECT_TIMEOUT),
            float(settings.EXTERNAL_API_READ_TIMEOUT),
        )
        self.session = session or requests.Session()

    def geocode(self, query: str) -> GeocodeResult:
        url = f"{self.base_url}/locations/onelineaddress"
        params = {
            "address": query,
            "benchmark": "Public_AR_Current",
            "format": "json",
        }
        try:
            resp = self.session.get(url, params=params, timeout=self.timeout)
            resp.raise_for_status()
            payload = resp.json()
        except requests.RequestException as exc:
            raise GeocodingServiceError(
                "US Census Geocoder request failed.",
                details={"provider": self.provider_name, "error": str(exc)},
            ) from exc
        except ValueError as exc:
            raise GeocodingServiceError(
                "US Census Geocoder returned invalid JSON.",
                details={"provider": self.provider_name},
            ) from exc

        matches = payload.get("result", {}).get("addressMatches", [])
        if not matches:
            return GeocodeResult(query=query, matched=False, source=self.provider_name)

        top = matches[0]
        coords = top.get("coordinates", {})
        lon = coords.get("x")
        lat = coords.get("y")
        if lat is None or lon is None or not is_within_us_bounds(float(lat), float(lon)):
            return GeocodeResult(query=query, matched=False, source=self.provider_name)

        addr_components = top.get("addressComponents", {})
        state_code = normalize_state_code(addr_components.get("state", ""))
        return GeocodeResult(
            query=query,
            matched=True,
            latitude=float(lat),
            longitude=float(lon),
            source=self.provider_name,
            precision=FuelStation.GeocodingPrecision.EXACT_ADDRESS,
            country_code="US",
            state_code=state_code,
            formatted_name=top.get("matchedAddress", query),
            notes="Matched via US Census Geocoder onelineaddress.",
        )

    def geocode_batch(
        self,
        records: list[tuple[str, str, str, str, str]],
    ) -> dict[str, GeocodeResult]:
        """Batch geocode tuples of (record_id, street, city, state, zip_code)."""
        if not records:
            return {}

        csv_buffer = io.StringIO()
        writer = csv.writer(csv_buffer)
        for rec_id, street, city, state, zip_code in records:
            writer.writerow([rec_id, street, city, state, zip_code])

        url = f"{self.base_url}/locations/addressbatch"
        files = {"addressFile": ("addresses.csv", csv_buffer.getvalue(), "text/csv")}
        data = {"benchmark": "Public_AR_Current"}
        try:
            resp = self.session.post(
                url,
                files=files,
                data=data,
                timeout=(self.timeout[0], max(self.timeout[1], 30.0)),
            )
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise GeocodingServiceError(
                "US Census batch geocoding request failed.",
                details={"provider": "us_census_batch", "error": str(exc)},
            ) from exc

        results: dict[str, GeocodeResult] = {}
        reader = csv.reader(io.StringIO(resp.text))
        for row in reader:
            if len(row) < 3:
                continue
            rec_id = row[0].strip()
            match_status = row[2].strip()
            if match_status == "Match" and len(row) >= 6:
                coord_str = row[5].strip()
                try:
                    lon_str, lat_str = coord_str.split(",")
                    lon = float(lon_str)
                    lat = float(lat_str)
                except (ValueError, IndexError):
                    continue
                if is_within_us_bounds(lat, lon):
                    results[rec_id] = GeocodeResult(
                        query=row[1].strip(),
                        matched=True,
                        latitude=lat,
                        longitude=lon,
                        source="us_census_batch",
                        precision=FuelStation.GeocodingPrecision.EXACT_ADDRESS,
                        country_code="US",
                        formatted_name=row[4].strip() if len(row) > 4 else "",
                        notes=f"Matched via US Census batch geocoder ({row[3].strip()}).",
                    )
        return results


class NominatimGeocoder(BaseGeocoder):
    """OpenStreetMap Nominatim geocoder scoped strictly to the United States."""

    provider_name = "nominatim"

    def __init__(
        self,
        base_url: str | None = None,
        user_agent: str | None = None,
        timeout: tuple[float, float] | None = None,
        min_interval_seconds: float = 1.1,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = (base_url or settings.NOMINATIM_BASE_URL).rstrip("/")
        self.user_agent = user_agent or settings.NOMINATIM_USER_AGENT
        self.timeout = timeout or (
            float(settings.EXTERNAL_API_CONNECT_TIMEOUT),
            float(settings.EXTERNAL_API_READ_TIMEOUT),
        )
        self.min_interval_seconds = min_interval_seconds
        self.session = session or requests.Session()
        self._last_request_ts = 0.0

    def _respect_rate_limit(self) -> None:
        elapsed = time.monotonic() - self._last_request_ts
        if self.min_interval_seconds > 0 and elapsed < self.min_interval_seconds:
            time.sleep(self.min_interval_seconds - elapsed)
        self._last_request_ts = time.monotonic()

    def geocode(
        self,
        query: str,
        *,
        precision: str = FuelStation.GeocodingPrecision.CITY_CENTROID,
    ) -> GeocodeResult:
        self._respect_rate_limit()
        url = f"{self.base_url}/search"
        params = {
            "q": query,
            "countrycodes": "us",
            "format": "jsonv2",
            "addressdetails": 1,
            "limit": 1,
        }
        headers = {"User-Agent": self.user_agent}
        try:
            resp = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
            resp.raise_for_status()
            items = resp.json()
        except requests.RequestException as exc:
            raise GeocodingServiceError(
                "Nominatim geocoding request failed.",
                details={"provider": self.provider_name, "error": str(exc)},
            ) from exc
        except ValueError as exc:
            raise GeocodingServiceError(
                "Nominatim returned invalid JSON.",
                details={"provider": self.provider_name},
            ) from exc

        if not items:
            return GeocodeResult(query=query, matched=False, source=self.provider_name)

        top = items[0]
        try:
            lat = float(top["lat"])
            lon = float(top["lon"])
        except (KeyError, TypeError, ValueError):
            return GeocodeResult(query=query, matched=False, source=self.provider_name)

        address = top.get("address", {})
        country_code = str(address.get("country_code", "")).upper()
        if country_code != "US" or not is_within_us_bounds(lat, lon):
            return GeocodeResult(
                query=query,
                matched=False,
                source=self.provider_name,
                country_code=country_code,
                notes="Result was outside United States bounds.",
            )

        raw_state = address.get("state", "")
        state_code = normalize_state_code(raw_state)
        if state_code not in US_STATE_CODES:
            iso_lvl4 = str(address.get("ISO3166-2-lvl4", ""))
            if iso_lvl4.startswith("US-"):
                state_code = iso_lvl4.split("-", 1)[1].upper()

        return GeocodeResult(
            query=query,
            matched=True,
            latitude=lat,
            longitude=lon,
            source=self.provider_name,
            precision=precision,
            country_code="US",
            state_code=state_code if state_code in US_STATE_CODES else "",
            formatted_name=top.get("display_name", query),
            notes="Matched via OpenStreetMap Nominatim (US-scoped).",
        )


class CensusGazetteerLookup:
    """Official US Census Bureau National Places Gazetteer lookup for US cities/towns."""

    def __init__(self, gazetteer_path: Path | None = None) -> None:
        self.gazetteer_path = gazetteer_path or (
            Path(settings.BASE_DIR) / "data" / "processed" / "2024_Gaz_place_national.txt"
        )
        self._index: dict[tuple[str, str], tuple[float, float, str]] | None = None

    def ensure_downloaded(self) -> Path:
        if self.gazetteer_path.exists():
            return self.gazetteer_path
        self.gazetteer_path.parent.mkdir(parents=True, exist_ok=True)
        zip_path = self.gazetteer_path.with_suffix(".zip")
        logger.info("Downloading US Census National Places Gazetteer from %s", CENSUS_GAZETTEER_URL)
        resp = requests.get(
            CENSUS_GAZETTEER_URL,
            timeout=(10, 60),
            headers={"User-Agent": settings.NOMINATIM_USER_AGENT},
        )
        resp.raise_for_status()
        zip_path.write_bytes(resp.content)
        with zipfile.ZipFile(zip_path, "r") as zf:
            txt_names = [n for n in zf.namelist() if n.lower().endswith(".txt")]
            if not txt_names:
                raise RuntimeError("Census Gazetteer archive contained no .txt file.")
            self.gazetteer_path.write_bytes(zf.read(txt_names[0]))
        zip_path.unlink(missing_ok=True)
        return self.gazetteer_path

    def load(self) -> dict[tuple[str, str], tuple[float, float, str]]:
        if self._index is not None:
            return self._index
        path = self.ensure_downloaded()
        index: dict[tuple[str, str], tuple[float, float, str]] = {}
        with path.open("r", encoding="latin-1", newline="") as handle:
            reader = csv.DictReader(handle, delimiter="\t")
            for row in reader:
                cleaned = {k.strip(): (v.strip() if v else "") for k, v in row.items() if k}
                state = cleaned.get("USPS", "").upper()
                name = cleaned.get("NAME", "")
                lat_str = cleaned.get("INTPTLAT", "")
                lon_str = cleaned.get("INTPTLONG", "")
                if state not in US_STATE_CODES or not name or not lat_str or not lon_str:
                    continue
                try:
                    lat = float(lat_str)
                    lon = float(lon_str)
                except ValueError:
                    continue
                if not is_within_us_bounds(lat, lon):
                    continue
                is_cdp = " cdp" in name.lower()
                # Index both stripped (e.g. "Dallas city" -> "dallas") and
                # unstripped-of-place-words (so "Baker City city" -> "baker city" stays intact)
                candidates = {
                    normalize_city_name(name, strip_suffix=True),
                    normalize_city_name(name, strip_suffix=False),
                }
                # Handle consolidated city-county names like "Athens-Clarke County ..." or "Boise City city"
                if "unified government" in name.lower() or "consolidated government" in name.lower():
                    first_part = name.split("-")[0].split("(")[0]
                    candidates.add(normalize_city_name(first_part, strip_suffix=True))
                if name.lower() == "boise city city":
                    candidates.add("boise")

                for cand in candidates:
                    if not cand:
                        continue
                    key = (cand, state)
                    if key not in index or not is_cdp:
                        index[key] = (lat, lon, name)
        self._index = index
        return index

    def lookup(self, city: str, state: str) -> GeocodeResult:
        index = self.load()
        norm_state = normalize_state_code(state)
        hit = index.get((normalize_city_name(city, strip_suffix=False), norm_state))
        if hit is None:
            hit = index.get((normalize_city_name(city, strip_suffix=True), norm_state))
        if hit is None:
            return GeocodeResult(
                query=f"{city}, {norm_state}",
                matched=False,
                source="us_census_gazetteer",
            )
        lat, lon, official_name = hit
        return GeocodeResult(
            query=f"{city}, {norm_state}",
            matched=True,
            latitude=lat,
            longitude=lon,
            source="us_census_gazetteer",
            precision=FuelStation.GeocodingPrecision.CITY_CENTROID,
            country_code="US",
            state_code=norm_state,
            formatted_name=f"{official_name}, {norm_state}",
            notes=(
                "City/place centroid from US Census Bureau Places Gazetteer "
                "(source address is highway exit/intersection without street number)."
            ),
        )


class LocationGeocodingService:
    """Cached, US-validated geocoding service for route origin/destination inputs."""

    def __init__(
        self,
        census_geocoder: CensusGeocoder | None = None,
        nominatim_geocoder: NominatimGeocoder | None = None,
        gazetteer: CensusGazetteerLookup | None = None,
    ) -> None:
        self.census = census_geocoder or CensusGeocoder()
        self.nominatim = nominatim_geocoder or NominatimGeocoder()
        self.gazetteer = gazetteer or CensusGazetteerLookup()

    def geocode_us_location(self, raw_location: str) -> GeocodeResult:
        """Validate, geocode, and cache a US location string."""
        _validate_us_input_hint(raw_location)
        cleaned = " ".join(raw_location.strip().split())
        norm_key = f"route_loc:{normalize_location_query(cleaned)}"
        mem_key = build_cache_key("geocode", {"q": norm_key})

        cached_mem = get_cached_value(mem_key)
        if cached_mem is not None:
            result = GeocodeResult(**cached_mem)
            if not result.matched:
                raise LocationValidationError(
                    f"Could not find US location '{cleaned}'.",
                    details={"location": cleaned},
                )
            return result

        db_cached = GeocodeCache.objects.filter(query_key=norm_key).first()
        if db_cached is not None:
            result = GeocodeResult(
                query=cleaned,
                matched=db_cached.status == "matched",
                latitude=db_cached.latitude,
                longitude=db_cached.longitude,
                source=db_cached.provider,
                precision=db_cached.precision or FuelStation.GeocodingPrecision.CITY_CENTROID,
                country_code=db_cached.country_code,
                state_code=db_cached.state_code,
                formatted_name=db_cached.formatted_name,
                notes="Loaded from persistent GeocodeCache.",
            )
            set_cached_value(mem_key, result.to_dict(), settings.GEOCODE_CACHE_TTL_SECONDS)
            if not result.matched:
                raise LocationValidationError(
                    f"Could not find US location '{cleaned}'.",
                    details={"location": cleaned},
                )
            return result

        result: GeocodeResult | None = None
        last_error: GeocodingServiceError | None = None

        if looks_like_street_address(cleaned):
            try:
                candidate = self.census.geocode(cleaned)
                if candidate.matched:
                    result = candidate
            except GeocodingServiceError as exc:
                last_error = exc

        if result is None:
            try:
                candidate = self.nominatim.geocode(
                    cleaned,
                    precision=FuelStation.GeocodingPrecision.EXACT_ADDRESS
                    if looks_like_street_address(cleaned)
                    else FuelStation.GeocodingPrecision.CITY_CENTROID,
                )
                if candidate.matched:
                    result = candidate
            except GeocodingServiceError as exc:
                last_error = exc

        # Offline fallback for "City, State" when local Census Gazetteer file exists
        if result is None and self.gazetteer.gazetteer_path.exists():
            parts = [p.strip() for p in cleaned.split(",") if p.strip()]
            if len(parts) == 2:
                state_code = normalize_state_code(parts[1])
                if state_code in US_STATE_CODES:
                    candidate = self.gazetteer.lookup(parts[0], state_code)
                    if candidate.matched:
                        result = candidate

        if result is None:
            if last_error is not None:
                raise last_error
            GeocodeCache.objects.update_or_create(
                query_key=norm_key,
                defaults={
                    "provider": "nominatim",
                    "status": "unmatched",
                    "precision": FuelStation.GeocodingPrecision.UNMATCHED,
                    "formatted_name": cleaned,
                },
            )
            raise LocationValidationError(
                f"Location '{cleaned}' could not be geocoded as a valid US location.",
                details={"location": cleaned},
            )

        if result.country_code != "US" or (
            result.latitude is not None
            and result.longitude is not None
            and not is_within_us_bounds(result.latitude, result.longitude)
        ):
            raise LocationValidationError(
                f"Location '{cleaned}' is outside the United States.",
                details={"location": cleaned, "country_code": result.country_code},
            )

        GeocodeCache.objects.update_or_create(
            query_key=norm_key,
            defaults={
                "provider": result.source,
                "status": "matched",
                "precision": result.precision,
                "latitude": result.latitude,
                "longitude": result.longitude,
                "country_code": result.country_code,
                "state_code": result.state_code,
                "formatted_name": result.formatted_name,
            },
        )
        set_cached_value(mem_key, result.to_dict(), settings.GEOCODE_CACHE_TTL_SECONDS)
        return result


@dataclass
class StationGeocodingReport:
    total_stations: int
    processed_this_run: int
    census_batch_matched: int
    gazetteer_matched: int
    nominatim_matched: int
    unmatched_count: int
    total_matched_in_db: int
    total_unmatched_in_db: int
    total_pending_in_db: int
    report_path: str

    def to_dict(self) -> dict:
        return asdict(self)


def geocode_stations_batch(
    *,
    retry_unmatched: bool = False,
    force: bool = False,
    use_nominatim: bool = True,
    nominatim_limit: int | None = None,
    batch_size: int = 500,
    report_path: Path | None = None,
    census_geocoder: CensusGeocoder | None = None,
    gazetteer: CensusGazetteerLookup | None = None,
    nominatim_geocoder: NominatimGeocoder | None = None,
) -> StationGeocodingReport:
    """Resumable multi-tier station geocoding preparation pipeline."""
    census = census_geocoder or CensusGeocoder()
    gaz = gazetteer or CensusGazetteerLookup()
    nom = nominatim_geocoder or NominatimGeocoder()

    if force:
        target_qs = FuelStation.objects.filter(is_active=True)
    elif retry_unmatched:
        target_qs = FuelStation.objects.filter(
            is_active=True,
            geocoding_status__in=[
                FuelStation.GeocodingStatus.PENDING,
                FuelStation.GeocodingStatus.UNMATCHED,
            ],
        )
    else:
        target_qs = FuelStation.objects.filter(
            is_active=True,
            geocoding_status=FuelStation.GeocodingStatus.PENDING,
        )

    stations = list(target_qs.order_by("id"))
    census_matched = 0
    gazetteer_matched = 0
    nominatim_matched = 0

    # Tier 1: Census batch geocoder on stations with numbered street addresses
    street_candidates = [s for s in stations if looks_like_street_address(s.address)]
    remaining: list[FuelStation] = [s for s in stations if not looks_like_street_address(s.address)]

    for idx in range(0, len(street_candidates), batch_size):
        chunk = street_candidates[idx : idx + batch_size]
        payload = [(str(s.id), s.address, s.city, s.state, "") for s in chunk]
        try:
            matches = census.geocode_batch(payload)
        except GeocodingServiceError as exc:
            logger.warning("Census batch chunk failed (%s); falling back to Tier 2.", exc)
            matches = {}

        matched_objs: list[FuelStation] = []
        for s in chunk:
            hit = matches.get(str(s.id))
            if hit and hit.matched:
                s.latitude = hit.latitude
                s.longitude = hit.longitude
                s.geocoding_status = FuelStation.GeocodingStatus.MATCHED
                s.geocoding_source = hit.source
                s.geocoding_precision = hit.precision
                s.geocoding_query = f"{s.address}, {s.city}, {s.state}"
                s.geocoding_notes = hit.notes
                matched_objs.append(s)
                census_matched += 1
            else:
                remaining.append(s)

        if matched_objs:
            FuelStation.objects.bulk_update(
                matched_objs,
                fields=[
                    "latitude",
                    "longitude",
                    "geocoding_status",
                    "geocoding_source",
                    "geocoding_precision",
                    "geocoding_query",
                    "geocoding_notes",
                ],
                batch_size=500,
            )

    # Tier 2: Official US Census Places Gazetteer for unique (City, State) pairs
    if remaining:
        gaz.load()

    still_unmatched: list[FuelStation] = []
    gaz_updates: list[FuelStation] = []
    for s in remaining:
        hit = gaz.lookup(s.city, s.state)
        if hit.matched:
            s.latitude = hit.latitude
            s.longitude = hit.longitude
            s.geocoding_status = FuelStation.GeocodingStatus.MATCHED
            s.geocoding_source = hit.source
            s.geocoding_precision = hit.precision
            s.geocoding_query = hit.query
            s.geocoding_notes = hit.notes
            gaz_updates.append(s)
            gazetteer_matched += 1
        else:
            still_unmatched.append(s)

    if gaz_updates:
        FuelStation.objects.bulk_update(
            gaz_updates,
            fields=[
                "latitude",
                "longitude",
                "geocoding_status",
                "geocoding_source",
                "geocoding_precision",
                "geocoding_query",
                "geocoding_notes",
            ],
            batch_size=1000,
        )

    # Tier 3: Resumable Nominatim lookup per unique unmatched (City, State)
    if still_unmatched:
        by_city_state: dict[tuple[str, str], list[FuelStation]] = {}
        for s in still_unmatched:
            key = (normalize_city_name(s.city), s.state.upper())
            by_city_state.setdefault(key, []).append(s)

        # Check GeocodeCache first so already-resolved queries cost 0 external calls
        cache_keys = {
            key: f"station_city:{key[0]}|{key[1]}" for key in by_city_state
        }
        existing_cache = {
            c.query_key: c
            for c in GeocodeCache.objects.filter(query_key__in=list(cache_keys.values()))
        }

        nom_api_calls = 0
        for (norm_city, state_code), group in by_city_state.items():
            ckey = cache_keys[(norm_city, state_code)]
            display_query = f"{group[0].city}, {state_code}, USA"
            cached = existing_cache.get(ckey)

            hit: GeocodeResult | None = None
            if cached is not None:
                hit = GeocodeResult(
                    query=display_query,
                    matched=cached.status == "matched",
                    latitude=cached.latitude,
                    longitude=cached.longitude,
                    source=cached.provider,
                    precision=cached.precision or FuelStation.GeocodingPrecision.CITY_CENTROID,
                    country_code=cached.country_code,
                    state_code=cached.state_code,
                    formatted_name=cached.formatted_name,
                    notes="City/town centroid from cached Nominatim US lookup.",
                )
            elif use_nominatim and (nominatim_limit is None or nom_api_calls < nominatim_limit):
                try:
                    hit = nom.geocode(
                        display_query,
                        precision=FuelStation.GeocodingPrecision.CITY_CENTROID,
                    )
                    nom_api_calls += 1
                    GeocodeCache.objects.update_or_create(
                        query_key=ckey,
                        defaults={
                            "provider": hit.source,
                            "status": "matched" if hit.matched else "unmatched",
                            "precision": hit.precision,
                            "latitude": hit.latitude,
                            "longitude": hit.longitude,
                            "country_code": hit.country_code,
                            "state_code": hit.state_code,
                            "formatted_name": hit.formatted_name,
                        },
                    )
                except GeocodingServiceError as exc:
                    logger.warning("Nominatim lookup failed for %s: %s", display_query, exc)
                    continue
            else:
                # Leave as pending when nominatim disabled or limit reached (resumable!)
                continue

            updates: list[FuelStation] = []
            for s in group:
                if hit.matched:
                    s.latitude = hit.latitude
                    s.longitude = hit.longitude
                    s.geocoding_status = FuelStation.GeocodingStatus.MATCHED
                    s.geocoding_source = hit.source
                    s.geocoding_precision = hit.precision
                    s.geocoding_query = display_query
                    s.geocoding_notes = hit.notes
                    nominatim_matched += 1
                else:
                    s.latitude = None
                    s.longitude = None
                    s.geocoding_status = FuelStation.GeocodingStatus.UNMATCHED
                    s.geocoding_source = hit.source
                    s.geocoding_precision = FuelStation.GeocodingPrecision.UNMATCHED
                    s.geocoding_query = display_query
                    s.geocoding_notes = "Could not match US city/address reliably."
                updates.append(s)
            FuelStation.objects.bulk_update(
                updates,
                fields=[
                    "latitude",
                    "longitude",
                    "geocoding_status",
                    "geocoding_source",
                    "geocoding_precision",
                    "geocoding_query",
                    "geocoding_notes",
                ],
                batch_size=500,
            )

    total_stations = FuelStation.objects.filter(is_active=True).count()
    total_matched_in_db = FuelStation.objects.filter(
        is_active=True, geocoding_status=FuelStation.GeocodingStatus.MATCHED
    ).count()
    total_unmatched_in_db = FuelStation.objects.filter(
        is_active=True, geocoding_status=FuelStation.GeocodingStatus.UNMATCHED
    ).count()
    total_pending_in_db = FuelStation.objects.filter(
        is_active=True, geocoding_status=FuelStation.GeocodingStatus.PENDING
    ).count()

    out_path = report_path or (
        Path(settings.BASE_DIR) / "data" / "processed" / "geocoding_report.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    report = StationGeocodingReport(
        total_stations=total_stations,
        processed_this_run=len(stations),
        census_batch_matched=census_matched,
        gazetteer_matched=gazetteer_matched,
        nominatim_matched=nominatim_matched,
        unmatched_count=total_unmatched_in_db,
        total_matched_in_db=total_matched_in_db,
        total_unmatched_in_db=total_unmatched_in_db,
        total_pending_in_db=total_pending_in_db,
        report_path=str(out_path),
    )
    out_path.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    return report
