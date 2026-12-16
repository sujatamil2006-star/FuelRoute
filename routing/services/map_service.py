"""GeoJSON / Leaflet map formatting utilities for FuelRoute."""

from __future__ import annotations

from typing import Any, Sequence

from routing.services.fuel_optimizer import OptimizedFuelStop
from routing.services.route_service import NormalizedRoute


def build_map_payload(
    route: NormalizedRoute,
    fuel_stops: Sequence[OptimizedFuelStop],
) -> dict[str, Any]:
    """Return Leaflet-compatible GeoJSON summary and feature collection."""
    features: list[dict[str, Any]] = [
        {
            "type": "Feature",
            "geometry": route.geometry,
            "properties": {
                "kind": "route",
                "origin": route.origin_resolved,
                "destination": route.destination_resolved,
                "distance_miles": route.distance_miles,
                "duration_minutes": route.duration_minutes,
            },
        },
        {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [route.origin_lon, route.origin_lat],
            },
            "properties": {"kind": "origin", "label": route.origin_resolved},
        },
        {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [route.destination_lon, route.destination_lat],
            },
            "properties": {"kind": "destination", "label": route.destination_resolved},
        },
    ]

    for stop in fuel_stops:
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [stop.longitude, stop.latitude],
                },
                "properties": {
                    "kind": "fuel_stop",
                    "stop_number": stop.stop_number,
                    "station_name": stop.station_name,
                    "address": f"{stop.address}, {stop.city}, {stop.state}",
                    "price_per_gallon": stop.price_per_gallon,
                    "purchase_gallons": stop.purchase_gallons,
                    "purchase_cost": stop.purchase_cost,
                    "distance_along_route_miles": stop.distance_along_route_miles,
                },
            }
        )

    return {
        "format": "GeoJSON",
        "route_available": True,
        "feature_collection": {
            "type": "FeatureCollection",
            "features": features,
        },
    }
