"""Spatial route-corridor matching engine for FuelRoute."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Iterable

from shapely.geometry import LineString, box
from shapely.strtree import STRtree

from routing.models import FuelStation
from routing.services.us_constants import is_within_us_bounds

EARTH_RADIUS_MILES = 3958.7613
MILES_PER_DEG_LAT = 69.0


@dataclass
class CandidateStation:
    """Fuel station matched to a corridor around a driving route."""

    station_id: int
    opis_id: str
    name: str
    address: str
    city: str
    state: str
    latitude: float
    longitude: float
    price_per_gallon: float
    distance_along_route_miles: float
    distance_from_route_miles: float
    geocoding_precision: str
    geocoding_source: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle Haversine distance in miles between two WGS84 points."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(dlambda / 2.0) ** 2)
    )
    return 2.0 * EARTH_RADIUS_MILES * math.asin(min(1.0, math.sqrt(a)))


def _project_point_onto_segment(
    lat: float,
    lon: float,
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> tuple[float, float, float]:
    """Project (lat, lon) onto segment (lat1, lon1)-(lat2, lon2).

    Returns (t in [0, 1], proj_lat, proj_lon).
    """
    mid_lat = 0.5 * (lat1 + lat2)
    cos_lat = max(0.1, math.cos(math.radians(mid_lat)))
    ax = lon1 * cos_lat
    ay = lat1
    bx = lon2 * cos_lat
    by = lat2
    px = lon * cos_lat
    py = lat

    dx = bx - ax
    dy = by - ay
    denom = dx * dx + dy * dy
    if denom <= 1e-18:
        return 0.0, lat1, lon1

    t = ((px - ax) * dx + (py - ay) * dy) / denom
    t = max(0.0, min(1.0, t))
    proj_lat = lat1 + t * (lat2 - lat1)
    proj_lon = lon1 + t * (lon2 - lon1)
    return t, proj_lat, proj_lon


def _validate_route_coords(route_geometry: dict[str, Any]) -> list[tuple[float, float]]:
    """Extract and validate (lon, lat) coordinates from a GeoJSON LineString."""
    if not isinstance(route_geometry, dict) or route_geometry.get("type") != "LineString":
        raise ValueError("route_geometry must be a GeoJSON LineString.")
    raw_coords = route_geometry.get("coordinates") or []
    coords: list[tuple[float, float]] = []
    for pt in raw_coords:
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            continue
        lon = float(pt[0])
        lat = float(pt[1])
        if -180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0:
            coords.append((lon, lat))
    if len(coords) < 2:
        raise ValueError("Route LineString must contain at least 2 valid coordinate pairs.")
    return coords


def match_stations_to_route(
    route_geometry: dict[str, Any],
    route_distance_miles: float,
    *,
    corridor_miles: float = 10.0,
    stations: Iterable[FuelStation] | None = None,
) -> list[CandidateStation]:
    """Find, project, and sort valid US fuel stations within corridor_miles of a route.

    Note:
    - ``distance_from_route_miles`` is perpendicular great-circle proximity to the route
      polyline, not an OSRM road detour distance.
    - ``distance_along_route_miles`` is the scaled cumulative route distance at the
      station's nearest projection on the route polyline.
    """
    if corridor_miles <= 0:
        raise ValueError("corridor_miles must be positive.")
    if route_distance_miles <= 0:
        raise ValueError("route_distance_miles must be positive.")

    coords = _validate_route_coords(route_geometry)

    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    min_lon, max_lon = min(lons), max(lons)
    min_lat, max_lat = min(lats), max(lats)

    # Padded bounding box for fast SQL pre-filtering
    max_abs_lat = max(abs(min_lat), abs(max_lat), 1.0)
    cos_bound = max(0.15, math.cos(math.radians(min(max_abs_lat, 80.0))))
    lat_pad = (corridor_miles + 2.0) / MILES_PER_DEG_LAT
    lon_pad = (corridor_miles + 2.0) / (MILES_PER_DEG_LAT * cos_bound)

    if stations is None:
        station_qs = FuelStation.objects.filter(
            is_active=True,
            geocoding_status=FuelStation.GeocodingStatus.MATCHED,
            latitude__isnull=False,
            longitude__isnull=False,
            latitude__gte=min_lat - lat_pad,
            latitude__lte=max_lat + lat_pad,
            longitude__gte=min_lon - lon_pad,
            longitude__lte=max_lon + lon_pad,
            retail_price__gt=0,
        )
        station_list = list(station_qs)
    else:
        station_list = list(stations)

    if not station_list:
        return []

    # Build segment geometries and cumulative Haversine mileposts
    segments: list[LineString] = []
    seg_lengths: list[float] = []
    cum_miles: list[float] = [0.0]
    for idx in range(len(coords) - 1):
        lon1, lat1 = coords[idx]
        lon2, lat2 = coords[idx + 1]
        segments.append(LineString([(lon1, lat1), (lon2, lat2)]))
        d = haversine_miles(lat1, lon1, lat2, lon2)
        seg_lengths.append(d)
        cum_miles.append(cum_miles[-1] + d)

    total_poly_miles = cum_miles[-1]
    scale = (route_distance_miles / total_poly_miles) if total_poly_miles > 1e-9 else 1.0

    tree = STRtree(segments)
    matched: list[CandidateStation] = []

    for station in station_list:
        if not station.is_active or station.latitude is None or station.longitude is None:
            continue
        lat = float(station.latitude)
        lon = float(station.longitude)
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue
        if not is_within_us_bounds(lat, lon):
            continue
        try:
            price = float(station.retail_price)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(price) or price <= 0:
            continue

        local_cos = max(0.15, math.cos(math.radians(lat)))
        dlat = (corridor_miles + 1.0) / MILES_PER_DEG_LAT
        dlon = (corridor_miles + 1.0) / (MILES_PER_DEG_LAT * local_cos)
        query_box = box(lon - dlon, lat - dlat, lon + dlon, lat + dlat)

        seg_indices = tree.query(query_box)
        if len(seg_indices) == 0:
            continue

        best_dist = float("inf")
        best_along = 0.0
        for seg_idx in seg_indices:
            i = int(seg_idx)
            lon1, lat1 = coords[i]
            lon2, lat2 = coords[i + 1]
            t, proj_lat, proj_lon = _project_point_onto_segment(
                lat, lon, lat1, lon1, lat2, lon2
            )
            perp_miles = haversine_miles(lat, lon, proj_lat, proj_lon)
            if perp_miles < best_dist:
                best_dist = perp_miles
                best_along = (cum_miles[i] + t * seg_lengths[i]) * scale

        if best_dist <= corridor_miles:
            clamped_along = max(0.0, min(route_distance_miles, best_along))
            matched.append(
                CandidateStation(
                    station_id=station.id,
                    opis_id=station.opis_id,
                    name=station.name,
                    address=station.address,
                    city=station.city,
                    state=station.state,
                    latitude=lat,
                    longitude=lon,
                    price_per_gallon=round(price, 6),
                    distance_along_route_miles=round(clamped_along, 3),
                    distance_from_route_miles=round(best_dist, 3),
                    geocoding_precision=station.geocoding_precision,
                    geocoding_source=station.geocoding_source,
                )
            )

    matched.sort(
        key=lambda c: (
            c.distance_along_route_miles,
            c.distance_from_route_miles,
            c.price_per_gallon,
            c.station_id,
        )
    )
    return matched
