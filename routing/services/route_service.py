"""Routing provider abstraction and OSRM driving route service."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import Any

import requests
from django.conf import settings
from geopy.distance import geodesic

from routing.exceptions import LocationValidationError, RoutingServiceError
from routing.services.cache_service import (
    build_cache_key,
    get_cached_value,
    normalize_location_query,
    set_cached_value,
)
from routing.services.geocoding import GeocodeResult, LocationGeocodingService

logger = logging.getLogger(__name__)

METERS_PER_MILE = 1609.344


@dataclass
class NormalizedRoute:
    """Internal representation of a driving route between two US locations."""

    origin_input: str
    destination_input: str
    origin_resolved: str
    destination_resolved: str
    origin_lat: float
    origin_lon: float
    destination_lat: float
    destination_lon: float
    distance_miles: float
    duration_minutes: float | None
    geometry: dict[str, Any]
    provider: str = "osrm"
    cached: bool = False
    external_calls_made: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class BaseRoutingProvider:
    """Abstract routing provider interface for driving routes."""

    provider_name = "base"

    def fetch_driving_route(
        self,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
    ) -> dict[str, Any]:
        raise NotImplementedError


class OSRMRoutingProvider(BaseRoutingProvider):
    """OpenStreetMap OSRM driving route provider."""

    provider_name = "osrm"

    def __init__(
        self,
        base_url: str | None = None,
        timeout: tuple[float, float] | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = (base_url or settings.OSRM_BASE_URL).rstrip("/")
        self.timeout = timeout or (
            float(settings.EXTERNAL_API_CONNECT_TIMEOUT),
            float(settings.EXTERNAL_API_READ_TIMEOUT),
        )
        self.session = session or requests.Session()

    def fetch_driving_route(
        self,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
    ) -> dict[str, Any]:
        coords_segment = f"{origin_lon:.6f},{origin_lat:.6f};{dest_lon:.6f},{dest_lat:.6f}"
        url = f"{self.base_url}/route/v1/driving/{coords_segment}"
        params = {
            "overview": "full",
            "geometries": "geojson",
            "steps": "false",
        }
        try:
            resp = self.session.get(url, params=params, timeout=self.timeout)
            resp.raise_for_status()
            payload = resp.json()
        except requests.Timeout as exc:
            raise RoutingServiceError(
                "Routing service timed out while calculating the driving route.",
                code="ROUTING_SERVICE_TIMEOUT",
                details={"provider": self.provider_name},
            ) from exc
        except requests.RequestException as exc:
            raise RoutingServiceError(
                "Routing service is unavailable or returned an HTTP error.",
                details={"provider": self.provider_name, "error": str(exc)},
            ) from exc
        except ValueError as exc:
            raise RoutingServiceError(
                "Routing service returned invalid JSON.",
                details={"provider": self.provider_name},
            ) from exc

        code = payload.get("code")
        routes = payload.get("routes") or []
        if code != "Ok" or not routes:
            raise RoutingServiceError(
                "No drivable road route was found between the specified US locations.",
                code="NO_DRIVABLE_ROUTE" if code == "NoRoute" else "ROUTING_SERVICE_ERROR",
                status_code=422 if code == "NoRoute" else 503,
                details={"provider": self.provider_name, "provider_code": code},
            )

        route = routes[0]
        geometry = route.get("geometry") or {}
        coords = geometry.get("coordinates") or []
        if geometry.get("type") != "LineString" or len(coords) < 2:
            raise RoutingServiceError(
                "Routing provider returned incomplete route geometry.",
                details={"provider": self.provider_name},
            )

        distance_meters = float(route.get("distance", 0.0))
        duration_seconds = float(route.get("duration", 0.0))
        if distance_meters <= 0:
            raise RoutingServiceError(
                "Routing provider returned a non-positive route distance.",
                details={"provider": self.provider_name},
            )

        return {
            "distance_miles": round(distance_meters / METERS_PER_MILE, 3),
            "duration_minutes": round(duration_seconds / 60.0, 2),
            "geometry": {
                "type": "LineString",
                "coordinates": coords,
            },
        }


class RouteService:
    """Coordinates location validation, geocoding, caching, and single-call OSRM routing."""

    def __init__(
        self,
        geocoding_service: LocationGeocodingService | None = None,
        routing_provider: BaseRoutingProvider | None = None,
    ) -> None:
        self.geocoding_service = geocoding_service or LocationGeocodingService()
        self.routing_provider = routing_provider or OSRMRoutingProvider()

    def get_route(self, start_location: str, finish_location: str) -> NormalizedRoute:
        """Validate US endpoints, geocode if uncached, and return a normalized driving route."""
        start_clean = " ".join(start_location.strip().split())
        finish_clean = " ".join(finish_location.strip().split())
        if not start_clean or not finish_clean:
            raise LocationValidationError("Both start_location and finish_location are required.")

        norm_start = normalize_location_query(start_clean)
        norm_finish = normalize_location_query(finish_clean)
        if norm_start == norm_finish:
            raise LocationValidationError(
                "Start and finish locations must be different.",
                details={"start_location": start_clean, "finish_location": finish_clean},
            )

        cache_key = build_cache_key(
            "route",
            {
                "origin": norm_start,
                "destination": norm_finish,
                "provider": self.routing_provider.provider_name,
            },
        )
        cached_payload = get_cached_value(cache_key)
        if cached_payload is not None:
            data = dict(cached_payload)
            data["cached"] = True
            data["external_calls_made"] = 0
            return NormalizedRoute(**data)

        origin_geo: GeocodeResult = self.geocoding_service.geocode_us_location(start_clean)
        dest_geo: GeocodeResult = self.geocoding_service.geocode_us_location(finish_clean)

        assert origin_geo.latitude is not None and origin_geo.longitude is not None
        assert dest_geo.latitude is not None and dest_geo.longitude is not None

        separation_miles = geodesic(
            (origin_geo.latitude, origin_geo.longitude),
            (dest_geo.latitude, dest_geo.longitude),
        ).miles
        if separation_miles < 0.1:
            raise LocationValidationError(
                "Start and finish locations resolve to essentially the same point.",
                details={
                    "start_location": origin_geo.formatted_name,
                    "finish_location": dest_geo.formatted_name,
                },
            )

        raw_route = self.routing_provider.fetch_driving_route(
            origin_geo.latitude,
            origin_geo.longitude,
            dest_geo.latitude,
            dest_geo.longitude,
        )

        # Count external calls conservatively (geocoding misses + 1 routing request)
        external_calls = 1
        if origin_geo.source in ("us_census_api", "nominatim"):
            external_calls += 1
        if dest_geo.source in ("us_census_api", "nominatim"):
            external_calls += 1

        normalized = NormalizedRoute(
            origin_input=start_clean,
            destination_input=finish_clean,
            origin_resolved=origin_geo.formatted_name or start_clean,
            destination_resolved=dest_geo.formatted_name or finish_clean,
            origin_lat=origin_geo.latitude,
            origin_lon=origin_geo.longitude,
            destination_lat=dest_geo.latitude,
            destination_lon=dest_geo.longitude,
            distance_miles=raw_route["distance_miles"],
            duration_minutes=raw_route["duration_minutes"],
            geometry=raw_route["geometry"],
            provider=self.routing_provider.provider_name,
            cached=False,
            external_calls_made=external_calls,
        )
        set_cached_value(cache_key, normalized.to_dict(), settings.ROUTE_CACHE_TTL_SECONDS)
        return normalized
