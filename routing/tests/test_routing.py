"""Unit tests for OSRM routing service, unit conversion, caching, and error handling."""

from unittest.mock import MagicMock

import pytest
import requests

from routing.exceptions import LocationValidationError, RoutingServiceError
from routing.services.geocoding import GeocodeResult
from routing.services.route_service import OSRMRoutingProvider, RouteService


def test_osrm_provider_parses_meters_and_seconds_into_miles_and_minutes():
    mock_session = MagicMock()
    mock_resp = MagicMock()
    mock_resp.json.return_value = {
        "code": "Ok",
        "routes": [
            {
                "distance": 160934.4,  # exactly 100 miles
                "duration": 5400.0,    # 90 minutes
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[-96.797, 32.7767], [-95.3698, 29.7604]],
                },
            }
        ],
    }
    mock_resp.raise_for_status.return_value = None
    mock_session.get.return_value = mock_resp

    provider = OSRMRoutingProvider(session=mock_session)
    res = provider.fetch_driving_route(32.7767, -96.797, 29.7604, -95.3698)
    assert res["distance_miles"] == pytest.approx(100.0)
    assert res["duration_minutes"] == pytest.approx(90.0)
    assert res["geometry"]["type"] == "LineString"


def test_osrm_provider_handles_timeout_and_noroute():
    mock_session = MagicMock()
    mock_session.get.side_effect = requests.Timeout("timed out")
    provider = OSRMRoutingProvider(session=mock_session)

    with pytest.raises(RoutingServiceError) as exc_info:
        provider.fetch_driving_route(32.77, -96.79, 29.76, -95.36)
    assert exc_info.value.error_code == "ROUTING_SERVICE_TIMEOUT"

    mock_session2 = MagicMock()
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {"code": "NoRoute", "routes": []}
    mock_session2.get.return_value = mock_resp
    provider2 = OSRMRoutingProvider(session=mock_session2)

    with pytest.raises(RoutingServiceError) as exc2:
        provider2.fetch_driving_route(32.77, -96.79, 21.30, -157.85)
    assert exc2.value.error_code == "NO_DRIVABLE_ROUTE"


def test_route_service_caches_route_and_rejects_same_origin_destination(settings):
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "test-route-cache",
        }
    }
    mock_geo = MagicMock()
    mock_geo.geocode_us_location.side_effect = [
        GeocodeResult("Dallas, TX", True, 32.7767, -96.7970, "nominatim", "city_centroid", "US", "TX", "Dallas, TX"),
        GeocodeResult("Houston, TX", True, 29.7604, -95.3698, "nominatim", "city_centroid", "US", "TX", "Houston, TX"),
    ]
    mock_router = MagicMock()
    mock_router.provider_name = "osrm"
    mock_router.fetch_driving_route.return_value = {
        "distance_miles": 239.5,
        "duration_minutes": 215.0,
        "geometry": {"type": "LineString", "coordinates": [[-96.797, 32.7767], [-95.3698, 29.7604]]},
    }

    service = RouteService(geocoding_service=mock_geo, routing_provider=mock_router)

    with pytest.raises(LocationValidationError):
        service.get_route("Dallas, TX", "dallas, tx")

    r1 = service.get_route("Dallas, TX", "Houston, TX")
    assert r1.cached is False
    assert r1.external_calls_made == 3
    assert mock_router.fetch_driving_route.call_count == 1

    r2 = service.get_route("  dallas, tx ", "HOUSTON, TX")
    assert r2.cached is True
    assert r2.external_calls_made == 0
    assert mock_router.fetch_driving_route.call_count == 1
